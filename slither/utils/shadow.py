"""Shadow assertions for moving consumers off the Expression tier (SLITHER_SHADOW=1).

Each migrated site computes the old, expression-derived answer next to the new one and raises
on a difference. This module is deleted once the stage is proven.
"""

import json
import os
from collections.abc import Iterable
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from slither.core.compilation_unit import SlitherCompilationUnit
    from slither.slithir.operations import Operation

ENABLED = os.environ.get("SLITHER_SHADOW") == "1"
# Where report() appends the differences of sites whose old answer has known quirks
LOG = os.environ.get("SLITHER_SHADOW_LOG")


class ShadowMismatch(AssertionError):
    pass


def check(site: str, new: Any, old: Any, context: object) -> None:
    """Raise if the new answer of site differs from the old one"""
    same = new is old if not isinstance(old, (str, int, bool)) else new == old
    if not same:
        raise ShadowMismatch(f"{site}: new {new!r} != old {old!r} ({context})")


def report(site: str, new: Any, old: Any, context: Any) -> None:
    """Record a difference (a JSON line in LOG; raise without LOG)"""
    if new == old:
        return
    source = getattr(context, "source_mapping", None)
    entry = {
        "site": site,
        "new": repr(new),
        "old": repr(old),
        "context": str(context),
        "source": "" if source is None else source.to_detailed_str(),
    }
    if LOG is None:
        raise ShadowMismatch(json.dumps(entry))
    with open(LOG, "a", encoding="utf8") as log:
        log.write(json.dumps(entry) + "\n")


def old_is_pop_lowering(ir: "Operation") -> bool:
    from slither.core.expressions.call_expression import CallExpression
    from slither.core.expressions.member_access import MemberAccess

    expression = ir.expression
    if not isinstance(expression, CallExpression):
        return False
    called = expression.called
    return isinstance(called, MemberAccess) and called.member_name == "pop"


def old_common_type(ir: "Operation") -> Any:
    from slither.core.expressions import BinaryOperation

    expression = ir.expression
    return expression.common_type if isinstance(expression, BinaryOperation) else None


def old_is_contract_code(ir: "Operation") -> bool:
    from slither.core.expressions import MemberAccess
    from slither.slithir.operations import Assignment

    return (
        isinstance(ir, Assignment)
        and isinstance(ir.expression, MemberAccess)
        and ir.expression.member_name in ("creationCode", "runtimeCode")
    )


def old_assignment_operator(ir: "Operation") -> str | None:
    from slither.core.expressions import AssignmentOperation, AssignmentOperationType

    expression = ir.expression
    if not isinstance(expression, AssignmentOperation):
        return None
    if expression.type is AssignmentOperationType.ASSIGN:
        return None
    return str(expression.type)


def check_operation(ir: "Operation") -> None:
    from slither.slithir.operations import Binary, Origin

    expression = ir.expression
    context = f"{ir} in {ir._node}"
    check("source", ir.source, None if expression is None else expression.source_mapping, context)
    check("source_text", ir.source_text, None if expression is None else str(expression), context)
    check("contract_code", ir.origin is Origin.CONTRACT_CODE, old_is_contract_code(ir), context)
    if isinstance(ir, Binary):
        check("common_type", ir.common_type, old_common_type(ir), context)
        check("pop", ir.origin is Origin.POP, old_is_pop_lowering(ir), context)
        check("assignment_operator", ir.assignment_operator, old_assignment_operator(ir), context)


def check_compilation_units(compilation_units: Iterable["SlitherCompilationUnit"]) -> None:
    """Check every operation built so far (the SSA only where it was built)"""
    for compilation_unit in compilation_units:
        for function in compilation_unit.functions_and_modifiers:
            for node in function.nodes:
                for ir in [*node.irs, *(node._irs_ssa or [])]:
                    check_operation(ir)


def old_deprecations(detector: Any, expression: Any) -> list[tuple[str, str, str]]:
    """deprecated-standards on an expression, through ExportValues"""
    from slither.core.declarations.solidity_variables import (
        SolidityFunction,
        SolidityVariableComposed,
    )
    from slither.visitors.expression.export_values import ExportValues

    if not expression:
        return []
    values = ExportValues(expression).result()
    results: list[tuple[str, str, str]] = []
    for dep_var in detector.DEPRECATED_SOLIDITY_VARIABLE:
        if SolidityVariableComposed(dep_var[0]) in values:
            results.append(dep_var)
    for dep_func in detector.DEPRECATED_SOLIDITY_FUNCTIONS:
        if SolidityFunction(dep_func[0]) in values:
            results.append(dep_func)
    return results


def old_constant_initial_expression(v: Any) -> bool:
    """unchanged-state's constant check on the initial expression, through ExportValues"""
    from slither.core.expressions import CallExpression, NewContract
    from slither.detectors.variables.unchanged_state_variables import (
        _is_constant_var,
        valid_solidity_function,
    )
    from slither.core.variables.variable import Variable
    from slither.visitors.expression.export_values import ExportValues

    if not v.expression:
        return True
    if isinstance(v.expression, CallExpression) and isinstance(v.expression.called, NewContract):
        return False
    values = ExportValues(v.expression).result()
    if not values:
        return True
    return all(
        val in valid_solidity_function or (isinstance(val, Variable) and _is_constant_var(val))
        for val in values
    )


def old_function_init(state_variable: Any) -> bool:
    """function-init-state on the initial expression, through ExportValues"""
    from slither.core.declarations.function import Function
    from slither.core.variables.state_variable import StateVariable
    from slither.visitors.expression.export_values import ExportValues

    if not state_variable.expression:
        return False
    for value in ExportValues(state_variable.expression).result():
        if (isinstance(value, StateVariable) and not value.is_constant) or (
            isinstance(value, Function) and not value.pure
        ):
            return True
    return False


def old_is_bang(expression: Any) -> bool:
    from slither.core.expressions import UnaryOperation, UnaryOperationType

    return isinstance(expression, UnaryOperation) and expression.type is UnaryOperationType.BANG


def old_is_unary(expression: Any) -> bool:
    from slither.core.expressions import UnaryOperation

    return isinstance(expression, UnaryOperation)


def old_deletes_array(op: Any, array: Any) -> bool:
    from slither.core.expressions import Identifier, UnaryOperation
    from slither.detectors.operations.cache_array_length import _may_refer_to

    return (
        isinstance(op.expression, UnaryOperation)
        and isinstance(op.expression.expression, Identifier)
        and _may_refer_to(op, op.expression.expression.value, array)
    )


def _old_length_array(exp: Any) -> Any:
    from slither.core.expressions import Identifier
    from slither.core.solidity_types import ArrayType
    from slither.core.variables import StateVariable

    if exp.member_name != "length":
        return None
    if not isinstance(exp.expression, Identifier):
        return None
    if not isinstance(exp.expression.value, StateVariable):
        return None
    if not isinstance(exp.expression.value.type, ArrayType):
        return None
    return exp.expression.value


def old_array_in_loop_condition(if_node: Any) -> Any:
    from slither.core.expressions import BinaryOperation, Identifier, MemberAccess

    exp = if_node.expression
    if not isinstance(exp, BinaryOperation):
        return None
    left, right = exp.expression_left, exp.expression_right
    if not (
        (isinstance(left, Identifier) and isinstance(right, MemberAccess))
        or (isinstance(left, MemberAccess) and isinstance(right, Identifier))
    ):
        return None
    if isinstance(right, MemberAccess):
        return _old_length_array(right)
    return _old_length_array(left)


def old_aor_binaries(node: Any, operators: Any) -> list[Any]:
    """The Binary operations AOR mutated, from the node's expression"""
    from slither.core.expressions import CallExpression, MemberAccess, UnaryOperation
    from slither.slithir.operations import Binary

    expression = node.expression
    called = expression.called if isinstance(expression, CallExpression) else None
    member = called.member_name if isinstance(called, MemberAccess) else None
    if member == "pop":
        return []
    irs = node.irs[:-6] if member == "push" else node.irs
    if isinstance(expression, UnaryOperation):
        return []
    return [ir for ir in irs if isinstance(ir, Binary) and ir.type in operators]


def old_asor_operators(node: Any) -> list[str]:
    """The compound assignment operators ASOR mutated, from the expressions of the IR"""
    from slither.core.expressions import AssignmentOperation, AssignmentOperationType

    operators = [
        str(ir.expression.type)
        for ir in node.irs
        if isinstance(ir.expression, AssignmentOperation)
        and ir.expression.type is not AssignmentOperationType.ASSIGN
    ]
    return list(dict.fromkeys(operators))


def old_uor(node: Any) -> tuple[str, bool] | None:
    """The unary statement UOR mutated, from the node's expression"""
    from slither.core.expressions import UnaryOperation, UnaryOperationType

    expression = node.expression
    mutated = (
        UnaryOperationType.PLUSPLUS_PRE,
        UnaryOperationType.MINUSMINUS_PRE,
        UnaryOperationType.PLUSPLUS_POST,
        UnaryOperationType.MINUSMINUS_POST,
        UnaryOperationType.MINUS_PRE,
    )
    if not isinstance(expression, UnaryOperation) or expression.type not in mutated:
        return None
    return str(expression.type), expression.is_prefix


def old_delegatecall_destination(expression: Any) -> tuple[bool, Any]:
    """find_delegate_in_fallback's reading of a delegatecall expression: (found, destination)"""
    from slither.core.expressions import AssignmentOperation, CallExpression, Identifier, Literal
    from slither.core.variables.variable import Variable

    if isinstance(expression, AssignmentOperation):
        expression = expression.expression_right
    if not (
        isinstance(expression, CallExpression)
        and "delegatecall" in str(expression.called)
        and len(expression.arguments) > 1
    ):
        return False, None
    dest = expression.arguments[1]
    if isinstance(dest, CallExpression) and "sload" in str(dest.called):
        dest = dest.arguments[0]
    if isinstance(dest, Identifier):
        return True, dest.value if isinstance(dest.value, Variable) else None
    if isinstance(dest, Literal) and isinstance(dest.value, str) and len(dest.value) == 66:
        return True, dest.value
    return False, None


def old_state_init(v: Any) -> Any:
    from slither.core.expressions import Identifier
    from slither.core.variables.state_variable import StateVariable

    e = v.expression
    if isinstance(e, Identifier) and isinstance(e.value, StateVariable):
        return e.value
    return None


_EAGER_USES: dict[int, Any] = {}


def _uses_now(node: Any) -> Any:
    """The *_as_expression(s) views of node's expression as analyze_node_expression made them"""
    from slither.visitors.expression.call_classification import classify_calls
    from slither.visitors.expression.find_calls import FindCalls
    from slither.visitors.expression.read_var import ReadVar
    from slither.visitors.expression.write_var import WriteVar

    expression = node.expression
    if expression is None:
        return ([], [], [], [], [])
    predicate = None
    if node.is_yul:
        from slither.solc_parsing.yul.parse_yul import _is_external_yul_identifier

        predicate = _is_external_yul_identifier
    calls = FindCalls(expression).result()
    internal, external = classify_calls(calls, predicate)
    lists = (ReadVar(expression).result(), WriteVar(expression).result(), calls, internal, external)
    return tuple([str(e) for e in values] for values in lists)


def record_expression_uses(node: Any) -> None:
    """Keep the views a node had when its expression was analyzed eagerly"""
    _EAGER_USES[id(node)] = (node, _uses_now(node))


def check_expression_uses(node: Any) -> None:
    """The lazily computed views of node must be the ones computed eagerly"""
    recorded = _EAGER_USES.get(id(node))
    if recorded is None or recorded[0] is not node:
        return
    lazy = tuple(
        [str(e) for e in values]
        for values in (
            node._expression_vars_read,
            node._expression_vars_written,
            node._expression_calls,
            node._internal_calls_as_expressions,
            node._external_calls_as_expressions,
        )
    )
    report("expression-uses", lazy, recorded[1], node)


_EAGER_FUNCTION_USES: dict[int, Any] = {}


def _function_uses_now(function: Any) -> Any:
    """The *_as_expression(s) views of function as _analyze_read_write/_analyze_calls made them"""
    from itertools import groupby

    uses = [node._expression_uses() for node in function.nodes]
    written = list({e for u in uses for e in u[1]})
    written = [next(o) for _, o in groupby(sorted(written, key=str), str)]
    read = [e for u in uses for e in u[0]]
    read = [next(o) for _, o in groupby(sorted(read, key=str), str)]
    calls = list({e for u in uses for e in u[2]})
    external = list({e for u in uses for e in u[4]})
    return (
        [str(e) for e in read],
        [str(e) for e in written],
        sorted(str(e) for e in calls),
        sorted(str(e) for e in external),
    )


def record_function_expression_uses(function: Any) -> None:
    _EAGER_FUNCTION_USES[id(function)] = (function, _function_uses_now(function))


def check_function_expression_uses(function: Any) -> None:
    recorded = _EAGER_FUNCTION_USES.get(id(function))
    if recorded is None or recorded[0] is not function:
        return
    lazy = (
        [str(e) for e in function._expression_vars_read],
        [str(e) for e in function._expression_vars_written],
        sorted(str(e) for e in function._expression_calls),
        sorted(str(e) for e in function._external_calls_as_expressions),
    )
    report("function-expression-uses", lazy, recorded[1], function)
