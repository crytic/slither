"""
SSA-specific helpers, isolated so that clients do not depend on how merges are encoded.

Merges at control-flow joins are SSA block parameters: a node declares its parameters
(`Node.ssa_block_params`) and each predecessor passes one argument per parameter on
its edge (`Node.ssa_jump_args`). Analyses bind them while following an edge, with
`edge_bindings`, which keeps merges edge-sensitive (a value refined on one branch
reaches the join refined).

The parameters of the entry node are the function's parameters and the state variables
it reads; what the callers bind to them is `Node.ssa_entry_args`. The remaining `Phi`
operations are not control-flow joins: the `PhiCallback` of a state variable after a call,
and the new version of a variable written through a reference.
"""

from slither.core.cfg.node import Node
from slither.core.declarations.function import Function
from slither.core.declarations.solidity_variables import SolidityVariableComposed
from slither.core.variables.variable import Variable
from slither.slithir.operations import Phi, PhiCallback
from slither.slithir.operations.operation import Operation
from slither.slithir.variables import Constant


def is_merge(ir: Operation) -> bool:
    return isinstance(ir, (Phi, PhiCallback))


def edge_bindings(source: Node, target: Node) -> list[tuple[Variable, Variable]]:
    """(parameter, argument) pairs passed to the block parameters of `target` from `source`."""
    args = source.ssa_jump_args(target)
    if args is None:
        return []
    return list(zip(target.ssa_block_params, args, strict=True))


def phi_incoming(ir: Phi | PhiCallback) -> list[Variable | SolidityVariableComposed]:
    """Operands of a phi. The internal functions a parameter receives are values, not
    variables."""
    return [
        v
        for v in ir.rvalues
        if isinstance(v, (Variable, SolidityVariableComposed)) and not isinstance(v, Constant)
    ]


def parameter_versions(function: Function) -> list[Variable | None]:
    """The SSA version of each parameter at function entry (an entry block parameter), None
    for an unnamed parameter."""
    params = function.parameters
    result: list[Variable | None] = [None] * len(params)
    for version in function.parameters_ssa:
        if version.non_ssa_version in params:
            result[params.index(version.non_ssa_version)] = version
    return result
