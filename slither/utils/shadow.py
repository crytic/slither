"""Shadow assertions for moving consumers off the Expression tier (SLITHER_SHADOW=1).

Each migrated site computes the old, expression-derived answer next to the new one and raises
on a difference. This module is deleted once the stage is proven.
"""

import os
from collections.abc import Iterable
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from slither.core.compilation_unit import SlitherCompilationUnit
    from slither.slithir.operations import Operation

ENABLED = os.environ.get("SLITHER_SHADOW") == "1"


class ShadowMismatch(AssertionError):
    pass


def check(site: str, new: Any, old: Any, context: object) -> None:
    """Raise if the new answer of site differs from the old one"""
    same = new is old if not isinstance(old, (str, int, bool)) else new == old
    if not same:
        raise ShadowMismatch(f"{site}: new {new!r} != old {old!r} ({context})")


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
