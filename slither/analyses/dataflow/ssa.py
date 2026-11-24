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
    """The SSA variable holding each parameter's value at function entry.

    It is the lvalue of the parameter's entry merge when there is one. Slither drops a
    merge whose operands are all constants, and the body then reads a version that no
    operation defines: that version is the entry value.
    """
    params = function.parameters
    result: list[Variable | None] = [None] * len(params)
    for version in function.parameters_ssa:
        if version.non_ssa_version in params:
            result[params.index(version.non_ssa_version)] = version
    entry = function.entry_point
    if entry is None:
        return result
    merged: set[int] = set()
    for ir in entry.irs_ssa:
        index = entry_parameter_index(function, entry, ir)
        if index is not None and isinstance(ir, Phi):
            result[index] = ir.lvalue
            merged.add(index)
    undefined = _undefined_parameter_versions(function)
    for index, param in enumerate(function.parameters):
        if index not in merged and param in undefined:
            result[index] = undefined[param]
    return result


def _undefined_parameter_versions(function: Function) -> dict[Variable, Variable]:
    """For each parameter, an SSA version that is read but never defined, if any."""
    defined: set[Variable] = set()
    read: dict[Variable, Variable] = {}
    for node in function.nodes:
        for ir in node.irs_ssa:
            lvalue = getattr(ir, "lvalue", None)
            if isinstance(lvalue, Variable):
                defined.add(lvalue)
            for var in ir.read:
                if isinstance(var, LocalIRVariable) and var.non_ssa_version in function.parameters:
                    read.setdefault(var.non_ssa_version, var)
    return {param: var for param, var in read.items() if var not in defined}
