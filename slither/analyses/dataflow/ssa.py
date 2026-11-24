"""
SSA-specific helpers, isolated so that clients do not depend on how merges are encoded.

Slither's SSA encodes merges as `Phi` operations at the start of a node whose
operands are not tied to a predecessor. Parameters of internal functions are merged
the same way: their entry `Phi` lists the arguments of every call site. When merges
become block arguments, only this module needs to change: `phi_incoming` will
return the argument passed on the given edge.
"""

from slither.core.cfg.node import Node
from slither.core.declarations.function import Function
from slither.core.variables.variable import Variable
from slither.slithir.operations import Phi, PhiCallback
from slither.slithir.operations.operation import Operation
from slither.slithir.variables import Constant, LocalIRVariable


def is_merge(ir: Operation) -> bool:
    return isinstance(ir, (Phi, PhiCallback))


def phi_incoming(ir: Phi | PhiCallback) -> list[Variable]:
    """Operands of a merge (all incoming values, edge-insensitive in Slither's SSA)."""
    return [v for v in ir.rvalues if not isinstance(v, Constant)]


def entry_parameter_index(function: Function, node: Node, ir: Operation) -> int | None:
    """Index of the parameter defined by `ir` if it is the entry merge of call-site arguments."""
    if node is not function.entry_point or not isinstance(ir, Phi):
        return None
    lvalue = ir.lvalue
    if not isinstance(lvalue, LocalIRVariable):
        return None
    try:
        return function.parameters.index(lvalue.non_ssa_version)
    except ValueError:
        return None


def parameter_entry_versions(function: Function) -> list[Variable | None]:
    """The SSA variable holding each parameter's value at function entry."""
    result: list[Variable | None] = list(function.parameters_ssa)
    entry = function.entry_point
    if entry is None:
        return result
    for ir in entry.irs_ssa:
        index = entry_parameter_index(function, entry, ir)
        if index is not None and isinstance(ir, Phi):
            result[index] = ir.lvalue
    return result
