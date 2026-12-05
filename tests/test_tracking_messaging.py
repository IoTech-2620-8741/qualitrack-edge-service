import json
import unittest
from unittest.mock import patch

from peewee import OperationalError

from app import create_app
from iam.domain.enums import DeviceType as IamDeviceType
from tracking.infrastructure.models import ActuationEvent as ActuationEventModel
from tracking.infrastructure.models import TelemetryReading as TelemetryReadingModel
from shared.infrastructure.mqtt_consumer import MqttTelemetryConsumer
from tests.test_mqtt_consumer import FakePahoClient
from tracking.interfaces.messaging import (
    MessageOutcome,
    handle_node_message,
    telemetry_topic_filter,
)

ENVIRONMENT_NODE = "ENV-MQTT-01"
CONTAINER_NODE = "CNT-MQTT-01"


def topic(device_id):
    return f"qualitrack/nodes/{device_id}/telemetry"


class HandleNodeMessageTestCase(unittest.TestCase):
    """Tests the reception of the telemetry the nodes publish to the MQTT broker (ADR-0022).

    The messages go through the same request models and application service as
    the REST routes, without a broker: a valid message is stored as PENDING, a
    repeated one changes nothing, and a message with a wrong API key, an unknown
    kind, invalid fields or a device that is not the one of the topic is
    rejected without storing anything and without raising.
    """

    @classmethod
    def setUpClass(cls):
        cls.app = create_app()
        service = cls.app.extensions["iam_authentication_service"]
        cls.environment_key = service.register_device(ENVIRONMENT_NODE, IamDeviceType.ENVIRONMENTAL_DEVICE).api_key
        cls.container_key = service.register_device(CONTAINER_NODE, IamDeviceType.CONTAINER_MONITOR).api_key

    def environment_message(self, **overrides):
        message = {
            "kind": "environment-readings",
            "api_key": self.environment_key,
            "device_id": ENVIRONMENT_NODE,
            "measured_at": "2026-12-05T10:00:00-05:00",
            "profile_version": 3,
            "air_quality": 412.5,
            "luminosity": 230.0,
            "motion": False,
        }
        message.update(overrides)
        return {name: value for name, value in message.items() if value is not None}

    def publish(self, message, device_id=ENVIRONMENT_NODE, message_topic=None):
        payload = message if isinstance(message, bytes) else json.dumps(message).encode()
        # Every message is logged; the logs are kept to check that no API key reaches them.
        with self.assertLogs("tracking.interfaces.messaging", "DEBUG") as logs:
            result = handle_node_message(self.app, message_topic or topic(device_id), payload)
        self.logged = "\n".join(logs.output)
        return result

    def readings_of(self, device_id, measured_at):
        return list(
            TelemetryReadingModel.select().where(
                TelemetryReadingModel.device_id == device_id,
                TelemetryReadingModel.measured_at == measured_at,
            )
        )

    def test_stores_the_readings_of_a_valid_message_as_pending(self):
        """A valid environment message stores one PENDING reading per metric."""
        result = self.publish(self.environment_message(measured_at="2026-12-05T10:00:00-05:00"))

        self.assertEqual(result.outcome, MessageOutcome.STORED)
        readings = self.readings_of(ENVIRONMENT_NODE, "2026-12-05T15:00:00Z")
        self.assertEqual(sorted(reading.metric for reading in readings), ["AIR_QUALITY", "LUMINOSITY", "MOTION"])
        self.assertEqual({reading.sync_status for reading in readings}, {"PENDING"})
        self.assertEqual({reading.profile_version for reading in readings}, {3})

    def test_a_repeated_message_is_stored_once(self):
        """The broker may deliver a message twice: the second one changes nothing."""
        message = self.environment_message(measured_at="2026-12-05T10:01:00-05:00")

        first = self.publish(message)
        second = self.publish(message)

        self.assertEqual(first.outcome, MessageOutcome.STORED)
        self.assertEqual(second.outcome, MessageOutcome.DUPLICATE)
        self.assertEqual(len(self.readings_of(ENVIRONMENT_NODE, "2026-12-05T15:01:00Z")), 3)

    def test_rejects_a_wrong_or_missing_api_key_without_storing(self):
        """A message with a wrong or missing API key stores nothing."""
        for api_key in ("wrong-key", "", None):
            with self.subTest(api_key=api_key):
                result = self.publish(self.environment_message(
                    api_key=api_key, measured_at="2026-12-05T10:02:00-05:00"
                ))

                self.assertEqual(result.outcome, MessageOutcome.REJECTED)
                self.assertIn("rejected", self.logged)
                if api_key:
                    self.assertNotIn(api_key, self.logged)
        self.assertEqual(self.readings_of(ENVIRONMENT_NODE, "2026-12-05T15:02:00Z"), [])

    def test_rejects_a_device_id_that_is_not_the_device_of_the_topic(self):
        """A node can only publish its own telemetry."""
        result = self.publish(
            self.environment_message(measured_at="2026-12-05T10:03:00-05:00"), device_id="ENV-OTHER"
        )

        self.assertEqual(result.outcome, MessageOutcome.REJECTED)
        self.assertIn("device of the topic", result.reason)
        self.assertEqual(self.readings_of(ENVIRONMENT_NODE, "2026-12-05T15:03:00Z"), [])

    def test_rejects_unknown_kinds_invalid_bodies_and_other_topics(self):
        """Unknown kinds, fields the REST route refuses, non-JSON payloads and other topics are rejected."""
        cases = (
            ("unknown kind", self.publish(self.environment_message(kind="humidity-readings"))),
            ("missing kind", self.publish(self.environment_message(kind=None))),
            ("extra field", self.publish(self.environment_message(temperature=21.5))),
            ("time without offset", self.publish(self.environment_message(measured_at="2026-12-05T10:04:00"))),
            ("not JSON", self.publish(b"\xff not json")),
            ("not an object", self.publish(b"[1, 2]")),
            ("kind is a list", self.publish(self.environment_message(kind=[]))),
            ("kind is an object", self.publish(self.environment_message(kind={}))),
            ("kind is a number", self.publish(self.environment_message(kind=1))),
            ("api_key is an object", self.publish(self.environment_message(api_key={"key": "x"}))),
            ("too deeply nested", self.publish(b"[" * 100_000 + b"]" * 100_000)),
            ("other topic", self.publish(
                self.environment_message(), message_topic=f"qualitrack/nodes/{ENVIRONMENT_NODE}/commands"
            )),
            ("other prefix", self.publish(
                self.environment_message(), message_topic=f"other/nodes/{ENVIRONMENT_NODE}/telemetry"
            )),
        )
        for name, result in cases:
            with self.subTest(name):
                self.assertEqual(result.outcome, MessageOutcome.REJECTED)

    def test_rejects_telemetry_the_type_of_the_node_does_not_send(self):
        """An environmental device cannot publish container readings or actions."""
        result = self.publish(self.environment_message(
            kind="container-readings", air_quality=None, motion=None, luminosity=None, temperature=21.5,
        ))

        self.assertEqual(result.outcome, MessageOutcome.REJECTED)
        self.assertIn("node type", result.reason)

    def test_rejects_a_retry_that_changes_a_stored_reading(self):
        """The same observation with another value is a conflict, as in the REST route."""
        self.publish(self.environment_message(measured_at="2026-12-05T10:05:00-05:00", air_quality=400.0))

        result = self.publish(self.environment_message(measured_at="2026-12-05T10:05:00-05:00", air_quality=999.0))

        self.assertEqual(result.outcome, MessageOutcome.REJECTED)
        self.assertIn("different values", result.reason)

    def test_stores_the_readings_and_actions_of_a_container_monitor(self):
        """A container monitor publishes its readings and its actuation events."""
        readings = self.publish({
            "kind": "container-readings",
            "api_key": self.container_key,
            "device_id": CONTAINER_NODE,
            "measured_at": "2026-12-05T15:06:00Z",
            "temperature": 6.5,
            "humidity": 41.0,
        }, device_id=CONTAINER_NODE)
        event = self.publish({
            "kind": "actuation-event",
            "api_key": self.container_key,
            "device_id": CONTAINER_NODE,
            "action": "COOLING_ON",
            "trigger_metric": "TEMPERATURE",
            "trigger_state": "CRITICAL",
            "result": "EXECUTED",
            "occurred_at": "2026-12-05T15:06:01Z",
        }, device_id=CONTAINER_NODE)

        self.assertEqual(readings.outcome, MessageOutcome.STORED)
        self.assertEqual(event.outcome, MessageOutcome.STORED)
        self.assertEqual(len(self.readings_of(CONTAINER_NODE, "2026-12-05T15:06:00Z")), 2)
        stored_event = ActuationEventModel.get(
            ActuationEventModel.device_id == CONTAINER_NODE,
            ActuationEventModel.occurred_at == "2026-12-05T15:06:01Z",
        )
        self.assertEqual((stored_event.action, stored_event.sync_status), ("COOLING_ON", "PENDING"))

    def test_the_consumer_acknowledges_every_message_a_node_got_wrong(self):
        """Bad data is rejected and acknowledged, so it is not delivered again and does not hold the broker."""
        client = FakePahoClient("qualitrack-edge")
        consumer = MqttTelemetryConsumer(
            "mosquitto", 1883, "qualitrack-edge", "broker-secret", "qualitrack-edge",
            telemetry_topic_filter("qualitrack"),
            lambda message_topic, payload: handle_node_message(self.app, message_topic, payload),
            client_factory=lambda client_id: client,
        )
        payloads = [
            json.dumps(self.environment_message(kind=[])).encode(),
            json.dumps(self.environment_message(kind={})).encode(),
            json.dumps(self.environment_message(kind="nope")).encode(),
            json.dumps(self.environment_message(api_key="wrong-key")).encode(),
            b"[" * 100_000 + b"]" * 100_000,
        ]

        with self.assertLogs("tracking.interfaces.messaging", "WARNING"):
            for mid, payload in enumerate(payloads, start=1):
                client.deliver(topic(ENVIRONMENT_NODE), payload, mid=mid)

        self.assertEqual(client.acknowledged, [(mid, 1) for mid in range(1, len(payloads) + 1)])
        self.assertIsNotNone(consumer)

    def test_a_database_failure_leaves_the_message_unacknowledged(self):
        """A failure of the Edge raises, so the consumer leaves the message in the broker."""
        client = FakePahoClient("qualitrack-edge")
        MqttTelemetryConsumer(
            "mosquitto", 1883, "qualitrack-edge", "broker-secret", "qualitrack-edge",
            telemetry_topic_filter("qualitrack"),
            lambda message_topic, payload: handle_node_message(self.app, message_topic, payload),
            client_factory=lambda client_id: client,
        )
        message = json.dumps(self.environment_message(measured_at="2026-12-05T10:09:00-05:00")).encode()

        with patch.object(
            self.app.extensions["telemetry_service"], "record_readings", side_effect=OperationalError("database is locked")
        ), self.assertLogs("shared.infrastructure.mqtt_consumer", "ERROR"):
            client.deliver(topic(ENVIRONMENT_NODE), message, mid=9)

        self.assertEqual(client.acknowledged, [])

    def test_the_topic_filter_covers_every_node(self):
        """The Edge subscribes to the telemetry topic of every node under its prefix."""
        self.assertEqual(telemetry_topic_filter("qualitrack"), "qualitrack/nodes/+/telemetry")


if __name__ == "__main__":
    unittest.main()
