"""Application errors raised by Dashboard use cases."""


class TooManyAttempts(Exception):
    """Too many failed sign-in attempts in a short time."""


class SignInRejected(Exception):
    """The credentials do not match the ones the Edge is linked with."""


class LinkingDisabled(Exception):
    """The cloud synchronization is disabled, so the Edge cannot be linked."""


class EdgeAlreadyLinked(Exception):
    """The Edge is linked already."""


class EdgeNotLinked(Exception):
    """The Edge is not linked."""


class NodeNotAssigned(Exception):
    """The cloud does not assign this node, with this type, to the Edge Gateway, or it is not operational."""


class NodeAlreadyRegistered(Exception):
    """The node is registered in this Edge already."""
