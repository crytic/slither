from typing import TYPE_CHECKING

from slither.core.source_mapping.source_mapping import SourceMapping

if TYPE_CHECKING:
    from slither.core.declarations import Contract


class ContractLevel(SourceMapping):
    """
    This class is used to represent objects that are at the contract level
    The opposite is TopLevel

    """

    # No slots of its own: a StateVariable is also a Variable, and only one base of a class can
    # add slots. The slotted subclasses declare _contract.
    __slots__ = ()
    _contract: "Contract | None"

    def __init__(self) -> None:
        super().__init__()
        # TODO remove all the setters for the child objects
        # And make it a constructor argument
        # This will remove the optional
        self._contract: Contract | None = None

    def set_contract(self, contract: "Contract") -> None:
        # Every concrete subclass has the slot (StateVariable) or a __dict__
        self._contract = contract  # ty: ignore[missing-slot]

    @property
    def contract(self) -> "Contract":
        assert self._contract
        return self._contract
