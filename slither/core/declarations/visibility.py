from enum import StrEnum


class Visibility(StrEnum):
    """The visibility of a function or a variable.

    A StrEnum: a member equals the string Slither used before (`Visibility.PUBLIC == "public"`)
    and prints as it.
    """

    PUBLIC = "public"
    EXTERNAL = "external"
    INTERNAL = "internal"
    PRIVATE = "private"
    DEFAULT = "default"
    """No visibility written, in the AST of old solc versions"""


class ContractKind(StrEnum):
    """What a contract declaration declares; a StrEnum like Visibility"""

    CONTRACT = "contract"
    INTERFACE = "interface"
    LIBRARY = "library"
