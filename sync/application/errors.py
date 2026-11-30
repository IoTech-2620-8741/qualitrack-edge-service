"""Application errors raised by Sync use cases."""


class CloudSynchronizationDisabled(Exception):
    """Raised when a use case needs the cloud and the synchronization is disabled."""


class DeviceEnrollmentNotAllowed(Exception):
    """The device is not eligible for initial enrollment."""


class DeviceAlreadyEnrolled(Exception):
    """The device already has local IAM credentials."""


class GatewayAlreadyLinked(Exception):
    """The Edge is already linked with an Edge Gateway."""


class GatewayNotLinked(Exception):
    """The Edge is not linked with an Edge Gateway."""
