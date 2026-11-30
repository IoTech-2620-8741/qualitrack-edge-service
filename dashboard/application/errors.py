"""Application errors raised by Dashboard use cases."""


class TooManyAttempts(Exception):
    """Too many failed sign-in attempts in a short time."""


class SignInRejected(Exception):
    """The credentials do not match the ones the Edge is linked with."""
