"""DDD anti-corruption layer for the Sync-to-Dashboard context relationship."""

from datetime import datetime

from dashboard.application.errors import (
    EdgeAlreadyLinked,
    EdgeNotLinked,
    LinkingDisabled,
    NodeAlreadyRegistered,
    NodeNotAssigned,
)
from dashboard.domain.entities import EdgeLink, Node, NodeState
from sync.application.errors import (
    CloudSynchronizationDisabled,
    DeviceAlreadyEnrolled,
    DeviceEnrollmentNotAllowed,
    GatewayAlreadyLinked,
    GatewayNotLinked,
)
from sync.application.services import DeviceRegistryApplicationService, GatewayLinkApplicationService

_OPERATIONAL = "OPERATIONAL"


class SyncAntiCorruptionLayer:
    """Translate the link and the cloud registry of Sync into the concepts of the dashboard.

    The errors of the cloud session (``CloudRequestError`` and its subclasses)
    and the ``ValueError`` of invalid credentials pass through unchanged: they
    belong to the shared kernel and to the input of the operator.
    """

    def __init__(
        self,
        gateway_link_service: GatewayLinkApplicationService,
        device_registry_service: DeviceRegistryApplicationService | None,
    ):
        self._gateway_link_service = gateway_link_service
        self._device_registry_service = device_registry_service

    @property
    def enabled(self) -> bool:
        """Whether the cloud synchronization is enabled, so the Edge can be linked."""
        return self._gateway_link_service.enabled

    @property
    def rejected_at(self) -> datetime | None:
        """When the cloud last rejected the linked credentials, or ``None``."""
        return self._gateway_link_service.rejected_at

    def current(self) -> EdgeLink | None:
        """Return the link of the Edge, or ``None`` while it is not linked."""
        link = self._gateway_link_service.current()
        return None if link is None else EdgeLink(link.device_id, link.linked_at)

    def accepts(self, device_id: str, api_key: str) -> bool:
        """Whether these are the linked credentials. It never calls the cloud."""
        return self._gateway_link_service.accepts(device_id, api_key)

    def link(self, device_id: str, api_key: str) -> EdgeLink:
        """Link the Edge once the cloud accepts the credentials.

        Raises:
            LinkingDisabled: If the cloud synchronization is disabled.
            EdgeAlreadyLinked: If the Edge is linked already.
            ValueError: If the credentials are not valid values.
            CloudRequestError: If the cloud refuses them or cannot be reached.
        """
        try:
            link = self._gateway_link_service.link(device_id, api_key)
        except CloudSynchronizationDisabled as error:
            raise LinkingDisabled(str(error)) from error
        except GatewayAlreadyLinked as error:
            raise EdgeAlreadyLinked(str(error)) from error
        return EdgeLink(link.device_id, link.linked_at)

    def unlink(self) -> None:
        """Unlink the Edge from its Edge Gateway.

        Raises:
            EdgeNotLinked: If the Edge is not linked.
        """
        try:
            self._gateway_link_service.unlink()
        except GatewayNotLinked as error:
            raise EdgeNotLinked(str(error)) from error

    def assigned_nodes(self) -> list[Node]:
        """Return the nodes the cloud assigns, registrable when operational and in an environment."""
        if self._device_registry_service is None:
            return []
        return [
            Node(
                node.device_id,
                node.device_type.value,
                node.status.value,
                NodeState.REGISTRABLE
                if node.is_in_environment and node.status.value == _OPERATIONAL
                else NodeState.NOT_REGISTRABLE,
            )
            for node in self._device_registry_service.monitored_devices()
        ]

    def register_node(self, device_id: str, device_type: str) -> str:
        """Register a node the cloud assigns, with the type the cloud gives it.

        Returns:
            The API key of the node, available only once.

        Raises:
            NodeNotAssigned: If the cloud does not assign the node with this
                type, or it is not operational or not in an environment.
            NodeAlreadyRegistered: If the node is registered in this Edge already.
        """
        nodes = [] if self._device_registry_service is None else self._device_registry_service.monitored_devices()
        node = next((node for node in nodes if node.device_id == device_id), None)
        if node is None or node.device_type.value != device_type:
            raise NodeNotAssigned(f"The cloud does not assign {device_id} as {device_type} to this Edge Gateway")
        try:
            return self._device_registry_service.enroll_device(device_id, node.device_type)
        except DeviceEnrollmentNotAllowed as error:
            raise NodeNotAssigned(str(error)) from error
        except DeviceAlreadyEnrolled as error:
            raise NodeAlreadyRegistered(str(error)) from error
