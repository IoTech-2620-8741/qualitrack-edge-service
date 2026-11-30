"""Cloud gateway that checks and applies the credentials of the Edge Gateway."""
from shared.infrastructure.cloud_session import CloudSession
from sync.domain.entities import MonitoredDevice
from sync.infrastructure.cloud_registry_gateway import CloudDeviceRegistryGateway


class CloudCredentialGateway:
    """Verify candidate credentials against the cloud and set them in the session."""

    def __init__(self, cloud_session: CloudSession):
        self._cloud_session = cloud_session

    def verify(self, device_id: str, api_key: str) -> list[MonitoredDevice]:
        """Read the nodes of the Gateway with the candidate credentials only."""
        candidate = self._cloud_session.with_credentials(device_id, api_key)
        return CloudDeviceRegistryGateway(candidate).fetch_devices()

    def activate(self, device_id: str, api_key: str) -> None:
        self._cloud_session.set_credentials(device_id, api_key)

    def deactivate(self) -> None:
        self._cloud_session.clear_credentials()
