"""
SSA-specific helpers, isolated so that clients do not depend on how merges are encoded.

Merges at control-flow joins are SSA block parameters: a node declares its parameters
(`Node.ssa_block_params`) and each predecessor passes one argument per parameter on
its edge (`Node.ssa_jump_args`). Analyses bind them while following an edge, with
`edge_bindings`, which keeps merges edge-sensitive (a value refined on one branch
reaches the join refined).

The parameters of the entry node are the function's parameters and the state variables
it reads; what the callers bind to them is in the binding's links (`SSALinks`). An operation defines
versions besides its lvalue as `SSAResult`s (`Operation.ssa_results`): the variable written
through a reference, what a storage pointer written through may alias, and the state
variables a call may change. `slither.slithir.utils.ssa_form.ssa_sequence` lists them
in execution order with the operations.
"""

from slither.core.cfg.node import Node
from slither.core.declarations.function import Function
from slither.core.declarations.solidity_variables import SolidityVariableComposed
from slither.core.variables.variable import Variable
from slither.slithir.operations import SSAResult
from slither.slithir.utils.ssa_form import SSALinks
from slither.slithir.variables import Constant


def edge_bindings(source: Node, target: Node) -> list[tuple[Variable, Variable]]:
    """(parameter, argument) pairs passed to the block parameters of `target` from `source`."""
    args = source.ssa_jump_args(target)
    if args is None:
        return []
    return list(zip(target.ssa_block_params, args, strict=True))


def result_incoming(
    result: SSAResult, links: SSALinks
) -> list[Variable | SolidityVariableComposed]:
    """The variables a result may take its value from: the previous version and the sources."""
    return [
        v
        for v in links.read(result)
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
