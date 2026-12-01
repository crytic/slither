"""
Versions an SSA operation defines besides its lvalue.

An operation that may change a variable without naming it as its lvalue defines the new
version of that variable as an explicit result:

- WEAK: the variable an operation writes through a reference (`x[i] = v` defines a new
  version of x). The version is defined just before the operation runs, holding the previous
  value, and the operation writes into it;
- ALIAS: what a storage pointer written through may point to (`p.f = v` defines new
  versions of the state variables p may alias). Defined after the operation;
- STATE: a state variable a call, a modifier's placeholder or an assembly builtin writing
  storage or calling may change. Defined after the operation; its sources are the versions
  the state variable may have at the end of the callee (an internal call) or of any function
  of the contract (an external call, which may reenter, or a placeholder). They depend on
  the contract the function is reached in, so they are not kept here but in the binding's
  links (`slither.slithir.utils.ssa_form.SSALinks`).
"""

from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING

from slither.core.declarations.function import Function
from slither.core.declarations.solidity_variables import SolidityVariableComposed
from slither.core.variables.top_level_variable import TopLevelVariable
from slither.slithir.variables.local_variable import LocalIRVariable
from slither.slithir.variables.reference_ssa import ReferenceVariableSSA
from slither.slithir.variables.state_variable import StateIRVariable
from slither.slithir.variables.temporary_ssa import TemporaryVariableSSA

if TYPE_CHECKING:
    from slither.core.cfg.node import Node
    from slither.slithir.operations.operation import Operation

SSAVersion = LocalIRVariable | StateIRVariable
# What a version may receive from outside the function: the arguments of the callers
# (references, top level constants and internal functions among them) and the versions of
# state variables at the end of other functions
IncomingValue = (
    SolidityVariableComposed
    | LocalIRVariable
    | TemporaryVariableSSA
    | ReferenceVariableSSA
    | StateIRVariable
    | TopLevelVariable
    | Function
)


class ResultKind(Enum):
    WEAK = "weak"
    ALIAS = "alias"
    STATE = "state"


@dataclass(eq=False, slots=True)
class SSAResult:
    """A version `operation` defines besides its lvalue (see the module docstring)."""

    kind: ResultKind
    lvalue: SSAVersion
    # The version before the operation, which the new version updates
    previous: SSAVersion
    # The other values the new version may take that the declaration fixes: the pointer
    # written through (ALIAS). Those of a STATE result are the binding's (SSALinks.sources)
    sources: list[IncomingValue] = field(default_factory=list)
    operation: "Operation | None" = None

    @property
    def node(self) -> "Node":
        assert self.operation is not None
        return self.operation.node

    def __str__(self) -> str:
        values = ", ".join(str(v) for v in [self.previous, *self.sources])
        return f"{self.lvalue} = {self.kind.value}({values})"
