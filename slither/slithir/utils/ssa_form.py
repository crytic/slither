"""
Reading the SSA form of SlithIR.

A node is a basic block. Where several definitions of a variable meet, the node declares
a block parameter (`Node.ssa_block_params`) and each predecessor passes one argument per
parameter on its edge (`Node.ssa_jump_args`). `block_parameters` pairs each parameter
with the arguments it receives.
"""

from collections.abc import Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING

from slither.core.declarations.function import Function
from slither.core.declarations.solidity_variables import SolidityVariableComposed
from slither.core.variables.top_level_variable import TopLevelVariable
from slither.slithir.operations.operation import Operation
from slither.slithir.variables.reference_ssa import ReferenceVariableSSA
from slither.slithir.variables.temporary_ssa import TemporaryVariableSSA
from slither.slithir.variables.local_variable import LocalIRVariable
from slither.slithir.variables.state_variable import StateIRVariable

if TYPE_CHECKING:
    from slither.core.cfg.node import Node

SSAVersion = LocalIRVariable | StateIRVariable
# What a block parameter or a version may receive from outside the function: the arguments
# of the callers (references, top level constants and internal functions among them) and the
# versions of state variables at the end of other functions
IncomingValue = (
    SolidityVariableComposed
    | LocalIRVariable
    | TemporaryVariableSSA
    | ReferenceVariableSSA
    | StateIRVariable
    | TopLevelVariable
    | Function
)


@dataclass(frozen=True, eq=False)
class BlockParameter:
    """A block parameter of `node` and the (predecessor, argument) pairs passed to it.

    The predecessor is None for a value received from outside the function (entry node).
    """

    node: "Node"
    lvalue: SSAVersion
    incoming: tuple[tuple["Node | None", IncomingValue], ...]

    @property
    def read(self) -> list[IncomingValue]:
        """The arguments the parameter receives, in the order of the predecessors."""
        return [argument for _, argument in self.incoming]

    @property
    def is_entry(self) -> bool:
        """A parameter of the entry node, bound by the callers."""
        return self.node.ssa_entry_args is not None

    def __str__(self) -> str:
        arguments = ", ".join(str(argument) for argument in self.read)
        return f"{self.lvalue} = block_parameter({arguments})"


def block_parameters(node: "Node") -> list[BlockParameter]:
    """The block parameters of node, with the arguments of each predecessor."""
    params = node.ssa_block_params
    if not params:
        return []
    entry_args = node.ssa_entry_args
    if entry_args is not None:
        return [
            BlockParameter(node, param, tuple((None, value) for value in values))
            for param, values in zip(params, entry_args, strict=True)
        ]
    incoming: list[list[tuple[Node | None, IncomingValue]]] = [[] for _ in params]
    for father in dict.fromkeys(node.fathers):
        args = father.ssa_jump_args(node)
        if args is None:
            continue
        for position, argument in zip(range(len(params)), args, strict=False):
            incoming[position].append((father, argument))
    return [
        BlockParameter(node, param, tuple(pairs))
        for param, pairs in zip(params, incoming, strict=True)
    ]


SSAStep = Operation | BlockParameter


def ssa_sequence(node: "Node") -> Iterator[SSAStep]:
    """The block parameters of node, then its SSA operations, in order."""
    yield from block_parameters(node)
    yield from node.irs_ssa


def ssa_definitions(node: "Node") -> Iterator[SSAVersion]:
    """The local and state versions node defines, in order."""
    yield from node.ssa_block_params
    for ir in node.irs_ssa:
        lvalue = getattr(ir, "lvalue", None)
        if isinstance(lvalue, (LocalIRVariable, StateIRVariable)):
            yield lvalue
