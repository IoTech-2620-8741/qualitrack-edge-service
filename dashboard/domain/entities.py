"""Domain entities of the Dashboard bounded context."""

import secrets
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta

SESSION_IDLE_TIMEOUT = timedelta(minutes=30)
SESSION_MAX_AGE = timedelta(hours=8)


@dataclass(frozen=True)
class OperatorSession:
    """An operator signed in to the dashboard with the credentials of the Gateway."""

    token: str = field(repr=False)
    csrf_token: str = field(repr=False)
    credentials: tuple[str, str] = field(repr=False)
    linked_at: datetime
    created_at: datetime
    last_seen_at: datetime

    @classmethod
    def start(cls, credentials: tuple[str, str], linked_at: datetime, now: datetime) -> "OperatorSession":
        """Open a session, under the link made at ``linked_at``, with fresh session and CSRF tokens."""
        return cls(
            token=secrets.token_urlsafe(32),
            csrf_token=secrets.token_urlsafe(32),
            credentials=credentials,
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
