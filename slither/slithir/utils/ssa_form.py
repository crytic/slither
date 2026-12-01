"""
Reading the SSA form of SlithIR.

A node is a basic block. Where several definitions of a variable meet, the node declares
a block parameter (`Node.ssa_block_params`) and each predecessor passes one argument per
parameter on its edge (`Node.ssa_jump_args`). `block_parameters` pairs each parameter
with the arguments it receives.

What the SSA of a function receives from other functions depends on the contract it is
reached in (its binding): the values of the entry parameters and the sources of the STATE
results of calls and placeholders, and what its storage pointers refer to through the
storage its callers pass. They are the binding's `SSALinks`, not part of the IR, and every
reader of those values takes them explicitly.
"""

from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from slither.slithir.operations.operation import Operation
from slither.slithir.operations.ssa_result import (
    IncomingValue,
    ResultKind,
    SSAResult,
    SSAVersion,
)

if TYPE_CHECKING:
    from slither.core.cfg.node import Node
    from slither.slithir.variables.local_variable import LocalIRVariable, RefersTo


@dataclass(eq=False, slots=True)
class SSALinks:
    """What the SSA of one binding receives from other functions (Function.link_ssa).

    - entry_args: the values each block parameter of `entry` may receive from outside the
      function, in the order of the parameters. A parameter of the function receives the
      arguments of its internal call sites, and a state variable its versions at the end of
      every function of the contract and its initial version. A function callable from
      outside also receives arguments it cannot see: the values listed are those the IR
      knows;
    - state_sources: the sources of each STATE result (see `SSAResult`);
    - pointers: what each storage pointer version refers to, for the versions whose targets
      come from the callers (a storage parameter, and the pointers merged with it). The
      targets the function's own code gives are its `LocalIRVariable.refers_to`.
    """

    entry: "Node | None" = None
    entry_args: list[list[IncomingValue]] = field(default_factory=list)
    state_sources: dict[SSAResult, list[IncomingValue]] = field(default_factory=dict)
    pointers: "dict[LocalIRVariable, RefersTo]" = field(default_factory=dict)

    def refers_to(self, version: "LocalIRVariable") -> "RefersTo":
        """What the storage pointer version refers to in this binding (nothing for a version
        that is not a storage pointer)."""
        if not version.is_storage:
            return set()
        bound = self.pointers.get(version)
        return version.refers_to if bound is None else bound

    def sources(self, result: SSAResult) -> list[IncomingValue]:
        """The values besides the previous version that result may take."""
        if result.kind is ResultKind.STATE:
            return list(self.state_sources.get(result, ()))
        return list(result.sources)

    def read(self, step: "SSAStep") -> list[object]:
        """The values step reads: an operation's operands, a block parameter's arguments, or
        the previous version and the sources of a result."""
        if isinstance(step, SSAResult):
            return [step.previous, *self.sources(step)]
        return list(step.read)


def pointer_targets(version: "LocalIRVariable") -> "RefersTo":
    """`SSALinks.refers_to` of version in the binding of the function it belongs to."""
    return version.function.ssa_links.refers_to(version)


@dataclass(frozen=True, eq=False, slots=True)
class BlockParameter:
    """A block parameter of `node` and the (predecessor, argument) pairs passed to it.

    The predecessor is None for a value received from outside the function (entry node,
    `is_entry`: bound by the callers).
    """

    node: "Node"
    lvalue: SSAVersion
    incoming: tuple[tuple["Node | None", IncomingValue], ...]
    is_entry: bool = False

    @property
    def read(self) -> list[IncomingValue]:
        """The arguments the parameter receives, in the order of the predecessors."""
        return [argument for _, argument in self.incoming]

    def __str__(self) -> str:
        arguments = ", ".join(str(argument) for argument in self.read)
        return f"{self.lvalue} = block_parameter({arguments})"


def block_parameters(node: "Node", links: SSALinks) -> list[BlockParameter]:
    """The block parameters of node, with the arguments of each predecessor (of the callers
    for the entry node, from the binding's links)."""
    params = node.ssa_block_params
    if not params:
        return []
    if node is links.entry:
        return [
            BlockParameter(node, param, tuple((None, value) for value in values), True)
            for param, values in zip(params, links.entry_args, strict=True)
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


def ssa_sequence(node: "Node", links: SSALinks) -> Iterator[SSAStep]:
    """The definitions and operations of node in execution order: the block parameters, then
    each SSA operation, preceded by its WEAK results and followed by its other results."""
    yield from block_parameters(node, links)
    for ir in node.irs_ssa:
        results = ir.ssa_results
        yield from (r for r in results if r.kind is ResultKind.WEAK)
        yield ir
        yield from (r for r in results if r.kind is not ResultKind.WEAK)
