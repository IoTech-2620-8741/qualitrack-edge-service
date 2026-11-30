"""Authenticated HTTP session with the QualiTrack Platform.

Edge Gateways authenticate using their external device identifier
and an API key issued by the Platform IAM.

The API key is sent through the X-API-Key header.
No operator account, JWT or sign-in request is required.
"""

import logging
from typing import Any, Callable, Protocol

import requests

LOGGER = logging.getLogger(__name__)

_TIMEOUT_SECONDS = 10
_API_KEY_HEADER = "X-API-Key"


class CloudRequestError(Exception):
    """Base exception for cloud communication failures."""


class CloudUnavailableError(CloudRequestError):
    """The cloud is unreachable or returned a server error."""


class CloudRejectedError(CloudRequestError):
    """The cloud rejected an authenticated request."""

    def __init__(
        self,
        message: str,
        status_code: int | None = None,
    ):
        super().__init__(message)
        self.status_code = status_code


class CloudNotLinkedError(CloudRequestError):
    """The Edge has no Edge Gateway credentials to talk to the cloud."""

    def __init__(
        self,
        message: str = "The Edge is not linked to an Edge Gateway; "
        "link it in the dashboard",
    ):
        super().__init__(message)


class HttpClient(Protocol):
    """HTTP client contract used by the cloud session."""

    def request(
        self,
        method: str,
        url: str,
        **kwargs: Any,
    ) -> requests.Response:
        ...


class CloudSession:
    """Manage authenticated requests from Edge to Platform.

    Each request uses the API key provisioned for the Gateway.
    Credentials are never exchanged for an additional token.
    """

    def __init__(
        self,
        base_url: str,
        device_id: str | None = None,
        api_key: str | None = None,
        http_client: HttpClient | None = None,
    ):
        self._base_url = base_url.rstrip("/")
        self._http = http_client or requests.Session()
        self._on_rejected: Callable[[str, str], None] | None = None
        # One tuple replaced whole, so a reading thread never sees the
        # device ID of one link with the API key of another.
        self._credentials: tuple[str, str] | None = None

        if device_id is not None or api_key is not None:
            self.set_credentials(device_id, api_key)

    @property
    def is_linked(self) -> bool:
        """Return whether the session holds Gateway credentials."""
        return self._credentials is not None

    @property
    def device_id(self) -> str:
        """Return the Gateway external identifier.

        Raises:
            CloudNotLinkedError: When the session has no credentials.
        """
        return self._linked_credentials()[0]

    def set_credentials(self, device_id: str, api_key: str) -> None:
        """Link the session to an Edge Gateway.

        Raises:
            ValueError: When the device ID or the API key is blank.
        """
        if not device_id or not device_id.strip():
            raise ValueError("Gateway device ID is required")

        if not api_key or not api_key.strip():
            raise ValueError("Gateway API key is required")

        self._credentials = (device_id.strip(), api_key.strip())

    def clear_credentials(self) -> None:
        """Unlink the session from its Edge Gateway."""
        self._credentials = None

    def with_credentials(self, device_id: str, api_key: str) -> "CloudSession":
        """Return another session with the same cloud and HTTP client.

        The copy does not inherit the rejected-credentials callback and
        this session is left untouched.
        """
        return CloudSession(self._base_url, device_id, api_key, self._http)

    def on_rejected_credentials(
        self, callback: Callable[[str, str], None]
    ) -> None:
        """Register who to tell when the cloud answers 401.

        The callback receives the device ID and API key the rejected
        request sent.
        """
        self._on_rejected = callback

    def _linked_credentials(self) -> tuple[str, str]:
        credentials = self._credentials
        if credentials is None:
            raise CloudNotLinkedError()
        return credentials

    def request(
        self,
        method: str,
        path: str,
        json: Any = None,
    ) -> requests.Response:
        """Send an API-key-authenticated cloud request.

        Args:
            method: HTTP method.
            path: Platform API resource path.
            json: Optional JSON request body.

        Returns:
            Cloud HTTP response.

        Raises:
            CloudNotLinkedError: When the session has no credentials.
            CloudUnavailableError: On network or server failures.
            CloudRejectedError: On invalid credentials or
                insufficient Gateway permissions.
        """
        device_id, api_key = self._linked_credentials()
        headers = {
            "Accept": "application/json",
            "Accept-Language": "en",
            _API_KEY_HEADER: api_key,
        }

        try:
            response = self._http.request(
                method,
                f"{self._base_url}{path}",
                json=json,
                headers=headers,
                timeout=_TIMEOUT_SECONDS,
            )
        except requests.RequestException as error:
            raise CloudUnavailableError(
                f"The cloud is not reachable: {error.__class__.__name__}"
            ) from error

        if response.status_code >= 500:
            raise CloudUnavailableError(
                f"The cloud answered {response.status_code}"
            )

        if response.status_code == 401:
            if self._on_rejected is not None:
                self._on_rejected(device_id, api_key)
            raise CloudRejectedError(
                "Invalid Edge Gateway credentials",
                401,
            )

        if response.status_code == 403:
            # The cloud tells why, for example a Gateway in maintenance (platform 2.2.0).
            reason = _cloud_reason(response)
            raise CloudRejectedError(
                "Edge Gateway is not authorized for this resource"
                + (f": {reason}" if reason else ""),
                403,
            )

        return response


def _cloud_reason(response: requests.Response) -> str | None:
    """Return the reason the cloud gave in its error body, if any.

    Args:
        response: Error response of the cloud.

    Returns:
        The ``message`` of a JSON error body, or ``None`` when the body
        has none.
    """
    try:
        body = response.json()
    except ValueError:
        return None
    message = body.get("message") if isinstance(body, dict) else None
    return message.strip() if isinstance(message, str) and message.strip() else None
