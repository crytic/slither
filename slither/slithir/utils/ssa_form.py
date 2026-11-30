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

from slither.slithir.operations.operation import Operation
from slither.slithir.operations.ssa_result import (
    IncomingValue,
    ResultKind,
    SSAResult,
    SSAVersion,
)
from slither.slithir.variables.local_variable import LocalIRVariable
from slither.slithir.variables.state_variable import StateIRVariable

if TYPE_CHECKING:
    from slither.core.cfg.node import Node


@dataclass(frozen=True, eq=False, slots=True)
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


SSAStep = Operation | BlockParameter | SSAResult


def ssa_sequence(node: "Node") -> Iterator[SSAStep]:
    """The definitions and operations of node in execution order: the block parameters, then
    each SSA operation, preceded by its WEAK results and followed by its other results."""
    yield from block_parameters(node)
    for ir in node.irs_ssa:
        results = ir.ssa_results
        yield from (r for r in results if r.kind is ResultKind.WEAK)
        yield ir
        yield from (r for r in results if r.kind is not ResultKind.WEAK)


def ssa_definitions(node: "Node") -> Iterator[SSAVersion]:
    """The local and state versions node defines, in order."""
    for step in ssa_sequence(node):
        lvalue = getattr(step, "lvalue", None)
        if isinstance(lvalue, (LocalIRVariable, StateIRVariable)):
            yield lvalue
