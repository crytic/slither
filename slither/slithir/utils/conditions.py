"""Facts about the condition of an IF or IFLOOP node, read from its IR"""

from typing import TYPE_CHECKING

from slither.slithir.operations import Condition, Unary, UnaryType

if TYPE_CHECKING:
    from slither.core.cfg.node import Node
    from slither.core.source_mapping.source_mapping import Source


def is_negated_condition(node: "Node") -> bool:
    """Whether the condition of node is a negation (`if (!x)`): the value it tests is the
    result of a `!` computed in the node"""
    conditions = node.irs_of(Condition)
    if len(conditions) != 1:
        return False
    value = conditions[0].value
    return any(
        isinstance(ir, Unary) and ir.type is UnaryType.BANG and ir.lvalue is value
        for ir in node.irs
    )


def condition_source(node: "Node") -> "Source | None":
    """The source span of the condition node tests"""
    conditions = node.irs_of(Condition)
    return conditions[0].source if len(conditions) == 1 else None
