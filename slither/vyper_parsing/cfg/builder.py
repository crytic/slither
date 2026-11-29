"""
Construction of the control flow graph of a Vyper function.

Loops are lowered to explicit counters: ``for i: T in range(a, b)`` iterates ``i`` from ``a``
while ``i < b`` (with Vyper's run time bound checks when ``bound=`` is given), and
``for x: T in xs`` iterates an index over ``len(xs)``. ``return``, ``raise``, ``raw_revert``,
``selfdestruct``, ``break`` and ``continue`` end their block: they have no fall-through edge.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from slither.core.cfg.node import Node, NodeType, link_nodes
from slither.core.cfg.scope import Scope
from slither.core.declarations.function import Function
from slither.core.declarations.solidity_variables import SolidityFunction
from slither.core.expressions.assignment_operation import (
    AssignmentOperation,
    AssignmentOperationType,
)
from slither.core.expressions.binary_operation import BinaryOperation, BinaryOperationType
from slither.core.expressions.call_expression import CallExpression
from slither.core.expressions.conditional_expression import ConditionalExpression
from slither.core.expressions.expression import Expression
from slither.core.expressions.identifier import Identifier
from slither.core.expressions.index_access import IndexAccess
from slither.core.expressions.literal import Literal
from slither.core.expressions.member_access import MemberAccess
from slither.core.expressions.tuple_expression import TupleExpression
from slither.core.solidity_types.elementary_type import ElementaryType
from slither.core.solidity_types.type import Type
from slither.core.solidity_types.user_defined_type import UserDefinedType
from slither.core.source_mapping.source_mapping import Source
from slither.core.variables.local_variable import LocalVariable
from slither.core.variables.variable import Variable
from slither.solc_parsing.exceptions import ParsingError
from slither.utils.expression_manipulations import SplitTernaryExpression
from slither.visitors.expression.has_conditional import HasConditional
from slither.vyper_parsing.ast.types import (
    AnnAssign,
    Assert,
    Assign,
    ASTNode,
    Attribute,
    AugAssign,
    Break,
    Call,
    Continue,
    DeclRef,
    Expr,
    ExtCall,
    For,
    If,
    Int,
    Log,
    Name,
    Pass,
    Raise,
    Return,
    Subscript,
    Tuple,
)
from slither.vyper_parsing.cfg.node import finalize_node
from slither.vyper_parsing.expressions.calls import lower_raw_call, raw_call_reverts_on_failure
from slither.vyper_parsing.expressions.expression_parsing import (
    cannot_revert,
    parse_expression,
    uint_literal,
    value_type,
)
from slither.visitors.slithir.expression_to_slithir import may_change_state as _may_change_state
from slither.vyper_parsing.type_parsing import (
    is_tuple_structure,
    tuple_member_types,
    tuple_value_type,
)
from slither.vyper_parsing.variables.local_variable import new_local_variable

if TYPE_CHECKING:
    from slither.core.compilation_unit import SlitherCompilationUnit
    from slither.vyper_parsing.declarations.function import FunctionVyper

_TERMINATING_BUILTINS = ("raw_revert", "selfdestruct")
_UNREACHABLE = "UNREACHABLE"


@dataclass(frozen=True)
class _Loop:
    continue_to: Node
    break_to: Node


def _link(father: Node | None, son: Node) -> None:
    if father is not None:
        link_nodes(father, son)


def _is_custom_error(node: ASTNode | None) -> bool:
    """True for ``E(...)`` where E is a custom error (Vyper >= 0.5)."""
    if not isinstance(node, Call) or node.func.vy_type is None:
        return False
    return node.func.vy_type.typeclass == "error"


def _call_name(node: ASTNode) -> str | None:
    if isinstance(node, Call) and isinstance(node.func, Name):
        return node.func.id
    return None


def _is_unreachable(node: ASTNode | None) -> bool:
    return isinstance(node, Name) and node.id == _UNREACHABLE


class CFGBuilder:  # pylint: disable=too-many-public-methods
    def __init__(self, parser: FunctionVyper) -> None:
        self._parser = parser
        self._function = parser.underlying_function
        self._ctx = parser.context
        self._module = parser.module
        self._scope = Scope(True, False, self._function)

    @property
    def _compilation_unit(self) -> SlitherCompilationUnit:
        return self._function.compilation_unit

    def build(self, body: list[ASTNode]) -> None:
        entry = self._new_node(NodeType.ENTRYPOINT, "-1:-1:-1")
        self._function.entry_point = entry
        self._block(entry, body, None)
        self._rewrite_ternaries()
        _update_reachability(entry)

    # region Helpers

    def _new_node(
        self, node_type: NodeType, src: str, expression: Expression | None = None
    ) -> Node:
        node = self._function.new_node(node_type, src, self._scope)
        if expression is not None:
            node.add_expression(expression)
            finalize_node(node)
        return node

    def _parse(self, node: ASTNode) -> Expression:
        return parse_expression(node, self._ctx)

    def _declare(
        self, name: str, var_type: ASTNode | Type, src: str, decl: DeclRef | None = None
    ) -> LocalVariable:
        variable = new_local_variable(name, var_type, self._module, src)
        variable.set_function(self._function)
        unique = name
        counter = 0
        while unique in self._function.variables_as_dict:
            unique = f"{name}_scope_{counter}"
            counter += 1
        variable.name = unique
        self._function.variables_as_dict[unique] = variable
        if decl is not None:
            self._ctx.locals_by_decl[decl] = variable
        self._ctx.locals_by_name[name] = variable
        return variable

    def _decl_ref(self, node: ASTNode) -> DeclRef:
        return DeclRef(source_id=self._module.source_id, node_id=node.node_id)

    def _assignment(
        self, left: Expression, right: Expression, src: str, var_type: Type | None = None
    ) -> Expression:
        expression = AssignmentOperation(left, right, AssignmentOperationType.ASSIGN, var_type)
        expression.set_offset(src, self._compilation_unit)
        return expression

    def _variable_node(self, variable: LocalVariable, value: Expression | None, src: str) -> Node:
        node = self._function.new_node(NodeType.VARIABLE, src, self._scope)
        node.add_variable_declaration(variable)
        if value is not None:
            variable.expression = value
            variable.initialized = True
            assignment = self._assignment(Identifier(variable), value, src, _local_type(variable))
            node.add_expression(assignment)
            finalize_node(node)
        return node

    def _builtin_call(self, name: str, arguments: list[Expression], src: str) -> Expression:
        call = CallExpression(Identifier(SolidityFunction(name)), arguments, "tuple()")
        call.set_offset(src, self._compilation_unit)
        return call

    # endregion
    # region Statements

    def _block(self, current: Node | None, body: list[ASTNode], loop: _Loop | None) -> Node | None:
        for statement in body:
            current = self._statement(current, statement, loop)
        return current

    def _statement(  # pylint: disable=too-many-return-statements
        self, current: Node | None, statement: ASTNode, loop: _Loop | None
    ) -> Node | None:
        if isinstance(statement, AnnAssign):
            return self._ann_assign(current, statement)
        if isinstance(statement, (Assign, AugAssign)):
            return self._assign(current, statement)
        if isinstance(statement, (Expr, Log)):
            return self._expression_statement(current, statement)
        if isinstance(statement, If):
            return self._if(current, statement, loop)
        if isinstance(statement, For):
            return self._for(current, statement)
        return self._terminator(current, statement, loop)

    def _terminator(
        self, current: Node | None, statement: ASTNode, loop: _Loop | None
    ) -> Node | None:
        if isinstance(statement, Pass):
            return current
        if isinstance(statement, Return):
            value, current = self._value(current, statement.value)
            _link(current, self._new_node(NodeType.RETURN, statement.src, value))
            return None
        if isinstance(statement, Assert) and _is_custom_error(statement.msg):
            return self._assert_custom_error(current, statement)
        if isinstance(statement, Assert):
            node = self._new_node(NodeType.EXPRESSION, statement.src, self._assert(statement))
            _link(current, node)
            return node
        if isinstance(statement, Raise):
            _link(
                current, self._new_node(NodeType.EXPRESSION, statement.src, self._raise(statement))
            )
            return None
        if isinstance(statement, (Break, Continue)):
            self._loop_jump(current, statement, loop)
            return None
        raise ParsingError(f"Unsupported Vyper statement {type(statement).__name__}")

    def _loop_jump(
        self, current: Node | None, statement: Break | Continue, loop: _Loop | None
    ) -> None:
        if loop is None:
            raise ParsingError(f"{type(statement).__name__} outside of a loop at {statement.src}")
        is_break = isinstance(statement, Break)
        node = self._new_node(NodeType.BREAK if is_break else NodeType.CONTINUE, statement.src)
        _link(current, node)
        link_nodes(node, loop.break_to if is_break else loop.continue_to)

    def _ann_assign(self, current: Node | None, statement: AnnAssign) -> Node | None:
        value = statement.value
        if isinstance(value, Call) and self._is_reverting_raw_call(value):
            variable = self._declare(
                statement.target.id, statement.annotation, statement.src, self._decl_ref(statement)
            )
            node = self._variable_node(variable, None, statement.src)
            _link(current, node)
            return self._raw_call(node, value, Identifier(variable), statement.src)
        parsed = self._parse(value) if value is not None else None
        variable = self._declare(
            statement.target.id, statement.annotation, statement.src, self._decl_ref(statement)
        )
        if value is not None:
            parsed = self._tuple_literal(value, variable.type) or parsed
        node = self._variable_node(variable, parsed, statement.src)
        _link(current, node)
        return node

    def _tuple_literal(self, node: ASTNode, target: object) -> Expression | None:
        """
        A tuple literal assigned to a tuple variable (``x: (A, B) = (a, b)``) builds the
        structure that holds tuples (see type_parsing): ``FAKE_TUPLE(a, b)``.
        """
        if not isinstance(node, Tuple) or not isinstance(target, UserDefinedType):
            return None
        structure = target.type
        if not is_tuple_structure(structure):
            return None
        fields = structure.elems_ordered
        if len(fields) != len(node.elements):
            raise ParsingError(f"Tuple of {len(node.elements)} values assigned at {node.src}")
        values = [
            self._tuple_literal(element, field.type) or self._parse(element)
            for element, field in zip(node.elements, fields, strict=True)
        ]
        literal = CallExpression(Identifier(structure), values, str(target))
        literal.set_offset(node.src, self._compilation_unit)
        return literal

    def _assign(self, current: Node | None, statement: Assign | AugAssign) -> Node:
        if isinstance(statement, Assign):
            if isinstance(statement.value, Call) and self._is_reverting_raw_call(statement.value):
                target = self._parse(statement.target)
                return self._raw_call(current, statement.value, target, statement.src)
            value = statement.value if isinstance(statement.target, Tuple) else None
            parsed, current = self._value(current, value)
            target = self._parse(statement.target)
            if parsed is None and isinstance(target, Identifier):
                if isinstance(target.value, Variable):
                    parsed = self._tuple_literal(statement.value, target.value.type)
            expression = self._assignment(
                target, parsed or self._parse(statement.value), statement.src
            )
        else:
            target = statement.target
            # ``**=`` evaluates its target twice
            if statement.op == "**" or not cannot_revert(statement.value):
                target, current = self._hoist_indices(current, target)
            expression, current = self._aug_assignment_read_first(current, statement, target)
        node = self._new_node(NodeType.EXPRESSION, statement.src, expression)
        _link(current, node)
        return node

    def _value(
        self, current: Node | None, node: ASTNode | None
    ) -> tuple[Expression | None, Node | None]:
        """
        A returned or unpacked value. A tuple held by a variable (``x: (A, B)``, a structure
        in Slither) is unpacked into its components, ``(x._0, x._1)``, evaluated once.
        """
        if node is None:
            return None, current
        member_types = self._tuple_components(node)
        if member_types is None:
            return self._parse(node), current
        if isinstance(node, (Name, Attribute)):
            bases = [self._parse(node) for _ in member_types]
        else:
            held_type = tuple_value_type(member_types, self._module)
            variable = self._declare(f"tuple_{node.node_id}", held_type, node.src)
            held = self._variable_node(variable, self._parse(node), node.src)
            _link(current, held)
            current = held
            bases = [Identifier(variable) for _ in member_types]
        components: list[Expression | None] = [
            MemberAccess(f"_{index}", str(t), base)
            for index, (t, base) in enumerate(zip(member_types, bases, strict=True))
        ]
        value = TupleExpression(components)
        value.set_offset(node.src, self._compilation_unit)
        return value, current

    def _tuple_components(self, node: ASTNode) -> list[Type] | None:
        """The component types of a tuple value that is not a tuple literal or a call."""
        if isinstance(node, (Tuple, Call, ExtCall)) or node.vy_type is None:
            return None
        return tuple_member_types(node.vy_type, self._module)

    def _hoist_indices(self, current: Node | None, target: ASTNode) -> tuple[ASTNode, Node | None]:
        """
        Vyper evaluates the target of ``t[i()] += v()`` before the value, SlithIR evaluates
        the value of an assignment first: the indices of the target that have side effects are
        evaluated first, into variables.
        """
        if isinstance(target, Attribute):
            value, current = self._hoist_indices(current, target.value)
            return replace(target, value=value), current
        if not isinstance(target, Subscript):
            return target, current
        value, current = self._hoist_indices(current, target.value)
        index = target.slice
        if cannot_revert(index):
            return replace(target, value=value), current
        index_type = value_type(index, self._ctx)
        if index_type is None:
            raise ParsingError(f"Unknown type of the index at {index.src}")
        name = f"index_{index.node_id}"
        variable = self._declare(name, index_type, index.src)
        node = self._variable_node(variable, self._parse(index), index.src)
        _link(current, node)
        hoisted = Name(id=name, src=index.src, node_id=index.node_id, vy_type=index.vy_type)
        return replace(target, value=value, slice=hoisted), node

    def _aug_assignment_read_first(
        self, current: Node | None, statement: AugAssign, target: ASTNode
    ) -> tuple[Expression, Node | None]:
        """
        Vyper reads the target of ``x += f()`` before it evaluates the value: when the value
        makes a call (which may write x), the target is first read into a variable,
        ``x_old = x; x = x_old + f()``.
        """
        value = self._parse(statement.value)
        if statement.op == "**" or not _may_change_state(value):
            return self._aug_assignment(statement, target), current
        target_type = value_type(target, self._ctx)
        if target_type is None:
            raise ParsingError(f"Unknown type of the target at {target.src}")
        old = self._declare(f"aug_target_{statement.node_id}", target_type, target.src)
        node = self._variable_node(old, self._parse(target), target.src)
        _link(current, node)
        operation = BinaryOperation(
            Identifier(old), value, BinaryOperationType.get_type(statement.op)
        )
        operation.set_offset(statement.src, self._compilation_unit)
        return self._assignment(self._parse(target), operation, statement.src), node

    def _aug_assignment(self, statement: AugAssign, target: ASTNode) -> Expression:
        operator = f"{statement.op}="
        left = self._parse(target)
        right = self._parse(statement.value)
        if operator == "**=":
            power = BinaryOperation(self._parse(target), right, BinaryOperationType.POWER)
            power.set_offset(statement.src, self._compilation_unit)
            return self._assignment(left, power, statement.src)
        expression = AssignmentOperation(
            left, right, AssignmentOperationType.get_type(operator), None
        )
        expression.set_offset(statement.src, self._compilation_unit)
        return expression

    def _expression_statement(self, current: Node | None, statement: Expr | Log) -> Node | None:
        value = statement.value
        if isinstance(statement, Expr) and not isinstance(value, (Call, ExtCall)):
            # Interface bodies and docstrings
            return current
        if isinstance(value, Call) and self._is_reverting_raw_call(value):
            return self._raw_call(current, value, None, statement.src)
        node = self._new_node(NodeType.EXPRESSION, statement.src, self._parse(value))
        _link(current, node)
        return None if _call_name(value) in _TERMINATING_BUILTINS else node

    def _condition(self, current: Node | None, test: ASTNode) -> tuple[Expression, Node | None]:
        """
        A condition that evaluates branches (a short-circuiting ``and``/``or``, ``x if c else y``)
        is first evaluated into a variable, whose node is split into the branches.
        """
        expression = self._parse(test)
        if not HasConditional(expression).result():
            return expression, current
        variable = self._declare(f"condition_{test.node_id}", ElementaryType("bool"), test.src)
        node = self._variable_node(variable, expression, test.src)
        _link(current, node)
        return Identifier(variable), node

    def _if(self, current: Node | None, statement: If, loop: _Loop | None) -> Node | None:
        test, current = self._condition(current, statement.test)
        condition = self._new_node(NodeType.IF, statement.test.src, test)
        _link(current, condition)
        end_if = self._new_node(NodeType.ENDIF, statement.src)
        true_end = self._block(condition, statement.body, loop)
        _link(true_end, end_if)
        false_end = (
            self._block(condition, statement.orelse, loop) if statement.orelse else condition
        )
        _link(false_end, end_if)
        return end_if if end_if.fathers else None

    # endregion
    # region Assert and raise

    def _assert(self, statement: Assert) -> Expression:
        test = self._parse(statement.test)
        if _is_unreachable(statement.msg):
            return self._builtin_call("assert(bool)", [test], statement.src)
        if statement.msg is None:
            return self._builtin_call("require(bool)", [test], statement.src)
        message = self._parse(statement.msg)
        return self._builtin_call("require(bool,string)", [test, message], statement.src)

    def _assert_custom_error(self, current: Node | None, statement: Assert) -> Node:
        """
        ``assert test, E(...)`` builds the error only when the test fails:
        ``if test: pass else: raise E(...)``.
        """
        assert statement.msg is not None
        test, current = self._condition(current, statement.test)
        condition = self._new_node(NodeType.IF, statement.test.src, test)
        _link(current, condition)
        end_if = self._new_node(NodeType.ENDIF, statement.src)
        # The first son of IF is its true branch
        link_nodes(condition, end_if)
        error = self._new_node(NodeType.EXPRESSION, statement.msg.src, self._parse(statement.msg))
        link_nodes(condition, error)
        return end_if

    def _raise(self, statement: Raise) -> Expression:
        if _is_unreachable(statement.exc):
            false = Literal("false", ElementaryType("bool"))
            return self._builtin_call("assert(bool)", [false], statement.src)
        if statement.exc is None:
            return self._builtin_call("revert()", [], statement.src)
        if isinstance(statement.exc, Call):
            # A custom error (Vyper >= 0.5)
            return self._parse(statement.exc)
        message = self._parse(statement.exc)
        return self._builtin_call("revert(string)", [message], statement.src)

    # endregion
    # region raw_call

    def _is_reverting_raw_call(self, call: Call) -> bool:
        return _call_name(call) == "raw_call" and raw_call_reverts_on_failure(call)

    def _raw_call(
        self, current: Node | None, call: Call, target: Expression | None, src: str
    ) -> Node:
        """
        A raw_call that reverts on failure is lowered as a low level call followed by a
        check of its success: ``(success, data) = raw_call(...); require(success)``.
        """
        success = self._declare(f"raw_call_success_{call.node_id}", ElementaryType("bool"), src)
        data: Expression = (
            target
            if target is not None
            else Identifier(
                self._declare(f"raw_call_data_{call.node_id}", ElementaryType("bytes"), src)
            )
        )
        lowered = lower_raw_call(call, self._ctx, "tuple(bool,bytes)")
        tuple_target = TupleExpression([Identifier(success), data])
        tuple_target.set_offset(src, self._compilation_unit)
        call_node = self._new_node(
            NodeType.EXPRESSION, src, self._assignment(tuple_target, lowered, src)
        )
        _link(current, call_node)
        check = self._builtin_call("require(bool)", [Identifier(success)], src)
        check_node = self._new_node(NodeType.EXPRESSION, src, check)
        link_nodes(call_node, check_node)
        return check_node

    # endregion
    # region Loops

    def _for(self, current: Node | None, statement: For) -> Node:
        iterator = statement.iter
        if _call_name(iterator) == "range" and isinstance(iterator, Call):
            return self._range_loop(current, statement, iterator)
        return self._iteration_loop(current, statement)

    def _loop(
        self,
        current: Node | None,
        statement: For,
        condition: Expression,
        increment: Expression,
        first: list[Node],
    ) -> Node:
        """STARTLOOP -> IFLOOP(condition) -> [first..., body] -> increment -> IFLOOP; ENDLOOP."""
        start = self._new_node(NodeType.STARTLOOP, statement.src)
        _link(current, start)
        if_loop = self._new_node(NodeType.IFLOOP, statement.iter.src, condition)
        link_nodes(start, if_loop)
        end = self._new_node(NodeType.ENDLOOP, statement.src)
        increment_node = self._new_node(NodeType.EXPRESSION, statement.src, increment)

        # The first son of IFLOOP is its true branch: the body must be linked first
        body_start: Node = if_loop
        for node in first:
            link_nodes(body_start, node)
            body_start = node
        body_end = self._block(body_start, statement.body, _Loop(increment_node, end))
        _link(body_end, increment_node)
        link_nodes(increment_node, if_loop)
        link_nodes(if_loop, end)
        return end

    def _increment(self, variable: LocalVariable, src: str) -> Expression:
        increment = AssignmentOperation(
            Identifier(variable), uint_literal(1), AssignmentOperationType.ASSIGN_ADDITION, None
        )
        increment.set_offset(src, self._compilation_unit)
        return increment

    def _less_than(self, left: Expression, right: Expression, src: str) -> Expression:
        comparison = BinaryOperation(left, right, BinaryOperationType.LESS)
        comparison.set_offset(src, self._compilation_unit)
        return comparison

    def _range_loop(self, current: Node | None, statement: For, iterator: Call) -> Node:
        target = statement.target
        loop_variable = self._declare(
            target.target.id, target.annotation, target.src, self._decl_ref(target)
        )
        loop_type = _local_type(loop_variable)
        arguments = [self._parse(a) for a in iterator.args]
        start = arguments[0] if len(arguments) == 2 else Literal("0", loop_type)
        end = arguments[-1]
        init = self._variable_node(loop_variable, start, iterator.src)
        _link(current, init)
        current_node: Node = init
        if not isinstance(iterator.args[-1], Int):
            # The end of the range is evaluated once, before the first iteration
            end_variable = self._declare(f"{target.target.id}_range_end", loop_type, iterator.src)
            end_node = self._variable_node(end_variable, end, iterator.src)
            link_nodes(current_node, end_node)
            current_node = end_node
            end = Identifier(end_variable)
        bound = iterator.keyword("bound")
        if bound is not None:
            # The start is evaluated once, before the end: the checks read the loop variable
            # unless the start is a literal or a variable
            implicit_start = len(arguments) == 1
            start_value: Expression | None = start
            if implicit_start:
                start_value = None
            elif not isinstance(start, Literal | Identifier):
                start_value = Identifier(loop_variable)
            current_node = self._range_bound_checks(
                current_node, start_value, end, bound, iterator.src
            )
        condition = self._less_than(Identifier(loop_variable), end, iterator.src)
        return self._loop(
            current_node, statement, condition, self._increment(loop_variable, statement.src), []
        )

    def _range_bound_checks(
        self, current: Node, start: Expression | None, end: Expression, bound: ASTNode, src: str
    ) -> Node:
        """
        ``range(start, end, bound=N)`` reverts unless start <= end and end - start <= N;
        ``range(end, bound=N)`` reverts unless end <= N.
        """
        bound_value = self._parse(bound)
        checks: list[Expression] = []
        if start is None:
            checks.append(BinaryOperation(end, bound_value, BinaryOperationType.LESS_EQUAL))
        else:
            rounds = BinaryOperation(end, start, BinaryOperationType.SUBTRACTION)
            checks.append(BinaryOperation(start, end, BinaryOperationType.LESS_EQUAL))
            checks.append(BinaryOperation(rounds, bound_value, BinaryOperationType.LESS_EQUAL))
        for check in checks:
            check.set_offset(src, self._compilation_unit)
            node = self._new_node(
                NodeType.EXPRESSION, src, self._builtin_call("require(bool)", [check], src)
            )
            link_nodes(current, node)
            current = node
        return current

    def _iterable(self, current: Node | None, statement: For) -> tuple[Expression, Node | None]:
        """The iterated array: the variable itself, or a copy of a computed list."""
        iterator = statement.iter
        if isinstance(iterator, (Name, Attribute)):
            return self._parse(iterator), current
        iterable_type = value_type(iterator, self._ctx)
        if iterable_type is None:
            raise ParsingError(f"Unknown type of the iterated value at {iterator.src}")
        name = f"{statement.target.target.id}_iterable"
        variable = self._declare(name, iterable_type, iterator.src)
        node = self._variable_node(variable, self._parse(iterator), iterator.src)
        _link(current, node)
        return Identifier(variable), node

    def _iteration_loop(self, current: Node | None, statement: For) -> Node:
        target = statement.target
        iterable, current = self._iterable(current, statement)
        index = self._declare(
            f"{target.target.id}_index", ElementaryType("uint256"), statement.iter.src
        )
        init = self._variable_node(index, uint_literal(0), statement.iter.src)
        _link(current, init)
        length = MemberAccess("length", "uint256", iterable)
        length.set_offset(statement.iter.src, self._compilation_unit)
        condition = self._less_than(Identifier(index), length, statement.iter.src)

        element = IndexAccess(iterable, Identifier(index))
        element.set_offset(statement.iter.src, self._compilation_unit)
        loop_variable = self._declare(
            target.target.id, target.annotation, target.src, self._decl_ref(target)
        )
        element_node = self._variable_node(loop_variable, element, target.src)
        return self._loop(
            init, statement, condition, self._increment(index, statement.src), [element_node]
        )

    # endregion
    # region Ternary

    def _rewrite_ternaries(self) -> None:
        found = True
        while found:
            found = False
            for node in list(self._function.nodes):
                if node.expression is not None and HasConditional(node.expression).result():
                    self._split_ternary(node)
                    found = True
                    break

    def _split_ternary(self, node: Node) -> None:
        """Replace a node evaluating ``c ? a : b`` by IF(c) -> {a, b} -> END_IF."""
        expression = node.expression
        if expression is None:
            raise ParsingError(f"No expression to split at {node.source_mapping}")
        split = SplitTernaryExpression(expression)
        src = node.source_mapping
        if split.condition is None or src is None:
            raise ParsingError(f"Incorrect ternary conversion {expression} {src}")
        condition = self._function.new_node(NodeType.IF, src, node.scope)
        condition.add_expression(split.condition)
        finalize_node(condition)
        if node.type in (NodeType.IF, NodeType.IFLOOP):
            self._split_branching_node(node, condition, split, src)
        else:
            self._split_statement(node, condition, split, src)

    def _split_statement(
        self, node: Node, condition: Node, split: SplitTernaryExpression, src: Source
    ) -> None:
        """``x = c ? a : b`` becomes IF(c) -> {x = a, x = b} -> END_IF."""
        declaration = node.variable_declaration
        if node.type is NodeType.VARIABLE and declaration is not None:
            condition.add_variable_declaration(declaration)
        branch_type = NodeType.RETURN if node.type is NodeType.RETURN else NodeType.EXPRESSION
        branches = [
            self._ternary_branch(branch_type, src, node.scope, e)
            for e in (split.true_expression, split.false_expression)
        ]
        self._replace_node(node, condition, branches, src)

    def _split_branching_node(
        self, node: Node, condition: Node, split: SplitTernaryExpression, src: Source
    ) -> None:
        """``if (c ? a : b)`` becomes ``if c: (if a) else: (if b)``.

        Both inner branching nodes keep the successors of the original node, so the branch taken
        still depends on the value of the whole condition.
        """
        branches = [
            self._ternary_branch(node.type, src, node.scope, e)
            for e in (split.true_expression, split.false_expression)
        ]
        for branch in branches:
            link_nodes(condition, branch)
        for father in node.fathers:
            father.replace_son(node, condition)
            condition.add_father(father)
        for son in node.sons:
            son.remove_father(node)
            for branch in branches:
                son.add_father(branch)
                branch.add_son(son)
        self._function.nodes = [n for n in self._function.nodes if n.node_id != node.node_id]

    def _ternary_branch(
        self, node_type: NodeType, src: Source, scope: Scope | Function, expression: Expression
    ) -> Node:
        branch = self._function.new_node(node_type, src, scope)
        branch.add_expression(expression)
        finalize_node(branch)
        return branch

    def _replace_node(self, node: Node, condition: Node, branches: list[Node], src: Source) -> None:
        end_if = self._function.new_node(NodeType.ENDIF, src, node.scope)
        for father in node.fathers:
            father.replace_son(node, condition)
            condition.add_father(father)
        for son in node.sons:
            son.remove_father(node)
            son.add_father(end_if)
            end_if.add_son(son)
        for branch in branches:
            link_nodes(condition, branch)
            if branch.type is not NodeType.RETURN:
                link_nodes(branch, end_if)
        self._function.nodes = [n for n in self._function.nodes if n.node_id != node.node_id]

    # endregion


def _local_type(variable: LocalVariable) -> Type:
    var_type = variable.type
    if not isinstance(var_type, Type):
        raise ParsingError(f"Untyped local variable {variable.name}")
    return var_type


def _update_reachability(node: Node) -> None:
    worklist = [node]
    while worklist:
        current = worklist.pop()
        if current.is_reachable:
            continue
        current.set_is_reachable(True)
        worklist.extend(current.sons)
