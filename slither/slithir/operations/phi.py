from typing import TYPE_CHECKING
from slither.slithir.operations.lvalue import OperationWithLValue
from slither.slithir.utils.utils import is_valid_lvalue
from slither.core.declarations.function import Function
from slither.core.declarations.solidity_variables import SolidityVariableComposed
from slither.core.variables.top_level_variable import TopLevelVariable
from slither.slithir.variables.local_variable import LocalIRVariable
from slither.slithir.variables.reference_ssa import ReferenceVariableSSA
from slither.slithir.variables.state_variable import StateIRVariable
from slither.slithir.variables.temporary_ssa import TemporaryVariableSSA

if TYPE_CHECKING:
    from slither.core.cfg.node import Node

# The phi of a parameter merges the arguments of the callers, which can be references,
# top level constants and internal functions
PhiRValue = (
    SolidityVariableComposed
    | LocalIRVariable
    | TemporaryVariableSSA
    | ReferenceVariableSSA
    | StateIRVariable
    | TopLevelVariable
    | Function
)


class Phi(OperationWithLValue):
    def __init__(
        self, left_variable: LocalIRVariable | StateIRVariable, nodes: set["Node"]
    ) -> None:
        # When Phi operations are created the
        # correct indexes of the variables are not yet computed
        # We store the nodes where the variables are written
        # so we can update the rvalues of the Phi operation
        # after its instantiation
        assert is_valid_lvalue(left_variable)
        assert isinstance(nodes, set)
        super().__init__()
        self._lvalue = left_variable
        self._rvalues: list[PhiRValue] = []
        self._nodes = nodes

    @property
    def read(self) -> list[PhiRValue]:
        return self.rvalues

    @property
    def rvalues(self) -> list[PhiRValue]:
        return self._rvalues

    @rvalues.setter
    def rvalues(self, vals: list[PhiRValue]) -> None:
        self._rvalues = vals

    @property
    def nodes(self) -> set["Node"]:
        return self._nodes

    def __str__(self) -> str:
        lvalue = self.lvalue
        assert lvalue is not None
        return f"{lvalue}({lvalue.type}) := ϕ({[str(v) for v in self.rvalues]})"
