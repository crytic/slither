from typing import Optional, TYPE_CHECKING

from slither.core.declarations.contract_level import ContractLevel
from slither.core.string_enum import member_of
from slither.core.variables.data_location import DataLocation
from slither.core.variables.variable import Variable

if TYPE_CHECKING:
    from slither.core.cfg.node import Node
    from slither.core.declarations import Contract
    from slither.slithir.operations import Operation


class StateVariable(ContractLevel, Variable):
    __slots__ = ("_contract", "_location", "_node_initialization")

    def __init__(self) -> None:
        super().__init__()
        self._node_initialization: Node | None = None
        self._location: DataLocation | None = None

    def is_declared_by(self, contract: "Contract") -> bool:
        """
        Check if the element is declared by the contract
        :param contract:
        :return:
        """
        return self.contract == contract

    def set_location(self, loc: DataLocation | str) -> None:
        """A string location is deprecated: pass a DataLocation"""
        self._location = member_of(DataLocation, loc)

    @property
    def non_ssa_version(self) -> "StateVariable":
        return self

    @property
    def location(self) -> DataLocation | None:
        """DataLocation.DEFAULT or DataLocation.TRANSIENT; None for a Vyper state variable"""
        return self._location

    @property
    def is_dynamic(self) -> bool:
        """False for a constant, whose value is inlined where it is used rather than stored:
        `bytes constant b = hex"00"` has a fixed size"""
        return not self._is_constant and super().is_dynamic

    @property
    def is_stored(self) -> bool:
        """
        Checks if the state variable is stored, based on it not being constant or immutable or transient.
        """
        return (
            not self._is_constant
            and not self._is_immutable
            and self._location is not DataLocation.TRANSIENT
        )

    @property
    def is_transient(self) -> bool:
        """
        Checks if the state variable is transient. A transient variable can not be constant or immutable.
        """
        return self._location is DataLocation.TRANSIENT

    # endregion
    ###################################################################################
    ###################################################################################
    # region Name
    ###################################################################################
    ###################################################################################

    @property
    def canonical_name(self) -> str:
        return f"{self.contract.name}.{self.name}"

    @property
    def full_name(self) -> str:
        """
        Return the name of the state variable as a function signaure
        str: func_name(type1,type2)
        :return: the function signature without the return values
        """
        name, parameters, _ = self.signature
        return name + "(" + ",".join(parameters) + ")"

    # endregion
    ###################################################################################
    ###################################################################################
    # region IRs (initialization)
    ###################################################################################
    ###################################################################################

    @property
    def node_initialization(self) -> Optional["Node"]:
        """
        Node for the state variable initalization
        :return:
        """
        return self._node_initialization

    @property
    def initializer_irs(self) -> list["Operation"]:
        """The IR of the initial value, in the initializer function (empty without one)"""
        node = self._node_initialization
        return node.irs if node is not None else []

    @node_initialization.setter
    def node_initialization(self, node_initialization):
        self._node_initialization = node_initialization

    # endregion
    ###################################################################################
    ###################################################################################
