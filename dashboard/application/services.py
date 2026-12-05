"""Application services of the Dashboard bounded context."""

import threading
from collections import deque
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from dashboard.application.errors import EdgeAlreadyLinked, SignInRejected, TooManyAttempts
from dashboard.domain.entities import EdgeLink, EdgeStatus, Node, NodeState, OperatorSession
from dashboard.domain.repositories import SessionStore
from dashboard.integration.iam_anti_corruption_layer import IamAntiCorruptionLayer
from dashboard.integration.sync_anti_corruption_layer import SyncAntiCorruptionLayer
from shared.infrastructure.cloud_session import CloudRequestError
from shared.infrastructure.health import BrokerHealth, EdgeHealthCheck


def _broker_state(broker: BrokerHealth) -> str:
    """Word the status page shows for the connection with the MQTT broker."""
    if not broker.enabled:
        return "disabled"
    return "connected" if broker.connected else "disconnected"


def _utc_now() -> datetime:
    return datetime.now(UTC)


class LoginThrottle:
    """Limits the failed sign-in attempts within a sliding window."""

    def __init__(self, max_failures: int = 5, window: timedelta = timedelta(minutes=1),
                 clock: Callable[[], datetime] | None = None):
        self._max_failures = max_failures
        self._window = window
        self._clock = clock or _utc_now
        self._failures: deque[datetime] = deque()
        self._lock = threading.Lock()

    def check(self) -> None:
        """Raise ``TooManyAttempts`` while the recent failures reach the limit."""
        with self._lock:
            self._drop_old(self._clock())
            if len(self._failures) >= self._max_failures:
                raise TooManyAttempts("Too many failed attempts, try again in a minute.")

    def record_failure(self) -> None:
        """Count a failed attempt."""
        with self._lock:
            now = self._clock()
            self._drop_old(now)
            self._failures.append(now)

    def _drop_old(self, now: datetime) -> None:
        while self._failures and now - self._failures[0] > self._window:
            self._failures.popleft()


class DashboardAccessService:
    """Signs operators in with the credentials of the Gateway and keeps their sessions."""

    def __init__(self, edge_link: SyncAntiCorruptionLayer,
                 session_store: SessionStore, throttle: LoginThrottle,
                 clock: Callable[[], datetime] | None = None):
        self._edge_link = edge_link
        self._session_store = session_store
        self._throttle = throttle
        self._clock = clock or _utc_now

    def sign_in(self, device_id: str, api_key: str) -> OperatorSession:
        """Link the Edge with the credentials, or sign in if it is already linked."""
        self._throttle.check()
        if self._edge_link.current() is None:
            try:
                self._edge_link.link(device_id, api_key)
            except EdgeAlreadyLinked:
                pass  # another technician linked it meanwhile; checked below like any stored link
            except (CloudRequestError, ValueError):
                self._throttle.record_failure()
                raise
            # LinkingDisabled is not the operator's mistake: no failure counted.
        link = self._edge_link.current()
        if link is None or not self._edge_link.accepts(device_id, api_key):
            self._throttle.record_failure()
            raise SignInRejected("The credentials do not match the Edge Gateway of this Edge.")
        session = OperatorSession.start(link.linked_at, self._clock())
        self._session_store.add(session)
        return session

    def session(self, token: str | None) -> OperatorSession | None:
        """Return the active session of the token and mark it as used."""
        if token is None:
            return None
        session = self._session_store.find(token)
        if session is None:
            return None
        now = self._clock()
        link = self._edge_link.current()
        # A key the cloud rejects ends every session here: Sync drops the link, and a new link, even with the
        # same credentials, has another linked_at. Equality, not order, so the two clocks never meet.
        if session.is_active(now) and link is not None and link.linked_at == session.linked_at:
            session = session.touched(now)
            self._session_store.save(session)
            return session
        self._session_store.remove(token)
        return None

    def sign_out(self, token: str) -> None:
        """End the session of the token."""
        self._session_store.remove(token)

    def unlink(self) -> None:
        """Unlink the Edge from its Gateway and end every session.

        Raises:
            EdgeNotLinked: If the Edge is not linked.
        """
        self._edge_link.unlink()
        self._session_store.clear()


class EdgeAdministrationService:
    """Shows the status of the Edge and registers the nodes the cloud assigns to it (ADR-0020)."""

    def __init__(self, edge_link: SyncAntiCorruptionLayer, local_nodes: IamAntiCorruptionLayer,
                 health_check: EdgeHealthCheck):
        self._edge_link = edge_link
        self._local_nodes = local_nodes
        self._health_check = health_check

    @property
    def enabled(self) -> bool:
        """Whether the cloud synchronization is enabled, so the dashboard can link the Edge."""
        return self._edge_link.enabled

    @property
    def rejected_at(self) -> datetime | None:
        """When the cloud last rejected the linked credentials, or ``None``."""
        return self._edge_link.rejected_at

    def current_link(self) -> EdgeLink | None:
        """Return the link of the Edge, or ``None`` while it is not linked."""
        return self._edge_link.current()

    def status(self) -> EdgeStatus | None:
        """Return what the status page shows, or ``None`` while the Edge is not linked."""
        link = self._edge_link.current()
        if link is None:
            return None
        registered = self._local_nodes.registered_nodes()
        nodes = tuple(self._in_this_edge(node, registered) for node in self._edge_link.assigned_nodes())
        report = self._health_check.report()
        return EdgeStatus(
            link=link,
            health=report.status.value,
            last_cycle_at=report.cloud_sync.last_cycle_at,
            nodes=nodes,
            not_in_cloud=tuple(sorted(registered.keys() - {node.device_id for node in nodes})),
            broker=_broker_state(report.broker),
        )

    def register_node(self, device_id: str, device_type: str) -> str:
        """Register a node the cloud assigns to this Edge and return its API key, shown once.

        Raises:
            NodeNotAssigned: If the cloud does not assign it with this type, or it is not operational.
            NodeAlreadyRegistered: If it is registered in this Edge already.
        """
        return self._edge_link.register_node(device_id, device_type)

    @staticmethod
    def _in_this_edge(node: Node, registered: dict[str, bool]) -> Node:
        if node.device_id not in registered:
            return node
        return replace(node, state=NodeState.REVOKED if registered[node.device_id] else NodeState.REGISTERED)
