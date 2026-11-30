"""DDD anti-corruption layer for the IAM-to-Dashboard context relationship."""

from iam.application.services import AuthApplicationService


class IamAntiCorruptionLayer:
    """Translate the nodes registered in IAM into what the dashboard shows of them."""

    def __init__(self, iam_authentication_service: AuthApplicationService):
        self._iam_authentication_service = iam_authentication_service

    def registered_nodes(self) -> dict[str, bool]:
        """Return the nodes registered in this Edge, and whether each one is revoked, by identifier."""
        return {
            device.device_id: device.revoked_at is not None
            for device in self._iam_authentication_service.list_devices()
        }
