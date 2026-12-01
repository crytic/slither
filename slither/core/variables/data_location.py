import warnings
from enum import StrEnum


class DataLocation(StrEnum):
    """Where a variable's value lives.

    A StrEnum: a member equals the string Slither used before (`DataLocation.MEMORY ==
    "memory"`) and prints as it, so comparisons with the strings keep working.
    """

    DEFAULT = "default"
    """No location written: a value type, a state variable, or a pre-0.5 reference local"""
    MEMORY = "memory"
    STORAGE = "storage"
    CALLDATA = "calldata"
    TRANSIENT = "transient"
    REFERENCE_TO_STORAGE = "reference_to_storage"
    """SlithIR SSA: the placeholder standing for what a storage pointer parameter points to"""


def as_data_location(location: DataLocation | str) -> DataLocation:
    """location as a DataLocation; a string is accepted, but deprecated"""
    if isinstance(location, DataLocation):
        return location
    warnings.warn(
        f"Passing the location {location!r} as a string is deprecated: use DataLocation",
        DeprecationWarning,
        stacklevel=3,
    )
    return DataLocation(location)
