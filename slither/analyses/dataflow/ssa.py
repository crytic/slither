"""
SSA-specific helpers, isolated so that clients do not depend on how merges are encoded.

Merges at control-flow joins are SSA block parameters: a node declares its parameters
(`Node.ssa_block_params`) and each predecessor passes one argument per parameter on
its edge (`Node.ssa_jump_args`). Analyses bind them while following an edge, with
`edge_bindings`, which keeps merges edge-sensitive (a value refined on one branch
reaches the join refined). The `BlockArgumentPhi` operations at the start of a node's
`irs_ssa` only restate the parameters: `is_block_parameter` tells analyses not to
recompute them in node transfers.

The remaining `Phi` operations are not control-flow joins: the entry merge of a
parameter (the arguments of every call site), the `PhiCallback` of a state variable
after a call, and the new version of a variable written through a reference.
"""

from slither.core.cfg.node import Node
from slither.core.declarations.function import Function
from slither.core.declarations.solidity_variables import SolidityVariableComposed
from slither.core.variables.variable import Variable
from slither.slithir.operations import BlockArgumentPhi, Phi, PhiCallback
from slither.slithir.operations.operation import Operation
from slither.slithir.variables import Constant, LocalIRVariable


def is_merge(ir: Operation) -> bool:
    return isinstance(ir, (Phi, PhiCallback))


def is_block_parameter(ir: Operation) -> bool:
    """True for the phi view of a block parameter (bound on the incoming edges)."""
    return isinstance(ir, BlockArgumentPhi)


def edge_bindings(source: Node, target: Node) -> list[tuple[Variable, Variable]]:
    """(parameter, argument) pairs passed to the block parameters of `target` from `source`."""
    args = source.ssa_jump_args(target)
    if args is None:
        return []
    return list(zip(target.ssa_block_params, args, strict=True))


def block_arguments(node: Node, parameter: Variable) -> list[Variable]:
    """Arguments the predecessors of `node` pass for one of its block parameters."""
    params = node.ssa_block_params
    position = next(i for i, param in enumerate(params) if param is parameter)
    result: list[Variable] = []
    for father in dict.fromkeys(node.fathers):
        args = father.ssa_jump_args(node)
        if args is not None:
            result.append(args[position])
    return result


def phi_incoming(ir: Phi | PhiCallback) -> list[Variable | SolidityVariableComposed]:
    """Operands of a merge: the arguments of a block parameter, or the rvalues of a phi."""
    if isinstance(ir, BlockArgumentPhi):
        arguments: list[Variable | SolidityVariableComposed] = []
        arguments += block_arguments(ir.block, ir.parameter)
        return arguments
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
