"""Lower the control flow inside expressions into the CFG.

A conditional `c ? a : b` (Vyper: `a if c else b`) evaluates one of its branches, and `a && b`
or `a || b` (Vyper: `and`, `or`) evaluates `b` only when `a` does not decide the result. Before
SlithIR is generated, each function's nodes are rewritten so that these operators are branches
of the CFG, the way a compiler lowers them into basic blocks:

- in a condition (an IF or loop node), they become jumps to the node's successors:
  `if (a && f()) S` is `IF(a) -> IF(f()) -> S`;
- in any other statement, their value is computed into a variable by nodes before the
  statement: `x = a && f()` is `t = a; IF(t) -> t = f(); x = t`;
- the operands that solc evaluates before them (in the order of the unit's pipeline, see
  slither/visitors/slithir/evaluation_order.py) are computed first into variables, when the
  order matters.

`&&` and `||` stay operators when their right operand cannot have side effects nor revert
(see may_revert_or_have_effects); the lowering creates no Boolean literal. It runs once all the
declarations of the compilation unit are analyzed, right before SlithIR, so that what it reads
of other declarations (mutability, visibility, types) is known.
"""

import dataclasses
from collections.abc import Callable
from typing import assert_never

from slither.core.variables.data_location import DataLocation
from slither.core.cfg.node import ExpressionControlFlow, Node, NodeType, link_nodes
from slither.core.cfg.scope import Scope
from slither.core.declarations.function import Function
from slither.core.expressions.assignment_operation import (
    AssignmentOperation,
    AssignmentOperationType,
)
from slither.core.expressions.binary_operation import BinaryOperation, BinaryOperationType
from slither.core.expressions.call_expression import CallExpression
from slither.core.expressions.conditional_expression import ConditionalExpression
from slither.core.expressions.elementary_type_name_expression import ElementaryTypeNameExpression
from slither.core.expressions.expression import Expression
from slither.core.expressions.identifier import Identifier
from slither.core.expressions.index_access import IndexAccess
from slither.core.expressions.index_range_access import IndexRangeAccess
from slither.core.expressions.kinds import as_any_expression
from slither.core.expressions.literal import Literal
from slither.core.expressions.member_access import MemberAccess
from slither.core.expressions.new_array import NewArray
from slither.core.expressions.new_contract import NewContract
from slither.core.expressions.new_elementary_type import NewElementaryType
from slither.core.expressions.tuple_expression import TupleExpression
from slither.core.expressions.type_conversion import TypeConversion
from slither.core.expressions.unary_operation import UnaryOperation, UnaryOperationType
from slither.core.solidity_types.elementary_type import ElementaryType, ElementaryTypeName
from slither.core.variables.local_variable import LocalVariable
from slither.solc_parsing.ast.fields import tuple_type_components
from slither.utils.expression_effects import (
    is_constant,
    may_revert_or_have_effects,
    ordered_operands,
)
from slither.visitors.slithir.evaluation_order import assigns_variables, has_side_effects

_SHORT_CIRCUITS = (BinaryOperationType.ANDAND, BinaryOperationType.OROR)
_CONDITIONS = (NodeType.IF, NodeType.IFLOOP)


def lower_control_flow(function: Function) -> None:
    """Lower the conditionals and short-circuiting operators of `function` into its CFG, once
    (the parsers do it when every declaration is analyzed; SlithIR generation does it for the
    functions created later, such as the initializers of state variables)."""
    if function.control_flow_lowered:
        return
    function.control_flow_lowered = True
    _Lowering(function).run()


class _Cursor:
    """Where the next node goes: the nodes it follows. The first node may take the place of
    `replaced` among the sons of its predecessors."""

    def __init__(self, preds: list[Node], replaced: Node | None = None) -> None:
        self.preds = preds
        self.replaced = replaced
        self.first: Node | None = None

    def append(self, node: Node) -> None:
        self.link_to(node)
        self.preds = [node]
        if self.first is None:
            self.first = node

    def link_to(self, node: Node) -> None:
        for pred in self.preds:
            if self.replaced is not None:
                pred.replace_son(self.replaced, node)
                node.add_father(pred)
            else:
                link_nodes(pred, node)
        self.replaced = None
        self.preds = []


class _Target:
    """A successor of a lowered condition: an existing node, the code that `build` lowers on
    first use (a target can be reached from several conditions), or, with neither, a node known
    later (the lowered condition itself, for a loop whose body is empty)."""

    def __init__(
        self,
        node: Node | None = None,
        build: Callable[[_Cursor], None] | None = None,
        *,
        successor: bool = False,
    ) -> None:
        self.node = node
        self.build = build
        # A successor of the lowered statement (not code the lowering builds)
        self.successor = successor or node is not None
        # (predecessor, position among its sons) of the edges to a node known later
        self.pending: list[tuple[Node, int]] = []

    def attach(self, pred: Node) -> None:
        if self.node is not None:
            link_nodes(pred, self.node)
            return
        if self.build is None:
            self.pending.append((pred, len(pred.sons)))
            pred.add_son(pred)  # a placeholder keeping the order of the sons
            return
        cursor = _Cursor([pred])
        self.build(cursor)
        self.node = cursor.first

    def resolve(self, node: Node) -> None:
        self.node = node
        for pred, position in self.pending:
            sons = list(pred.sons)
            sons[position] = node
            pred.set_sons(sons)
            node.add_father(pred)
        self.pending = []


def _unwrap(expression: Expression) -> Expression:
    while isinstance(expression, TupleExpression) and len(expression.expressions) == 1:
        inner = expression.expressions[0]
        if inner is None:
            break
        expression = inner
    return expression


class _Lowering:
    def __init__(self, function: Function) -> None:
        self.function = function
        unit = function.compilation_unit
        self.legacy = unit.legacy_codegen
        self.vyper = unit.is_vyper
        self.checked_version = self.vyper or unit.solc_at_least(0, 8)
        self.effects: dict[int, bool] = {}
        self.statement: Node | None = None
        self.origin = ExpressionControlFlow()
        self.created: list[Node] = []

    def run(self) -> None:
        for node in list(self.function.nodes):
            expression = node.expression
            if node.is_yul or expression is None:
                continue
            self.statement = node
            if not self._contains_control(expression):
                continue
            self.origin, self.created = ExpressionControlFlow(), []
            self.origin.source_text = str(expression)
            sons = len(node.sons)
            if node.type in _CONDITIONS and len(node.sons) == 2:
                self._lower_condition(node, expression)
            else:
                self.origin.statement = node
                self._lower_statement(node, expression)
            self.origin.offset = sons - self.origin.exits(self.function.nodes)

    # Classification -----------------------------------------------------------------------

    def _checked(self) -> bool:
        assert self.statement is not None
        scope = self.statement.scope
        return self.checked_version and (not isinstance(scope, Scope) or scope.is_checked)

    def _is_control(self, expression: Expression) -> bool:
        expression = _unwrap(expression)
        if isinstance(expression, ConditionalExpression):
            return True
        if isinstance(expression, BinaryOperation) and expression.type in _SHORT_CIRCUITS:
            return may_revert_or_have_effects(expression.expression_right, self._checked())
        return False

    def _contains_control(self, expression: Expression) -> bool:
        pending = [expression]
        while pending:
            current = pending.pop()
            if self._is_control(current):
                return True
            pending += [child for child, _ in ordered_operands(current, self.legacy)]
        return False

    # Nodes and variables --------------------------------------------------------------------

    def _node(self, node_type: NodeType, expression: Expression | None) -> Node:
        statement = self.statement
        assert statement is not None and statement.source_mapping is not None
        node = self.function.new_node(node_type, statement.source_mapping, statement.scope)
        if expression is not None:
            node.add_expression(expression)
            node.track_expression_uses()
        node.set_is_reachable(statement.is_reachable)
        node.expression_control_flow = self.origin
        self.created.append(node)
        return node

    def _variable(
        self,
        prefix: str,
        model: Expression,
        var_type: ElementaryType | None,
        type_string: str | None = None,
    ) -> LocalVariable:
        """A variable of the function holding a value the lowering computes; without a type,
        SlithIR types it from its first assignment."""
        names = {v.name for v in self.function.variables}
        index = 0
        while f"{prefix}_{index}" in names:
            index += 1
        name = f"{prefix}_{index}"
        variable = LocalVariable()
        variable.name = name
        variable.set_function(self.function)
        # Vyper has no references: its values are copies
        location = "memory" if self.vyper else _location(type_string or model.type_string)
        variable.set_location(DataLocation(location))
        if var_type is not None:
            variable.type = var_type
        mapping = model.source_mapping or (
            self.statement.source_mapping if self.statement else None
        )
        if mapping is not None:
            variable.set_offset(mapping, self.function.compilation_unit)
        self.function.variables_as_dict[name] = variable
        self.origin.variables.add(variable)
        return variable

    def _reference(self, variable: LocalVariable, model: Expression) -> Identifier:
        identifier = Identifier(variable)
        identifier.type_string = model.type_string
        if model.source_mapping is not None:
            identifier.set_offset(model.source_mapping, self.function.compilation_unit)
        return identifier

    def _assign(
        self, cursor: _Cursor, target: LocalVariable, model: Expression, value: Expression
    ) -> None:
        self._store(cursor, self._reference(target, model), value)

    # Statements -----------------------------------------------------------------------------

    def _lower_statement(self, node: Node, expression: Expression) -> None:
        """Compute the control flow of the statement's expression in nodes before it."""
        cursor = _Cursor(list(node.fathers), replaced=node)
        for father in list(node.fathers):
            node.remove_father(father)
        lowered = self._value(expression, cursor)
        cursor.link_to(node)
        node.add_expression(lowered, bypass_verif_empty=True)
        node.track_expression_uses()
        node.expression_control_flow = self.origin
        self._move_entry(node)

    def _move_entry(self, node: Node) -> None:
        """The nodes computed before `node` start where it started."""
        first = self.created[0] if self.created else None
        if first is None:
            return
        if self.function.entry_point is node:
            self.function.entry_point = first
        statements = [
            *self.function.modifiers_statements,
            *self.function.explicit_base_constructor_calls_statements,
        ]
        for statement in statements:
            if statement.entry_point is node:
                statement.entry_point = first
            if node in statement.nodes:
                index = statement.nodes.index(node)
                statement.nodes = [
                    *statement.nodes[:index],
                    *self.created,
                    *statement.nodes[index:],
                ]

    def _lower_condition(self, node: Node, expression: Expression) -> None:
        """A branching node becomes jumps to its successors."""
        sons = list(node.sons)
        fathers = [father for father in node.fathers if father is not node]
        for son in sons:
            son.remove_father(node)
        # A successor that is the node itself (a loop with an empty body) is the lowered entry
        targets = [_Target(successor=True) if son is node else _Target(son) for son in sons]
        cursor = _Cursor(fathers, replaced=node)
        self._branch(expression, cursor, targets[0], targets[1])
        assert cursor.first is not None
        for target in targets:
            if target.node is None:
                target.resolve(cursor.first)
        self.function.nodes = [n for n in self.function.nodes if n is not node]

    def _branch(
        self, expression: Expression, cursor: _Cursor, true: _Target, false: _Target
    ) -> None:
        expression = _unwrap(expression)
        if isinstance(expression, BinaryOperation) and expression.type in _SHORT_CIRCUITS:
            if self._contains_control(expression):
                left, right = expression.expression_left, expression.expression_right
                rest = _Target(build=lambda c: self._branch(right, c, true, false))
                if expression.type is BinaryOperationType.ANDAND:
                    self._branch(left, cursor, rest, false)
                else:
                    self._branch(left, cursor, true, rest)
                return
        if isinstance(expression, ConditionalExpression):
            self.origin.decisions += _decisions(self.statement)
            then, otherwise = expression.then_expression, expression.else_expression
            on_then = _Target(build=lambda c: self._branch(then, c, true, false))
            on_else = _Target(build=lambda c: self._branch(otherwise, c, true, false))
            self._branch(expression.if_expression, cursor, on_then, on_else)
            return
        if self._is_negated_control(expression):
            assert isinstance(expression, UnaryOperation)
            self._branch(expression.expression, cursor, false, true)
            return
        self._leaf(expression, cursor, true, false)

    def _is_negated_control(self, expression: Expression) -> bool:
        return (
            isinstance(expression, UnaryOperation)
            and expression.type is UnaryOperationType.BANG
            and self._contains_control(expression.expression)
        )

    def _leaf(self, expression: Expression, cursor: _Cursor, true: _Target, false: _Target) -> None:
        assert self.statement is not None
        # A loop condition jumping out of the loop keeps the loop's node type
        jumps_out = true.successor or false.successor
        node_type = self.statement.type if jumps_out else NodeType.IF
        condition = self._node(node_type, self._value(expression, cursor))
        cursor.append(condition)
        true.attach(condition)
        false.attach(condition)

    # Values ---------------------------------------------------------------------------------

    def _value(self, expression: Expression, cursor: _Cursor) -> Expression:
        """The expression left once its control flow is computed by nodes at `cursor`."""
        while True:
            path = self._find_control(expression, False)
            if path is None:
                return expression
            control = path[-1][1] if path else expression
            self._compute_before(path, control, cursor)
            result = self._lower_control(_unwrap(control), cursor)
            if not path:
                return result
            _replace_operand(path[-1][0], control, result)

    def _find_control(
        self, expression: Expression, location: bool
    ) -> list[tuple[Expression, Expression, bool]] | None:
        """The steps (parent, operand, is a location) from `expression` to the first operator
        with control flow in evaluation order, [] if it is one, None without any."""
        if self._is_control(expression):
            return []
        for operand, operand_location in ordered_operands(expression, self.legacy, location):
            path = self._find_control(operand, operand_location)
            if path is not None:
                return [(expression, operand, operand_location), *path]
        return None

    def _compute_before(
        self, path: list[tuple[Expression, Expression, bool]], control: Expression, cursor: _Cursor
    ) -> None:
        """Compute into variables the operands evaluated before `control`, when it matters:
        it, or one of them, has side effects, or both it and one of them can revert (the first
        to revert gives the revert data)."""
        before: list[tuple[Expression, Expression]] = []
        for parent, child, location in path:
            for operand, operand_location in ordered_operands(parent, self.legacy, location):
                if operand is child:
                    break
                before += _values_in(parent, operand, operand_location)
        if not self._order_matters(control, [operand for _, operand in before]):
            return
        assignments = assigns_variables(control)
        for parent, operand in before:
            if _keeps_value(operand, assignments):
                continue
            variable = self._variable("operand", operand, None)
            self._assign(cursor, variable, operand, operand)
            _replace_operand(parent, operand, self._reference(variable, operand))

    def _order_matters(self, control: Expression, before: list[Expression]) -> bool:
        if has_side_effects(control, self.effects):
            return True
        if any(has_side_effects(operand, self.effects) for operand in before):
            return True
        checked = self._checked()
        return may_revert_or_have_effects(control, checked) and any(
            may_revert_or_have_effects(operand, checked) for operand in before
        )

    def _lower_control(self, control: Expression, cursor: _Cursor) -> Expression:
        if isinstance(control, ConditionalExpression):
            return self._conditional(control, cursor)
        assert isinstance(control, BinaryOperation)
        return self._short_circuit(control, cursor)

    def _conditional(self, conditional: ConditionalExpression, cursor: _Cursor) -> Expression:
        """t is computed by IF(c) -> t = a | t = b -> END_IF (a tuple: one variable each)"""
        self.origin.decisions += _decisions(self.statement)
        condition = self._value(conditional.if_expression, cursor)
        results = self._results(conditional)
        branch = self._node(NodeType.IF, condition)
        cursor.append(branch)
        merge = self._node(NodeType.ENDIF, None)
        for value in (conditional.then_expression, conditional.else_expression):
            arm = _Cursor([branch])
            lowered = self._value(value, arm)
            if results:
                self._store(arm, self._read(results, conditional), lowered)
            else:
                # A conditional of calls returning nothing is evaluated for its effects
                arm.append(self._node(NodeType.EXPRESSION, lowered))
            arm.link_to(merge)
        cursor.preds = [merge]
        return self._read(results, conditional)

    def _results(self, conditional: ConditionalExpression) -> list[LocalVariable]:
        type_string = conditional.type_string or ""
        if not type_string.startswith("tuple("):
            return [self._variable("ternary", conditional, _elementary(type_string))]
        return [
            self._variable("ternary", conditional, _elementary(component), component)
            for component in tuple_type_components(type_string)
        ]

    def _read(self, variables: list[LocalVariable], model: Expression) -> Expression:
        if len(variables) == 1 and not (model.type_string or "").startswith("tuple("):
            return self._reference(variables[0], model)
        references: list[Expression | None] = [self._reference(v, model) for v in variables]
        tuple_expression = TupleExpression(references)
        tuple_expression.type_string = model.type_string
        return tuple_expression

    def _store(self, cursor: _Cursor, target: Expression, value: Expression) -> None:
        # Typed like solc's assignments: by the type of the target
        assignment = AssignmentOperation(
            target, value, AssignmentOperationType.ASSIGN, target.type_string
        )
        if value.source_mapping is not None:
            assignment.set_offset(value.source_mapping, self.function.compilation_unit)
        cursor.append(self._node(NodeType.EXPRESSION, assignment))

    def _short_circuit(self, operation: BinaryOperation, cursor: _Cursor) -> Expression:
        """`a && b`: t = a; IF(t) -> t = b -> END_IF (for `a || b`, b when t is false)"""
        left, right = operation.expression_left, operation.expression_right
        result = self._variable("short_circuit", operation, ElementaryType("bool"))
        self._assign(cursor, result, operation, self._value(left, cursor))
        branch = self._node(NodeType.IF, self._reference(result, operation))
        cursor.append(branch)
        merge = self._node(NodeType.ENDIF, None)
        evaluates_right_when = operation.type is BinaryOperationType.ANDAND
        for taken in (True, False):
            arm = _Cursor([branch])
            if taken == evaluates_right_when:
                self._assign(arm, result, operation, self._value(right, arm))
            arm.link_to(merge)
        cursor.preds = [merge]
        return self._reference(result, operation)


def _decisions(statement: Node | None) -> int:
    """The decisions a conditional adds to its statement (see ExpressionControlFlow)."""
    if statement is None or statement.type is NodeType.RETURN:
        return 0
    return 2 if statement.type in _CONDITIONS else 1


def _values_in(
    parent: Expression, operand: Expression, location: bool
) -> list[tuple[Expression, Expression]]:
    """What to compute of an operand evaluated first: the operand, or for a location (a target,
    the base of an index access, a callee), the values in it."""
    if is_constant(operand) or (operand.type_string or "").startswith("tuple("):
        return []
    if not location:
        return [(parent, operand)]
    node = as_any_expression(operand)
    match node:
        case Identifier() | NewArray() | NewContract() | NewElementaryType():
            # A name, or the creation that a call makes
            return []
        case IndexAccess():
            base, index = node.expression_left, node.expression_right
            return _values_in(node, base, True) + _values_in(node, index, False)
        case MemberAccess():
            return _values_in(node, node.expression, True)
        case TupleExpression():
            return [
                pair
                for component in node.expressions
                if component is not None
                for pair in _values_in(node, component, True)
            ]
        case (
            AssignmentOperation()
            | BinaryOperation()
            | CallExpression()
            | ConditionalExpression()
            | ElementaryTypeNameExpression()
            | IndexRangeAccess()
            | Literal()
            | TypeConversion()
            | UnaryOperation()
        ):
            return [(parent, node)]
        case _:
            assert_never(node)


def _keeps_value(operand: Expression, assignments: bool) -> bool:
    """A local variable read keeps its value unless an assignment changes it: a call cannot."""
    return (
        isinstance(operand, Identifier)
        and isinstance(operand.value, LocalVariable)
        and not assignments
    )


def _replaced[E: Expression | None](
    items: list[E], operand: Expression, replacement: Expression
) -> list[E | Expression] | None:
    """`items` with `operand` (by identity) replaced, None when it is not among them."""
    if not any(item is operand for item in items):
        return None
    return [replacement if item is operand else item for item in items]


def _replace_in_call(call: CallExpression, operand: Expression, replacement: Expression) -> bool:
    arguments = _replaced(call.arguments, operand, replacement)
    if arguments is not None:
        call.arguments = arguments
        return True
    if call.called is operand:
        call.called = replacement
        return True
    options = call.options
    for name in ("value", "gas", "salt"):
        if getattr(options, name) is operand:
            call.options = dataclasses.replace(options, **{name: replacement})
            return True
    return False


def _replace_in_pair(
    pair: AssignmentOperation | BinaryOperation | IndexAccess,
    operand: Expression,
    replacement: Expression,
) -> bool:
    found = False
    if pair.expression_left is operand:
        pair.expression_left = replacement
        found = True
    if pair.expression_right is operand:
        pair.expression_right = replacement
        found = True
    return found


def _replace_operand(parent: Expression, operand: Expression, replacement: Expression) -> None:
    """Replace `operand` (by identity) among the operands of `parent`."""
    node = as_any_expression(parent)
    found = False
    match node:
        case AssignmentOperation() | BinaryOperation() | IndexAccess():
            found = _replace_in_pair(node, operand, replacement)
        case TupleExpression():
            expressions = _replaced(node.expressions, operand, replacement)
            if expressions is not None:
                node.expressions = expressions
                found = True
        case CallExpression():
            found = _replace_in_call(node, operand, replacement)
        case MemberAccess() | TypeConversion() | UnaryOperation():
            if node.expression is operand:
                node.expression = replacement
                found = True
        case ConditionalExpression():
            if node.if_expression is operand:
                node.if_expression = replacement
                found = True
        case (
            ElementaryTypeNameExpression()
            | Identifier()
            | IndexRangeAccess()
            | Literal()
            | NewArray()
            | NewContract()
            | NewElementaryType()
        ):
            pass
        case _:
            assert_never(node)
    if not found:
        raise ValueError(f"{operand} is not an operand of {parent}")


def _elementary(type_string: str | None) -> ElementaryType | None:
    """The elementary type solc gives a conditional, which can differ from both branches'
    (`c ? 1 : x8` is a uint8)."""
    if type_string is None:
        return None
    name = type_string.removesuffix(" memory").removesuffix(" payable")
    return ElementaryType(name) if name in ElementaryTypeName else None


def _location(type_string: str | None) -> str:
    if type_string is None or type_string.startswith("function"):
        return "default"
    if type_string.startswith("mapping"):
        return "storage"
    for location in ("storage", "memory", "calldata"):
        if f" {location}" in type_string:
            return location
    return "default"
