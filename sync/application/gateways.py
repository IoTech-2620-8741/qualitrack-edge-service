"""Contracts of the cloud gateways used by the Sync application services.

The infrastructure layer implements them, and ``app.py`` injects the
implementations into the services.
"""
from typing import Protocol

from sync.domain.entities import MonitoredDevice
from tracking.domain.entities import ActuationEvent, EnvironmentalProfile, TelemetryReading
from tracking.domain.enums import SyncStatus


class DeviceRegistryGateway(Protocol):
    """Source of the nodes the cloud registers for the laboratory of the Edge."""

    def fetch_devices(self) -> list[MonitoredDevice]:
        """Read the environmental devices and container monitors of the laboratory."""
        ...


class ProfileGateway(Protocol):
    """Source of the environmental profile each node applies."""

    def fetch_profile(self, device: MonitoredDevice) -> EnvironmentalProfile | None:
        """Read the profile of a node, or ``None`` when the cloud has none yet."""
        ...


class TelemetryGateway(Protocol):
    """Destination of the readings and actions the Edge keeps pending.

    Each method returns ``SYNCED`` when the cloud accepts the record (also when
    it already had it) and ``REJECTED`` when it refuses it for good. It raises
    ``CloudRequestError`` when the cloud cannot answer now, so the record stays
    pending.
    """

    def send_reading(self, device: MonitoredDevice, reading: TelemetryReading) -> SyncStatus:
        """Send one reading to the cloud route of its node."""
        ...

    def send_actuation_event(self, device: MonitoredDevice, event: ActuationEvent) -> SyncStatus:
        """Send one action to the cloud route of its container monitor."""
        ...


class CredentialGateway(Protocol):
    """Checks and applies the credentials of the Edge Gateway in the cloud session."""

    def verify(self, device_id: str, api_key: str) -> list[MonitoredDevice]:
        """Ask the cloud for the nodes of the Gateway with these credentials.

        Raises:
            CloudRejectedError: If the cloud refuses the credentials.
            CloudUnavailableError: If the cloud cannot be reached.
        """
        ...

    def activate(self, device_id: str, api_key: str) -> None:
        """Make the cloud session send these credentials."""
        ...

    def deactivate(self) -> None:
        """Make the cloud session forget its credentials."""
        ...
