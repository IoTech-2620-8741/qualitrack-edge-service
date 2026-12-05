import unittest
from datetime import UTC, datetime

from paho.mqtt.reasoncodes import ReasonCode
from paho.mqtt.packettypes import PacketTypes

from shared.infrastructure.mqtt_consumer import MqttTelemetryConsumer

NOW = datetime(2026, 12, 5, 15, 0, tzinfo=UTC)
ACCEPTED = ReasonCode(PacketTypes.CONNACK, "Success")
NOT_AUTHORIZED = ReasonCode(PacketTypes.CONNACK, "Not authorized")


class FakePahoClient:
    """Records what the consumer asks of the Paho client; the tests play the broker."""

    def __init__(self, client_id):
        self.client_id = client_id
        self.calls = []
        self.subscriptions = []
        self.acknowledged = []
        self.on_connect = self.on_disconnect = self.on_message = None

    def username_pw_set(self, username, password):
        self.calls.append(("credentials", username, password))

    def reconnect_delay_set(self, min_delay, max_delay):
        self.calls.append(("reconnect delay", min_delay, max_delay))

    def connect_async(self, host, port, keepalive):
        self.calls.append(("connect", host, port))

    def loop_start(self):
        self.calls.append(("loop start",))

    def loop_stop(self):
        self.calls.append(("loop stop",))

    def disconnect(self):
        self.calls.append(("disconnect",))

    def subscribe(self, topic, qos):
        self.subscriptions.append((topic, qos))

    def ack(self, mid, qos):
        self.acknowledged.append((mid, qos))

    def accept(self, reason_code=ACCEPTED):
        self.on_connect(self, None, {}, reason_code, None)

    def drop(self):
        self.on_disconnect(self, None, {}, ReasonCode(PacketTypes.DISCONNECT, "Unspecified error"), None)

    def deliver(self, topic, payload, mid=1):
        message = type("Message", (), {"topic": topic, "payload": payload, "mid": mid, "qos": 1})()
        self.on_message(self, None, message)


class MqttTelemetryConsumerTestCase(unittest.TestCase):
    """Tests the MQTT client of the Edge without a broker.

    It connects in the background with the account of the Edge, subscribes with
    QoS 1 on every connection, hands each message to its callback, survives a
    callback that raises and keeps the state of its connection for the health.
    """

    def setUp(self):
        self.received = []
        self.consumer = MqttTelemetryConsumer(
            "mosquitto", 1883, "qualitrack-edge", "broker-secret", "qualitrack-edge",
            "qualitrack/nodes/+/telemetry",
            lambda topic, payload: self.received.append((topic, payload)),
            client_factory=FakePahoClient,
            clock=lambda: NOW,
        )
        self.client = self.consumer._client

    def test_connects_in_the_background_with_the_account_of_the_edge(self):
        """start() sets the credentials, connects asynchronously and starts the network thread once."""
        self.consumer.start()
        self.consumer.start()

        self.assertEqual(self.client.client_id, "qualitrack-edge")
        self.assertEqual(self.client.calls, [
            ("credentials", "qualitrack-edge", "broker-secret"),
            ("reconnect delay", 1, 60),
            ("connect", "mosquitto", 1883),
            ("loop start",),
        ])
        self.assertFalse(self.consumer.is_connected)

    def test_subscribes_with_qos_1_on_every_connection(self):
        """Each accepted connection subscribes again, so a reconnection keeps receiving."""
        self.consumer.start()
        self.client.accept()
        with self.assertLogs("shared.infrastructure.mqtt_consumer", "WARNING"):
            self.client.drop()
        self.assertFalse(self.consumer.is_connected)
        self.client.accept()

        self.assertTrue(self.consumer.is_connected)
        self.assertEqual(self.consumer.last_connected_at, NOW)
        self.assertEqual(self.client.subscriptions, [("qualitrack/nodes/+/telemetry", 1)] * 2)

    def test_a_refused_connection_does_not_subscribe(self):
        """A broker that refuses the credentials leaves the Edge disconnected."""
        self.consumer.start()
        with self.assertLogs("shared.infrastructure.mqtt_consumer", "WARNING"):
            self.client.accept(NOT_AUTHORIZED)

        self.assertFalse(self.consumer.is_connected)
        self.assertIsNone(self.consumer.last_connected_at)
        self.assertEqual(self.client.subscriptions, [])

    def test_hands_each_message_to_the_callback_and_survives_a_failure(self):
        """A callback that raises is logged, its message is not acknowledged, and the next one is still handed over."""
        failures = iter([RuntimeError("database locked")])

        def on_message(topic, payload):
            failure = next(failures, None)
            if failure:
                raise failure
            self.received.append((topic, payload))

        self.consumer._on_message = on_message
        with self.assertLogs("shared.infrastructure.mqtt_consumer", "ERROR"):
            self.client.deliver("qualitrack/nodes/ENV-001/telemetry", b"{}", mid=7)
        self.client.deliver("qualitrack/nodes/ENV-001/telemetry", b'{"kind": "x"}', mid=8)

        self.assertEqual(self.received, [("qualitrack/nodes/ENV-001/telemetry", b'{"kind": "x"}')])
        self.assertEqual(self.client.acknowledged, [(8, 1)])

    def test_acknowledges_a_message_only_after_the_callback_returns(self):
        """The PUBACK goes after the message is handled, so a crash before it leaves the message in the broker."""
        order = []
        self.consumer._on_message = lambda topic, payload: order.append(("handled", self.client.acknowledged[:]))

        self.client.deliver("qualitrack/nodes/ENV-001/telemetry", b"{}", mid=3)

        self.assertEqual(order, [("handled", [])])
        self.assertEqual(self.client.acknowledged, [(3, 1)])

    def test_stop_disconnects_and_stops_the_network_thread(self):
        """stop() disconnects only a started consumer."""
        self.consumer.stop()
        self.consumer.start()
        self.consumer.stop()

        self.assertEqual(self.client.calls[-2:], [("disconnect",), ("loop stop",)])


class PahoClientTestCase(unittest.TestCase):
    """Tests the Paho client the consumer builds by default."""

    def test_keeps_a_persistent_session_with_a_fixed_client_id(self):
        """The broker keeps the messages of the Edge while it is down, and the Edge acknowledges them itself."""
        consumer = MqttTelemetryConsumer(
            "localhost", 1883, "qualitrack-edge", "broker-secret", "qualitrack-edge",
            "qualitrack/nodes/+/telemetry", lambda topic, payload: None,
        )

        self.assertEqual(consumer._client._client_id, b"qualitrack-edge")
        self.assertFalse(consumer._client._clean_session)
        self.assertTrue(consumer._client._manual_ack)


if __name__ == "__main__":
    unittest.main()
