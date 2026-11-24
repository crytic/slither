"""
IR of the try/catch clause nodes.

The TRY node evaluates the external call. Its results are only defined on the success edge:
the CATCH_NORMAL node copies them into the returns(...) variables. A CATCH_ERROR node defines
its parameter with a Catch operation.
"""

from typing import TYPE_CHECKING

from slither.core.cfg.try_catch import TryCatchClause
from slither.core.solidity_types.type import Type
from slither.core.variables.local_variable import LocalVariable
from slither.core.variables.local_variable_init_from_tuple import LocalVariableInitFromTuple
from slither.core.variables.variable import Variable
from slither.slithir.exceptions import SlithIRError
from slither.slithir.operations import (
    Assignment,
    Catch,
    HighLevelCall,
    InternalDynamicCall,
    NewContract,
    Operation,
    OperationWithLValue,
    Unpack,
)
from slither.slithir.variables import TemporaryVariable, TupleVariable

if TYPE_CHECKING:
    from slither.core.cfg.node import Node

TryCall = HighLevelCall | NewContract | InternalDynamicCall


def try_call(try_node: "Node") -> TryCall:
    """Return the operation of a TRY node whose failure transfers control to the catch clauses"""
    for ir in reversed(try_node.irs):
        if isinstance(ir, (HighLevelCall, NewContract, InternalDynamicCall)):
            return ir
    raise SlithIRError(f"No external call found in try node {try_node} ({try_node.source_mapping})")


def _try_node_of(clause_node: "Node") -> "Node":
    fathers = clause_node.fathers
    if len(fathers) != 1 or fathers[0].son_try_success is not clause_node:
        raise SlithIRError(
            f"Try/catch clause {clause_node} ({clause_node.source_mapping}) "
            f"is not the son of a single TRY node"
        )
    return fathers[0]


def _success_irs(clause_node: "Node", clause: TryCatchClause) -> list[OperationWithLValue]:
    if all(parameter is None for parameter in clause.parameters):
        return []
    result = try_call(_try_node_of(clause_node)).lvalue
    if result is None:
        raise SlithIRError(f"The try call of {clause_node.source_mapping} returns no value")
    return [
        _define_result(parameter, result, index)
        for index, parameter in enumerate(clause.parameters)
        if parameter is not None
    ]


def _define_result(parameter: LocalVariable, result: Variable, index: int) -> OperationWithLValue:
    if isinstance(result, TupleVariable) and isinstance(parameter, LocalVariableInitFromTuple):
        return Unpack(parameter, result, index)
    variable_type = parameter.type
    if isinstance(result, TemporaryVariable) and isinstance(variable_type, Type):
        return Assignment(parameter, result, variable_type)
    raise SlithIRError(f"Cannot assign the try call result {result} to {parameter}")


def try_clause_irs(clause_node: "Node") -> list[Operation]:
    """Build the operations defining the variables of a CATCH_NORMAL or CATCH_ERROR node"""
    clause = clause_node.try_catch_clause
    if clause is None:
        raise SlithIRError(f"{clause_node} ({clause_node.source_mapping}) is not a try clause")

    irs: list[Operation]
    if clause.is_exceptional:
        parameter: LocalVariable | None = clause.parameters[0] if clause.parameters else None
        irs = [Catch(parameter, clause.kind)]
    else:
        irs = list(_success_irs(clause_node, clause))

    for ir in irs:
        ir.set_node(clause_node)
    return irs
