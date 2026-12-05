"""Domain entities of the Dashboard bounded context."""

import secrets
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from enum import Enum

SESSION_IDLE_TIMEOUT = timedelta(minutes=30)
SESSION_MAX_AGE = timedelta(hours=8)


@dataclass(frozen=True)
class OperatorSession:
    """An operator signed in to the dashboard with the credentials of the Gateway."""

    token: str = field(repr=False)
    csrf_token: str = field(repr=False)
    linked_at: datetime
    created_at: datetime
    last_seen_at: datetime

    @classmethod
    def start(cls, linked_at: datetime, now: datetime) -> "OperatorSession":
        """Open a session, under the link made at ``linked_at``, with fresh session and CSRF tokens.

        The session keeps no credentials: every link has its own ``linked_at``,
        so a new link, even with the same API KEY, ends the sessions of the old one.
        """
        return cls(
            token=secrets.token_urlsafe(32),
            csrf_token=secrets.token_urlsafe(32),
            linked_at=linked_at,
            created_at=now,
            last_seen_at=now,
        )

    def is_active(self, now: datetime) -> bool:
        """Tell whether the session is neither idle for too long nor too old."""
        return (now - self.last_seen_at <= SESSION_IDLE_TIMEOUT
                and now - self.created_at <= SESSION_MAX_AGE)

    def touched(self, now: datetime) -> "OperatorSession":
        """Return a copy of the session marked as used at ``now``."""
        return replace(self, last_seen_at=now)


@dataclass(frozen=True)
class EdgeLink:
    """The Edge Gateway this Edge is linked with, as the dashboard shows it.

    The API key stays in Sync: the dashboard only asks whether some
    credentials are the linked ones.
    """

    device_id: str
    linked_at: datetime


class NodeState(Enum):
    """Where a node the cloud assigns stands in this Edge."""

    REGISTERED = "REGISTERED"
    REVOKED = "REVOKED"
    REGISTRABLE = "REGISTRABLE"
    NOT_REGISTRABLE = "NOT_REGISTRABLE"


@dataclass(frozen=True)
class Node:
    """A node the cloud assigns to the Edge Gateway.

    Attributes:
        device_id: Identifier of the node in the cloud and in this Edge.
        device_type: Type of the node, as the cloud names it.
        status: Status of the node in the cloud, such as ``OPERATIONAL``.
        state: Whether it is registered in this Edge, or can be.
    """

    device_id: str
    device_type: str
    status: str
    state: NodeState


@dataclass(frozen=True)
class EdgeStatus:
    """What the status page of the dashboard shows.

    Attributes:
        link: The Edge Gateway this Edge is linked with.
        health: Health of the Edge, such as ``ok`` or ``degraded``.
        last_cycle_at: When the last synchronization cycle ran, or ``None``.
        nodes: The nodes the cloud assigns, in the order of the registry.
        not_in_cloud: Nodes registered in this Edge that the cloud no longer assigns.
        broker: Connection with the MQTT broker: ``connected``, ``disconnected`` or ``disabled``.
    """

    link: EdgeLink
    health: str
    last_cycle_at: datetime | None
    nodes: tuple[Node, ...]
    not_in_cloud: tuple[str, ...]
    broker: str = "disabled"

