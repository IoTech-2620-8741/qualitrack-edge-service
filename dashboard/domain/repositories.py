"""Repository abstractions for the Dashboard bounded context."""

from typing import Protocol

from dashboard.domain.entities import OperatorSession


class SessionStore(Protocol):
    """Holds the sessions of the signed-in operators."""

    def add(self, session: OperatorSession) -> None:
        """Store a new session."""
        ...

    def find(self, token: str) -> OperatorSession | None:
        """Load a session by its token."""
        ...

    def save(self, session: OperatorSession) -> None:
        """Replace the stored session that has the same token."""
        ...

    def remove(self, token: str) -> None:
        """Forget a session, if it exists."""
        ...

    def clear(self) -> None:
        """Forget every session."""
        ...
