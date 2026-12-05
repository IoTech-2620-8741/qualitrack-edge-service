"""Reception of the telemetry of the nodes through the MQTT broker (ADR-0022).

The Edge subscribes to the Mosquitto broker of the station as the
``qualitrack-edge`` account with a fixed client id, a persistent session
(``clean_session=False``) and QoS 1. While the Edge is down the broker keeps the
messages of its session and delivers them when it connects again; a message
delivered twice is stored once, because the Tracking repositories are
idempotent by the natural key of each observation.

The Edge acknowledges a message (PUBACK) only after its callback returns
(``manual_ack=True``). A message the callback rejects is acknowledged too,
since sending it again would not change the answer; a callback that raises,
for example because the database cannot be written, leaves the message
unacknowledged, so the broker delivers it again when the Edge connects again.

Paho runs the network loop in its own daemon thread, reconnects with a growing
delay and subscribes again on every connection. Each message is handed to a
callback the application composes, so this module knows no bounded context.
A callback that raises is logged and the loop goes on. The consumer keeps the
state of its connection in memory, which ``GET /api/v1/health`` reports.
"""

import logging
from collections.abc import Callable
from datetime import UTC, datetime

import paho.mqtt.client as mqtt

LOGGER = logging.getLogger(__name__)

QOS_AT_LEAST_ONCE = 1
KEEPALIVE_SECONDS = 60
MIN_RECONNECT_DELAY_SECONDS = 1
MAX_RECONNECT_DELAY_SECONDS = 60


def _paho_client(client_id: str) -> mqtt.Client:
    return mqtt.Client(
        mqtt.CallbackAPIVersion.VERSION2,
        client_id=client_id,
        clean_session=False,
        protocol=mqtt.MQTTv311,
        manual_ack=True,
    )


class MqttTelemetryConsumer:
    """Subscribe to the telemetry topics of the nodes and hand each message to a callback."""

    def __init__(
        self,
        host: str,
        port: int,
        username: str,
        password: str,
        client_id: str,
        topic_filter: str,
        on_message: Callable[[str, bytes], object],
        client_factory: Callable[[str], mqtt.Client] = _paho_client,
        clock: Callable[[], datetime] | None = None,
    ):
        """Prepare the client; nothing connects until :meth:`start`.

        Args:
            host: Host name or IP address of the broker.
            port: TCP port of the broker.
            username: Account of the Edge in the broker.
            password: Password of that account.
            client_id: Fixed client id, which keeps the session of the Edge in the broker.
            topic_filter: Filter of the telemetry topics, such as ``qualitrack/nodes/+/telemetry``.
            on_message: Called with the topic and the payload of each message.
            client_factory: Builds the Paho client from the client id; the tests pass a fake.
            clock: Returns the current UTC time.
        """
        self._host = host
        self._port = port
        self._topic_filter = topic_filter
        self._on_message = on_message
        self._clock = clock or (lambda: datetime.now(UTC))
        self._started = False
        self._connected = False
        self._last_connected_at: datetime | None = None
        self._client = client_factory(client_id)
        self._client.username_pw_set(username, password)
        self._client.reconnect_delay_set(MIN_RECONNECT_DELAY_SECONDS, MAX_RECONNECT_DELAY_SECONDS)
        self._client.on_connect = self._handle_connect
        self._client.on_disconnect = self._handle_disconnect
        self._client.on_message = self._handle_message

    @property
    def is_connected(self) -> bool:
        """Whether the broker accepted the last connection and it is still open."""
        return self._connected

    @property
    def last_connected_at(self) -> datetime | None:
        """UTC time the broker last accepted the Edge, or ``None``."""
        return self._last_connected_at

    def start(self) -> None:
        """Connect in the background and keep reconnecting; calling it again does nothing."""
        if self._started:
            return
        self._started = True
        LOGGER.info("Connecting to the MQTT broker at %s:%s", self._host, self._port)
        self._client.connect_async(self._host, self._port, keepalive=KEEPALIVE_SECONDS)
        self._client.loop_start()

    def stop(self) -> None:
        """Disconnect and stop the network thread."""
        if not self._started:
            return
        self._started = False
        self._client.disconnect()
        self._client.loop_stop()

    def _handle_connect(self, client, _userdata, _flags, reason_code, _properties) -> None:
        if reason_code.is_failure:
            # Paho tries again with the reconnection delay; a wrong password stays here.
            LOGGER.warning("The MQTT broker refused the Edge: %s", reason_code)
            return
        self._connected = True
        self._last_connected_at = self._clock()
        # Subscribing again on every connection also covers a broker that lost the session.
        client.subscribe(self._topic_filter, qos=QOS_AT_LEAST_ONCE)
        LOGGER.info("Connected to the MQTT broker; subscribed to %s", self._topic_filter)

    def _handle_disconnect(self, _client, _userdata, _flags, reason_code, _properties) -> None:
        was_connected = self._connected
        self._connected = False
        if was_connected:
            LOGGER.warning("Disconnected from the MQTT broker: %s", reason_code)

    def _handle_message(self, client, _userdata, message) -> None:
        try:
            self._on_message(message.topic, message.payload)
        except Exception:  # noqa: BLE001 - the network thread must survive any message
            # Without the acknowledgment the broker keeps the message in the session of the Edge.
            LOGGER.exception(
                "The MQTT message on %s could not be processed; the broker delivers it again on the next connection",
                message.topic,
            )
            return
        client.ack(message.mid, message.qos)
