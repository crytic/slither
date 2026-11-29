"""Results of the storage pointer analysis: function summaries and per-function facts."""

from collections.abc import Mapping
from dataclasses import dataclass, field

from slither.analyses.access_path import AccessPath, ParamRoot
from slither.analyses.storage_pointer.domain import EMPTY, CallBinding, PathSet
from slither.core.cfg.node import Node
from slither.core.declarations.function import Function
from slither.core.variables.local_variable import LocalVariable
from slither.slithir.operations import InternalCall, LibraryCall, Operation

StorageCall = InternalCall | LibraryCall


def storage_callee(ir: Operation) -> Function | None:
    """The function called by ir if it can receive or return storage references.

    Internal calls (including modifiers and internal library functions, which solc
    inlines) and library calls (DELEGATECALLs that receive storage slots) qualify.
    """
    if isinstance(ir, (InternalCall, LibraryCall)) and isinstance(ir.function, Function):
        return ir.function
    return None


@dataclass(frozen=True)
class FunctionSummary:
    """What a function does to the storage it receives, in terms of its own parameters.

    Paths rooted at `ParamRoot(function, i)` stand for what storage parameter i points
    to; keys `argument_key(function, j)` for the value of parameter j. Callers substitute
    both (`domain.substitute`).

    returns: paths each return value may refer to (empty for non-storage returns)
    writes/reads: locations written/read by the function and, transitively, its callees
    write_dependencies: for each storage parameter written, the indexes of the value
        parameters whose value may be stored there
    """

    returns: tuple[PathSet, ...] = ()
    writes: PathSet = EMPTY
    reads: PathSet = EMPTY
    write_dependencies: Mapping[ParamRoot, frozenset[int]] = field(default_factory=dict)


EMPTY_SUMMARY = FunctionSummary()


@dataclass(frozen=True)
class CallInfo:
    """A call to a function that may receive or return storage references.

    binding: the callee's parameters bound to the caller's arguments
    writes/reads: the callee summary's accesses, in the caller's terms
    write_dependencies: caller location -> argument indexes whose value the callee
        stores there
    """

    binding: CallBinding
    writes: PathSet
    reads: PathSet
    write_dependencies: Mapping[AccessPath, frozenset[int]]


@dataclass
class FunctionPointsTo:
    """The analysis of one function, in terms of its own parameters.

    points_to: SSA variable -> paths it may refer to (storage references only)
    node_reads/node_writes: storage accessed by the operations of each node itself
        (accesses inside callees are in `calls`)
    stores: operation writing through a reference -> the locations it writes
    written_through: storage pointers written through at each node (`p.a = 1`)
    repointed: storage pointers assigned at each node (`p = s`)
    calls: SSA call operation -> its CallInfo
    ssa_calls: call operation of node.irs -> its counterpart in node.irs_ssa
    by_variable: non-SSA variable -> union of the points-to sets of its versions
    """

    function: Function
    summary: FunctionSummary = EMPTY_SUMMARY
    points_to: dict[object, PathSet] = field(default_factory=dict)
    node_reads: dict[Node, PathSet] = field(default_factory=dict)
    node_writes: dict[Node, PathSet] = field(default_factory=dict)
    stores: dict[Operation, PathSet] = field(default_factory=dict)
    written_through: dict[Node, set[LocalVariable]] = field(default_factory=dict)
    repointed: dict[Node, set[LocalVariable]] = field(default_factory=dict)
    calls: dict[Operation, CallInfo] = field(default_factory=dict)
    ssa_calls: dict[Operation, Operation] = field(default_factory=dict)
    by_variable: dict[object, PathSet] = field(default_factory=dict)
