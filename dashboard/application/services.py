"""Application services of the Dashboard bounded context."""

import threading
from collections import deque
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from dashboard.application.errors import SignInRejected, TooManyAttempts
from dashboard.domain.entities import OperatorSession
from dashboard.domain.repositories import SessionStore
from shared.infrastructure.cloud_session import CloudRequestError
from sync.application.errors import GatewayAlreadyLinked
from sync.application.services import GatewayLinkApplicationService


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

    def __init__(self, gateway_link_service: GatewayLinkApplicationService,
                 session_store: SessionStore, throttle: LoginThrottle,
                 clock: Callable[[], datetime] | None = None):
        self._gateway_link_service = gateway_link_service
        self._session_store = session_store
        self._throttle = throttle
        self._clock = clock or _utc_now

    def sign_in(self, device_id: str, api_key: str) -> OperatorSession:
        """Link the Edge with the credentials, or sign in if it is already linked."""
        self._throttle.check()
        if self._gateway_link_service.current() is None:
            try:
                self._gateway_link_service.link(device_id, api_key)
            except GatewayAlreadyLinked:
                pass  # another technician linked it meanwhile; checked below like any stored link
            except (CloudRequestError, ValueError):
                self._throttle.record_failure()
                raise
            # CloudSynchronizationDisabled is not the operator's mistake: no failure counted.
        link = self._gateway_link_service.current()
        if link is None or not link.accepts(device_id, api_key):
            self._throttle.record_failure()
            raise SignInRejected("The credentials do not match the Edge Gateway of this Edge.")
        session = OperatorSession.start((device_id, api_key), link.linked_at, self._clock())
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
        link = self._gateway_link_service.current()
        # A key the cloud rejects ends every session here: Sync drops the link, and a new link, even with the
        # same credentials, has another linked_at. Equality, not order, so the two clocks never meet.
        if (session.is_active(now) and link is not None and link.linked_at == session.linked_at
                and link.accepts(*session.credentials)):
            session = session.touched(now)
            self._session_store.save(session)
            return session
        self._session_store.remove(token)
        return None

    def sign_out(self, token: str) -> None:
        """End the session of the token."""
        self._session_store.remove(token)

    def unlink(self) -> None:
        """Unlink the Edge from its Gateway and end every session."""
        self._gateway_link_service.unlink()
        self._session_store.clear()
