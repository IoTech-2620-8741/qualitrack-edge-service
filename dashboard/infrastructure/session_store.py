"""In-memory session store of the Dashboard bounded context."""

import threading

from dashboard.domain.entities import OperatorSession


# shortcut: sessions live in the memory of the single Gunicorn worker (ADR-0010) and a restart signs everyone out; move them to SQLite if the Edge ever runs several workers.
class InMemorySessionStore:
    """Keeps the sessions in a dictionary guarded by a lock."""

    def __init__(self):
        self._sessions: dict[str, OperatorSession] = {}
        self._lock = threading.Lock()

    def add(self, session: OperatorSession) -> None:
        with self._lock:
            self._sessions[session.token] = session

    def find(self, token: str) -> OperatorSession | None:
        with self._lock:
            return self._sessions.get(token)

    def save(self, session: OperatorSession) -> None:
        with self._lock:
            # Only replace: a session removed meanwhile must not come back.
            if session.token in self._sessions:
                self._sessions[session.token] = session

    def remove(self, token: str) -> None:
        with self._lock:
            self._sessions.pop(token, None)

    def clear(self) -> None:
        with self._lock:
            self._sessions.clear()
