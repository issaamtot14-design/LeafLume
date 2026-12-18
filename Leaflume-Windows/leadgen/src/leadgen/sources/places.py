"""Places content cannot flow to the downloadable lead database."""

from ..config import Issue


def lookup() -> None:
    raise Issue("Places export disabled", "use a permitted first-party source", 3, "policy")
