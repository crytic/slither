import warnings
from enum import StrEnum


def member_of[E: StrEnum](kind: type[E], value: E | str) -> E:
    """value as a member of the StrEnum kind; a plain string is accepted, but deprecated.

    The members equal their former string values, so code comparing with the strings keeps
    working: only passing a string where a member is expected warns.
    """
    if isinstance(value, kind):
        return value
    warnings.warn(
        f"Passing {value!r} as a string is deprecated: use {kind.__name__}",
        DeprecationWarning,
        stacklevel=3,
    )
    return kind(value)
