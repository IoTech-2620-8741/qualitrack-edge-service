"""Messaging interface of the Tracking bounded context (ADR-0022).

Receives the telemetry the nodes publish to the MQTT broker of the station on
``<MQTT_TOPIC_PREFIX>/nodes/{device_id}/telemetry`` and hands it to the same
application service as the REST API (TS55, TS56, TS57). Each message is a flat
JSON object: ``kind`` names the request, ``api_key`` carries the credential of
the node (MQTT 3.1.1 has no headers) and the other fields are the body the REST
route of that ``kind`` accepts, validated with the same request models.

:func:`handle_node_message` is the whole adapter. It knows nothing about the
broker, so it is tested without one; the MQTT client of
:mod:`shared.infrastructure.mqtt_consumer` calls it for every message. A
rejected message is logged and dropped, never raised, so one bad node cannot
stop the reception of the others. The API key is never logged.

Whatever a node writes in a message ends in a rejection, which the consumer
acknowledges; only a failure of the Edge itself, such as a database that cannot
be written, raises and leaves the message in the broker. Otherwise one bad
message would be delivered again on every connection and hold one of the slots
the broker keeps for unacknowledged messages.
"""

import json
import logging
from dataclasses import dataclass
from enum import Enum

from flask import Flask
from pydantic import ValidationError

from tracking.application.errors import DeviceAuthenticationFailed, DeviceTypeNotAllowed
from tracking.domain.enums import DeviceType
from tracking.domain.errors import TelemetryConflict
from tracking.interfaces.services import (
    ActuationEventRequest,
    ContainerReadingRequest,
    EnvironmentReadingRequest,
)

LOGGER = logging.getLogger(__name__)

ENVIRONMENT_READINGS = "environment-readings"
CONTAINER_READINGS = "container-readings"
ACTUATION_EVENT = "actuation-event"

# Request model and node type of each kind of reading, as the REST routes use them.
_READING_KINDS = {
    ENVIRONMENT_READINGS: (EnvironmentReadingRequest, DeviceType.ENVIRONMENTAL_DEVICE),
    CONTAINER_READINGS: (ContainerReadingRequest, DeviceType.CONTAINER_MONITOR),
}


class MessageOutcome(str, Enum):
    """What the Edge did with one message of a node."""

    STORED = "stored"
    """Something new was stored as ``PENDING``."""
    DUPLICATE = "duplicate"
    """An identical message was stored before, so nothing changed."""
    REJECTED = "rejected"
    """The message was dropped; ``reason`` says why."""


@dataclass(frozen=True)
class MessageResult:
    """Outcome of one message, for the log and the tests.

    Attributes:
        outcome: Whether the message was stored, repeated or rejected.
        reason: Why it was rejected; empty otherwise.
    """

    outcome: MessageOutcome
    reason: str = ""


def telemetry_topic_filter(topic_prefix: str) -> str:
    """Return the topic filter the Edge subscribes to, for every node.

    Args:
        topic_prefix: First level of the topics, ``MQTT_TOPIC_PREFIX``.
    """
    return f"{topic_prefix}/nodes/+/telemetry"


def handle_node_message(app: Flask, topic: str, payload: bytes) -> MessageResult:
    """Store the telemetry one node published, as the REST API would.

    The device of the topic must be the ``device_id`` of the body, so a node can
    only publish its own telemetry. The work runs in an application context of
    ``app``, whose teardown closes the database connection of the thread.

    Args:
        app: The Edge application, which holds the ``telemetry_service``.
        topic: Topic the message was published to.
        payload: Raw body of the message.

    Returns:
        Whether the message was stored, repeated or rejected, and why.
    """
    result = _handle(app, topic, payload)
    if result.outcome is MessageOutcome.REJECTED:
        LOGGER.warning("MQTT message on %s rejected: %s", topic, result.reason)
    else:
        LOGGER.debug("MQTT message on %s %s", topic, result.outcome.value)
    return result


def _handle(app: Flask, topic: str, payload: bytes) -> MessageResult:
    topic_device_id = _topic_device_id(topic, app.config["MQTT_TOPIC_PREFIX"])
    if topic_device_id is None:
        return _rejected("not a telemetry topic of a node")
    try:
        message = json.loads(payload)
    except (UnicodeDecodeError, ValueError, RecursionError):
        return _rejected("the payload is not JSON")
    if not isinstance(message, dict):
        return _rejected("the payload is not a JSON object")
    kind = message.pop("kind", None)
    api_key = message.pop("api_key", None)
    if not isinstance(kind, str) or (kind != ACTUATION_EVENT and kind not in _READING_KINDS):
        return _rejected("unknown kind")
    if not isinstance(api_key, str) or not api_key.strip():
        return _rejected("missing api_key")
    request_model = ActuationEventRequest if kind == ACTUATION_EVENT else _READING_KINDS[kind][0]
    try:
        request = request_model.model_validate(message)
    except ValidationError:
        return _rejected(f"invalid {kind} body")
    if request.device_id != topic_device_id:
        return _rejected("the device_id of the body is not the device of the topic")

    with app.app_context():
        service = app.extensions["telemetry_service"]
        try:
            if kind == ACTUATION_EVENT:
                saved = service.record_actuation_event(
                    request.device_id,
                    api_key.strip(),
                    request.action,
                    request.trigger_metric,
                    request.trigger_state,
                    request.result,
                    request.occurred_at,
                    request.profile_version,
                )
            else:
                saved = service.record_readings(
                    request.device_id,
                    api_key.strip(),
                    _READING_KINDS[kind][1],
                    request.measured_at,
                    request.profile_version,
                    request.values(),
                )
        except DeviceAuthenticationFailed:
            return _rejected("invalid device_id or API key")
        except DeviceTypeNotAllowed:
            return _rejected(f"the node type does not send {kind}")
        except TelemetryConflict:
            return _rejected("already sent with different values")
        except ValueError as error:
            return _rejected(str(error))
    return MessageResult(MessageOutcome.STORED if saved.created else MessageOutcome.DUPLICATE)


def _topic_device_id(topic: str, topic_prefix: str) -> str | None:
    """Return the device of ``<prefix>/nodes/{device_id}/telemetry``, or ``None`` for another topic."""
    levels = topic.split("/")
    if len(levels) != 4 or levels[0] != topic_prefix or levels[1] != "nodes" or levels[3] != "telemetry":
        return None
    return levels[2] or None


def _rejected(reason: str) -> MessageResult:
    return MessageResult(MessageOutcome.REJECTED, reason)
