"""Repository abstractions for the Sync bounded context."""

from typing import Protocol

from sync.domain.entities import GatewayLink, MonitoredDevice


class MonitoredDeviceRepository(Protocol):
    """Persistence contract for the local copy of the cloud device registry."""

    def find_by_device_id(self, device_id: str) -> MonitoredDevice | None:
        """Load a monitored device by the identifier of its node."""
        ...

    def find_all(self) -> list[MonitoredDevice]:
        """Load every monitored device, ordered by identifier."""
        ...

    def replace_all(self, devices: list[MonitoredDevice]) -> None:
        """Make the local copy equal to the devices the cloud registers."""
        ...


class GatewayLinkRepository(Protocol):
    """Persistence contract for the link of the Edge with its Gateway."""

    def find(self) -> GatewayLink | None:
        """Load the link, or ``None`` while the Edge is not linked."""
        ...

    def save(self, link: GatewayLink) -> None:
        """Keep the link, replacing the one that exists."""
        ...

    def delete(self) -> None:
        """Forget the link."""
        ...
