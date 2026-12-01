import abc
import json
from collections.abc import Sequence
from collections.abc import Callable
from typing import Any, Optional, Protocol

from slither.core.declarations.visibility import Visibility
from slither.core.variables.data_location import DataLocation
from slither.core.cfg.node import NodeType, Node, link_nodes
from slither.core.cfg.scope import Scope
from slither.core.compilation_unit import SlitherCompilationUnit
from slither.core.declarations import (
    Function,
    SolidityFunction,
    Contract,
)
from slither.core.declarations.function import FunctionLanguage
from slither.core.declarations.function_contract import FunctionContract
from slither.core.declarations.function_top_level import FunctionTopLevel
from slither.core.expressions import (
    Literal,
    AssignmentOperation,
    AssignmentOperationType,
    Identifier,
    CallExpression,
    TupleExpression,
    BinaryOperation,
    MemberAccess,
    UnaryOperation,
    TypeConversion,
)
from slither.core.expressions.expression import Expression
from slither.core.scope.scope import FileScope
from slither.core.solidity_types import ElementaryType
from slither.core.solidity_types.type import Type
from slither.core.variables.local_variable import LocalVariable
from slither.core.variables.state_variable import StateVariable
from slither.exceptions import SlitherException
from slither.solc_parsing.ast.nodes import ExternalReference
from slither.solc_parsing.cfg.node import assignment_to_variable
from slither.solc_parsing.yul.evm_functions import (
    yul_builtin,
    builtins,
    YulBuiltin,
    unary_ops,
    binary_ops,
)


EXTERNAL_YUL_FUNCTIONS = {"call", "callcode", "delegatecall", "staticcall"}


def _is_external_yul_identifier(identifier: Identifier) -> bool:
    value = identifier.value
    if isinstance(value, SolidityFunction):
        name = value.name.split("(")[0]
        return name in EXTERNAL_YUL_FUNCTIONS
    return False


class YulNode:
    def __init__(self, node: Node, scope: "YulScope") -> None:
        self._node = node
        node.is_yul = True
        self._scope = scope
        # The Yul blocks the node is in, outermost first (see YulScope.block_path)
        self.block_path = scope.block_path
        self._unparsed_expression: dict[str, Any] | None = None

    @property
    def underlying_node(self) -> Node:
        return self._node

    def add_unparsed_expression(self, expression: dict[str, Any]) -> None:
        assert self._unparsed_expression is None
        self._unparsed_expression = expression

    def analyze_expressions(self) -> None:
        self._add_expression()
        expression = self._node.expression
        if not expression:
            return
        variable_declaration = self._node.variable_declaration
        if self._node.type == NodeType.VARIABLE and variable_declaration:
            # Update the expression to be an assignement to the variable
            expression = assignment_to_variable(
                variable_declaration, expression, self._node.compilation_unit
            )
            self._node.add_expression(expression, bypass_verif_empty=True)
        self._node.track_expression_uses()

    def _add_expression(self) -> None:
        """Give the node the initial value of its variable, or its parsed expression"""
        if self._node.type == NodeType.VARIABLE and not self._node.expression:
            variable_declaration = self._node.variable_declaration
            assert variable_declaration is not None
            expression = variable_declaration.expression
            if expression:
                self._node.add_expression(expression)
        if self._unparsed_expression is not None and self._unparsed_expression:
            expression = parse_yul(self._scope, self, self._unparsed_expression)
            if expression:
                self._node.add_expression(expression)


def link_underlying_nodes(node1: YulNode, node2: YulNode) -> None:
    link_nodes(node1.underlying_node, node2.underlying_node)


def _name_to_yul_name(variable_name: str, yul_id: list[str]) -> str:
    """
    Translate the variable name to a unique yul name
    Within the same function, yul blocks can declare
    different variables with the same name
    We need to create unique name per variable
    to prevent collision during the SSA generation

    :param var:
    :param yul_id:
    :return:
    """
    return variable_name + f"_{'_'.join(yul_id)}"


class YulScope(metaclass=abc.ABCMeta):
    __slots__ = [
        "_contract",
        "_halts",
        "_id",
        "_leaves",
        "_loop_jumps",
        "_parent_func",
        "_yul_local_functions",
        "_yul_local_variables",
        "block_path",
    ]

    def __init__(
        self,
        contract: Contract | None,
        yul_id: list[str],
        parent_func: Function,
        block_path: tuple[str, ...] = (),
    ) -> None:
        self._contract = contract
        self._id: list[str] = yul_id
        self._yul_local_variables: list[YulLocalVariable] = []
        # Each function with the path of the block declaring it: a Yul function is visible in
        # its block and the blocks nested in it, so sibling blocks can declare the same name
        self._yul_local_functions: list[tuple[tuple[str, ...], YulFunction]] = []
        # The source locations of the Yul blocks being converted, outermost first
        self.block_path: tuple[str, ...] = block_path
        self._parent_func: Function = parent_func
        # The break and continue nodes of each for loop being converted, innermost last
        self._loop_jumps: list[list[YulNode]] = []
        # The leave nodes of a Yul function
        self._leaves: list[YulNode] = []
        # The statements ending the execution (return, revert, stop, invalid, selfdestruct)
        self._halts: list[YulNode] = []

    def enter_loop(self) -> None:
        self._loop_jumps.append([])

    def exit_loop(self) -> list["YulNode"]:
        """The break and continue nodes of the loop whose body was converted."""
        return self._loop_jumps.pop()

    def add_loop_jump(self, node: "YulNode") -> None:
        if not self._loop_jumps:
            raise SlitherException(f"break or continue outside of a loop in {self.parent_func}")
        self._loop_jumps[-1].append(node)

    def add_leave(self, node: "YulNode") -> None:
        self._leaves.append(node)

    def add_halt(self, node: "YulNode") -> None:
        self._halts.append(node)

    @property
    def halts(self) -> list["YulNode"]:
        """The statements of the scope that end the execution"""
        return list(self._halts)

    def end_halting_paths(self) -> None:
        """A statement ending the execution has no successor: the statements after it were
        linked to it as if it fell through"""
        for halt in self._halts:
            _jump_to(halt, None)

    @property
    @abc.abstractmethod
    def nodes(self) -> list["YulNode"]:
        """The nodes of the scope, in creation order"""

    @property
    def id(self) -> list[str]:
        return self._id

    @property
    def contract(self) -> Contract | None:
        return self._contract

    @property
    def compilation_unit(self) -> SlitherCompilationUnit:
        return self._parent_func.compilation_unit

    @property
    def parent_func(self) -> Function:
        return self._parent_func

    @property
    @abc.abstractmethod
    def function(self) -> Function:
        pass

    @abc.abstractmethod
    def new_node(self, node_type: NodeType, src: str) -> YulNode:
        pass

    @property
    @abc.abstractmethod
    def block(self) -> "YulBlock":
        """The inline assembly block this scope is in"""

    @property
    def file_scope(self) -> FileScope:
        return self._parent_func.file_scope

    def add_yul_local_variable(self, var: "YulLocalVariable") -> None:
        self._yul_local_variables.append(var)

    def get_yul_local_variable_from_name(self, variable_name: str) -> Optional["YulLocalVariable"]:
        return next(
            (
                v
                for v in self._yul_local_variables
                if v.underlying.name == _name_to_yul_name(variable_name, self.id)
            ),
            None,
        )

    def add_yul_local_function(self, func: "YulFunction", declared_in: tuple[str, ...]) -> None:
        self._yul_local_functions.append((declared_in, func))

    def get_declared_yul_local_variable(self, variable_name: str) -> "YulLocalVariable":
        """Return a yul local variable that must have been declared (converted) already"""
        variable = self.get_yul_local_variable_from_name(variable_name)
        if variable is None:
            raise SlitherException(f"yul local variable {variable_name} was not declared")
        return variable

    def get_yul_local_function_from_name(
        self, func_name: str, block_path: tuple[str, ...]
    ) -> Optional["YulFunction"]:
        """The function func_name visible in the block at block_path: declared in the innermost
        block enclosing it"""
        visible = [
            (len(declared_in), func)
            for declared_in, func in self._yul_local_functions
            if func.underlying.name == func_name and block_path[: len(declared_in)] == declared_in
        ]
        return max(visible, key=lambda found: found[0])[1] if visible else None


class YulLocalVariable:
    __slots__ = ["_root", "_variable"]

    def __init__(self, var: LocalVariable, root: YulScope, ast: dict[str, Any]) -> None:
        assert ast["nodeType"] == "YulTypedName"

        self._variable = var
        self._root = root

        # start initializing the underlying variable
        var.set_function(root.function)
        var.set_offset(ast["src"], root.compilation_unit)

        var.name = _name_to_yul_name(ast["name"], root.id)
        var.set_type(ElementaryType("uint256"))
        var.set_location(DataLocation.MEMORY)

    @property
    def underlying(self) -> LocalVariable:
        return self._variable


class YulFunction(YulScope):
    __slots__ = ["_ast", "_entrypoint", "_function", "_nodes", "_root", "node_scope"]

    def __init__(
        self, func: Function, root: YulScope, ast: dict[str, Any], node_scope: Function | Scope
    ) -> None:
        super().__init__(
            root.contract,
            root.id + [ast["name"]],
            parent_func=root.parent_func,
            block_path=root.block_path,
        )

        assert ast["nodeType"] == "YulFunctionDefinition"

        self._function: Function = func
        self._root: YulScope = root
        self._ast: dict[str, Any] = ast

        # start initializing the underlying function

        func.name = ast["name"]
        func.set_visibility(Visibility.PRIVATE)
        func.set_offset(ast["src"], root.compilation_unit)
        if isinstance(func, FunctionContract):
            # yul functions are FunctionContract only within a contract's function
            contract = root.contract
            assert contract is not None
            func.set_contract(contract)
            func.set_contract_declarer(contract)
        func.compilation_unit = root.compilation_unit
        func.internal_scope = root.id
        func.is_implemented = True
        self.node_scope = node_scope

        self._nodes: list[YulNode] = []
        self._entrypoint = self.new_node(NodeType.ASSEMBLY, ast["src"])
        func.entry_point = self._entrypoint.underlying_node

        self.add_yul_local_function(self, root.block_path)

    @property
    def underlying(self) -> Function:
        return self._function

    @property
    def function(self) -> Function:
        return self._function

    @property
    def nodes(self) -> list[YulNode]:
        return self._nodes

    @property
    def root(self) -> YulScope:
        return self._root

    @property
    def block(self) -> "YulBlock":
        return self._root.block

    def convert_signature(self) -> YulNode:
        """Declare the parameters and return variables; return the last node declaring one.

        It precedes the registration of the function, which keys it by its signature.
        """
        node = self.new_node(NodeType.ENTRYPOINT, self._ast["src"])
        link_underlying_nodes(self._entrypoint, node)

        for param in self._ast.get("parameters", []):
            node = convert_yul(self, node, param, self.node_scope)
            self._function.add_parameters(
                self.get_declared_yul_local_variable(param["name"]).underlying
            )

        for ret in self._ast.get("returnVariables", []):
            node = convert_yul(self, node, ret, self.node_scope)
            self._function.add_return(self.get_declared_yul_local_variable(ret["name"]).underlying)
        return node

    def convert_body(self, node: YulNode) -> None:
        convert_yul(self, node, self._ast["body"], self.node_scope)
        # `leave` ends the function: the statements after it are not its successors
        for leave in self._leaves:
            _jump_to(leave, None)
        self.end_halting_paths()

    def parse_body(self) -> None:
        for node in self._nodes:
            node.analyze_expressions()
        # Like a Solidity function's, the nodes reachable from the entry (FunctionSolc)
        worklist = [self._entrypoint.underlying_node]
        while worklist:
            current = worklist.pop()
            if not current.is_reachable:
                current.set_is_reachable(True)
                worklist.extend(current.sons)
        for _, f in self._yul_local_functions:
            if f != self:
                f.parse_body()

    def new_node(self, node_type: NodeType, src: str) -> YulNode:
        if self._function:
            node = self._function.new_node(node_type, src, self.node_scope)
        else:
            raise SlitherException("standalone yul objects are not supported yet")

        yul_node = YulNode(node, self)
        self._nodes.append(yul_node)
        return yul_node


class YulBlock(YulScope):
    """
    A YulBlock represents a standalone yul component.
    For example an inline assembly block

    """

    __slots__ = [
        "_bind_reference",
        "_entrypoint",
        "_external_references",
        "_nodes",
        "_parent_func",
        "node_scope",
    ]

    def __init__(
        self,
        contract: Contract | None,
        entrypoint: Node,
        yul_id: list[str],
        node_scope: Scope | Function,
        references: tuple[dict[str, ExternalReference], Callable[[int], Expression]],
    ) -> None:
        """
        references holds solc's external references of the block, by location of the Yul
        identifier, and the function giving the Identifier of a Solidity declaration id.
        """
        super().__init__(contract, yul_id, entrypoint.function)

        self._entrypoint: YulNode = YulNode(entrypoint, self)
        self._nodes: list[YulNode] = []
        self.node_scope = node_scope
        self._external_references, self._bind_reference = references

    @property
    def block(self) -> "YulBlock":
        return self

    def external_identifier(self, src: str) -> Expression | None:
        """The Solidity declaration the Yul identifier at src refers to, if any"""
        reference = self._external_references.get(src)
        if reference is None:
            return None
        identifier = self._bind_reference(reference.declaration)
        if isinstance(identifier, Identifier) and isinstance(identifier.value, Contract):
            # A library name denotes the address of the library, as address(L) in Solidity
            return TypeConversion(identifier, ElementaryType("address"))
        return _with_suffix(identifier, reference.suffix)

    @property
    def entrypoint(self) -> YulNode:
        return self._entrypoint

    @property
    def function(self) -> Function:
        return self._parent_func

    @property
    def nodes(self) -> list[YulNode]:
        return self._nodes

    def new_node(self, node_type: NodeType, src: str) -> YulNode:
        if self._parent_func:
            node = self._parent_func.new_node(node_type, src, self.node_scope)
        else:
            raise SlitherException("standalone yul objects are not supported yet")

        yul_node = YulNode(node, self)
        self._nodes.append(yul_node)
        return yul_node

    def convert(self, ast: dict[str, Any]) -> YulNode:
        yul_node = convert_yul(self, self._entrypoint, ast, self.node_scope)
        for _, f in self._yul_local_functions:
            f.parse_body()
        return yul_node

    def analyze_expressions(self) -> None:
        for node in self._nodes:
            node.analyze_expressions()


###################################################################################
###################################################################################
# region Block conversion
###################################################################################
###################################################################################


# The functions in this region, at a high level, will extract the control flow
# structures and metadata from the input AST. These include things like function
# definitions and local variables.
#
# Each function takes three parameters:
#     1)  root is the current YulScope, where you can find things like local variables
#     2)  parent is the previous YulNode, which you'll have to link to
#     3)  ast is a dictionary and is the current node in the Yul ast being converted
#
# Each function must return a single parameter:
#     1)  the new YulNode that the CFG ends at
#
# The entrypoint is the function at the end of this region, `convert_yul`, which
# dispatches to a specialized function based on a lookup dictionary.


def convert_yul_block(
    root: YulScope, parent: YulNode, ast: dict[str, Any], node_scope: Function | Scope
) -> YulNode:
    outer = root.block_path
    root.block_path = (*outer, ast["src"])
    for statement in ast["statements"]:
        parent = convert_yul(root, parent, statement, node_scope)
    root.block_path = outer
    return parent


def convert_yul_function_definition(
    root: YulScope, parent: YulNode, ast: dict[str, Any], node_scope: Function | Scope
) -> YulNode:
    top_node_scope = node_scope
    while not isinstance(top_node_scope, Function):
        top_node_scope = top_node_scope.father

    func: FunctionTopLevel | FunctionContract
    if isinstance(top_node_scope, FunctionTopLevel):
        scope = root.file_scope
        func = FunctionTopLevel(root.compilation_unit, scope)
        # Note: we do not add the function in the scope
        # While its a top level function, it is not accessible outside of the function definition
        # In practice we should probably have a specific function type for function defined within a function
    else:
        func = FunctionContract(root.compilation_unit)

    func.function_language = FunctionLanguage.Yul
    yul_function = YulFunction(func, root, ast, node_scope)
    signature_end = yul_function.convert_signature()

    if root.contract and isinstance(func, FunctionContract):
        root.contract.add_function(func)

    root.compilation_unit.add_function(func)
    root.add_yul_local_function(yul_function, root.block_path)

    yul_function.convert_body(signature_end)

    return parent


def convert_yul_variable_declaration(
    root: YulScope, parent: YulNode, ast: dict[str, Any], node_scope: Function | Scope
) -> YulNode:
    for variable_ast in ast["variables"]:
        parent = convert_yul(root, parent, variable_ast, node_scope)

    node = root.new_node(NodeType.EXPRESSION, ast["src"])
    node.add_unparsed_expression(ast)
    link_underlying_nodes(parent, node)

    return node


def convert_yul_assignment(
    root: YulScope, parent: YulNode, ast: dict[str, Any], _node_scope: Function | Scope
) -> YulNode:
    node = root.new_node(NodeType.EXPRESSION, ast["src"])
    node.add_unparsed_expression(ast)
    link_underlying_nodes(parent, node)
    return node


def convert_yul_expression_statement(
    root: YulScope, parent: YulNode, ast: dict[str, Any], _node_scope: Function | Scope
) -> YulNode:
    src = ast["src"]
    expression_ast = ast["expression"]

    expression = root.new_node(NodeType.EXPRESSION, src)
    expression.add_unparsed_expression(expression_ast)
    link_underlying_nodes(parent, expression)
    if _halts(expression_ast):
        root.add_halt(expression)

    return expression


# The builtins that end the execution of the transaction (or of the call frame)
_HALTING_BUILTINS = frozenset({"return", "revert", "stop", "invalid", "selfdestruct"})


def _halts(ast: dict[str, Any]) -> bool:
    """Whether the Yul expression statement ends the execution"""
    if ast.get("nodeType") != "YulFunctionCall":
        return False
    return ast["functionName"].get("name") in _HALTING_BUILTINS


def convert_yul_if(
    root: YulScope, parent: YulNode, ast: dict[str, Any], node_scope: Function | Scope
) -> YulNode:
    # we're cheating and pretending that yul supports if/else so we can convert switch cleaner

    src = ast["src"]
    condition_ast = ast["condition"]
    true_body_ast = ast["body"]
    false_body_ast = ast.get("false_body")

    condition = root.new_node(NodeType.IF, src)
    end = root.new_node(NodeType.ENDIF, src)

    condition.add_unparsed_expression(condition_ast)

    true_body = convert_yul(root, condition, true_body_ast, node_scope)

    if false_body_ast:
        false_body = convert_yul(root, condition, false_body_ast, node_scope)
        link_underlying_nodes(false_body, end)
    else:
        link_underlying_nodes(condition, end)

    link_underlying_nodes(parent, condition)
    link_underlying_nodes(true_body, end)

    return end


def convert_yul_switch(
    root: YulScope, parent: YulNode, ast: dict[str, Any], node_scope: Function | Scope
) -> YulNode:
    """
    This is unfortunate. We don't really want a switch in our IR so we're going to
    translate it into a series of if/else statements.
    """
    cases_ast = ast["cases"]
    expression_ast = ast["expression"]

    # this variable stores the result of the expression so we don't accidentally compute it more than once
    switch_expr_var = f"switch_expr_{ast['src'].replace(':', '_')}"

    rewritten_switch = {
        "nodeType": "YulBlock",
        "src": ast["src"],
        "statements": [
            {
                "nodeType": "YulVariableDeclaration",
                "src": expression_ast["src"],
                "variables": [
                    {
                        "nodeType": "YulTypedName",
                        "src": expression_ast["src"],
                        "name": switch_expr_var,
                        "type": "",
                    },
                ],
                "value": expression_ast,
            },
        ],
    }

    last_if: dict[str, Any] | None = None

    default_ast = None

    for case_ast in cases_ast:
        body_ast = case_ast["body"]
        value_ast = case_ast["value"]

        if value_ast == "default":
            default_ast = case_ast
            continue

        current_if = {
            "nodeType": "YulIf",
            "src": case_ast["src"],
            "condition": {
                "nodeType": "YulFunctionCall",
                "src": case_ast["src"],
                "functionName": {
                    "nodeType": "YulIdentifier",
                    "src": case_ast["src"],
                    "name": "eq",
                },
                "arguments": [
                    {
                        "nodeType": "YulIdentifier",
                        "src": case_ast["src"],
                        "name": switch_expr_var,
                    },
                    value_ast,
                ],
            },
            "body": body_ast,
        }

        if last_if is not None:
            last_if["false_body"] = current_if
        else:
            rewritten_switch["statements"].append(current_if)

        last_if = current_if

    if default_ast is not None:
        body_ast = default_ast["body"]

        if last_if is not None:
            last_if["false_body"] = body_ast
        else:
            rewritten_switch["statements"].append(body_ast)

    return convert_yul(root, parent, rewritten_switch, node_scope)


def convert_yul_for_loop(
    root: YulScope, parent: YulNode, ast: dict[str, Any], node_scope: Function | Scope
) -> YulNode:
    pre_ast = ast["pre"]
    condition_ast = ast["condition"]
    post_ast = ast["post"]
    body_ast = ast["body"]

    start_loop = root.new_node(NodeType.STARTLOOP, ast["src"])
    end_loop = root.new_node(NodeType.ENDLOOP, ast["src"])

    link_underlying_nodes(parent, start_loop)

    pre = convert_yul(root, start_loop, pre_ast, node_scope)

    condition = root.new_node(NodeType.IFLOOP, condition_ast["src"])
    condition.add_unparsed_expression(condition_ast)
    link_underlying_nodes(pre, condition)

    # The body is the first son of the condition (son_true), the end of the loop the second
    root.enter_loop()
    body = convert_yul(root, condition, body_ast, node_scope)
    jumps = root.exit_loop()

    nodes = root.nodes
    post_start = len(nodes)
    post = convert_yul(root, body, post_ast, node_scope)
    # continue goes to the post block (to the condition when it is empty)
    post_entry = nodes[post_start] if len(nodes) > post_start else condition

    link_underlying_nodes(post, condition)

    link_underlying_nodes(condition, end_loop)

    for jump in jumps:
        _jump_to(jump, end_loop if jump.underlying_node.type is NodeType.BREAK else post_entry)

    return end_loop


def _jump_to(node: YulNode, target: YulNode | None) -> None:
    """Make `target` the only successor of the jump `node` (none for `leave`): the statements
    after a jump were linked to it as if it fell through."""
    underlying = node.underlying_node
    for son in underlying.sons:
        son.remove_father(underlying)
    underlying.set_sons([])
    if target is not None:
        link_underlying_nodes(node, target)


def convert_yul_break(
    root: YulScope, parent: YulNode, ast: dict[str, Any], _node_scope: Function | Scope
) -> YulNode:
    break_ = root.new_node(NodeType.BREAK, ast["src"])
    link_underlying_nodes(parent, break_)
    root.add_loop_jump(break_)
    return break_


def convert_yul_continue(
    root: YulScope, parent: YulNode, ast: dict[str, Any], _node_scope: Function | Scope
) -> YulNode:
    continue_ = root.new_node(NodeType.CONTINUE, ast["src"])
    link_underlying_nodes(parent, continue_)
    root.add_loop_jump(continue_)
    return continue_


def convert_yul_leave(
    root: YulScope, parent: YulNode, ast: dict[str, Any], _node_scope: Function | Scope
) -> YulNode:
    leave = root.new_node(NodeType.RETURN, ast["src"])
    link_underlying_nodes(parent, leave)
    root.add_leave(leave)
    return leave


def convert_yul_typed_name(
    root: YulScope, parent: YulNode, ast: dict[str, Any], _node_scope: Function | Scope
) -> YulNode:
    local_var = LocalVariable()

    var = YulLocalVariable(local_var, root, ast)
    root.add_yul_local_variable(var)

    node = root.new_node(NodeType.VARIABLE, ast["src"])
    node.underlying_node.add_variable_declaration(local_var)
    link_underlying_nodes(parent, node)

    return node


def convert_yul_unsupported(
    root: YulScope, parent: YulNode, ast: dict[str, Any], _node_scope: Function | Scope
) -> YulNode:
    raise SlitherException(
        f"no converter available for {ast['nodeType']} {json.dumps(ast, indent=2)}"
    )


def convert_yul(
    root: YulScope, parent: YulNode, ast: dict[str, Any], node_scope: Function | Scope
) -> YulNode:
    return converters.get(ast["nodeType"], convert_yul_unsupported)(root, parent, ast, node_scope)


converters = {
    "YulBlock": convert_yul_block,
    "YulFunctionDefinition": convert_yul_function_definition,
    "YulVariableDeclaration": convert_yul_variable_declaration,
    "YulAssignment": convert_yul_assignment,
    "YulExpressionStatement": convert_yul_expression_statement,
    "YulIf": convert_yul_if,
    "YulSwitch": convert_yul_switch,
    "YulForLoop": convert_yul_for_loop,
    "YulBreak": convert_yul_break,
    "YulContinue": convert_yul_continue,
    "YulLeave": convert_yul_leave,
    "YulTypedName": convert_yul_typed_name,
}

# endregion
###################################################################################
###################################################################################

###################################################################################
###################################################################################
# region Expression parsing
###################################################################################
###################################################################################

"""
The functions in this region parse the AST into expressions.

Each function takes three parameters:
    1)  root is the same root as above
    2)  node is the CFG node which stores this expression
    3)  ast is the same ast as above

Each function must return a single parameter:
    1) The operation that was parsed, or None

The entrypoint is the function at the end of this region, `parse_yul`, which
dispatches to a specialized function based on a lookup dictionary.
"""


def _parse_yul_expression(root: YulScope, node: YulNode, ast: dict[str, Any]) -> Expression:
    """Parse a yul AST node that must produce an expression"""
    expression = parse_yul(root, node, ast)
    if expression is None:
        raise SlitherException(f"expected an expression for {ast['nodeType']}")
    return expression


def _parse_yul_assignment_common(
    root: YulScope, node: YulNode, ast: dict[str, Any], key: str
) -> Expression | None:
    lhs: list[Identifier | MemberAccess] = []
    for arg in ast[key]:
        lhs_expression = parse_yul(root, node, arg)
        # A member for a suffix, as in `fp.address := a` or `c.length := n`
        if not isinstance(lhs_expression, (Identifier, MemberAccess)):
            raise SlitherException(
                f"expected a variable on the left side of {ast['nodeType']} at {arg['src']}"
            )
        lhs.append(lhs_expression)
    rhs = _parse_yul_expression(root, node, ast["value"])

    # The value assigned is a word, or a tuple of words
    word = ElementaryType("uint256")
    value_type: Type | str = word if len(lhs) == 1 else types_to_typestr([word] * len(lhs))
    return AssignmentOperation(vars_to_val(lhs), rhs, AssignmentOperationType.ASSIGN, value_type)


def parse_yul_variable_declaration(
    root: YulScope, node: YulNode, ast: dict[str, Any]
) -> Expression | None:
    """
    We already created variables in the conversion phase, so just do
    the assignment
    """

    if "value" not in ast or not ast["value"]:
        return None

    return _parse_yul_assignment_common(root, node, ast, "variables")


def parse_yul_assignment(root: YulScope, node: YulNode, ast: dict[str, Any]) -> Expression | None:
    return _parse_yul_assignment_common(root, node, ast, "variableNames")


def parse_yul_function_call(
    root: YulScope, node: YulNode, ast: dict[str, Any]
) -> Expression | None:
    args = [_parse_yul_expression(root, node, arg) for arg in ast["arguments"]]
    ident = parse_yul(root, node, ast["functionName"])

    if not isinstance(ident, Identifier):
        raise SlitherException("expected identifier from parsing function name")

    if isinstance(ident.value, YulBuiltin):
        name = ident.value.name
        if name in binary_ops:
            if name in ["shl", "shr", "sar"]:
                # lmao ok
                return BinaryOperation(args[1], args[0], binary_ops[name])

            return BinaryOperation(args[0], args[1], binary_ops[name])

        if name in unary_ops:
            return UnaryOperation(args[0], unary_ops[name])

        if name == "stop":
            name = "return"
            ident = Identifier(yul_builtin(name))
            args = [
                Literal("0", ElementaryType("uint256")),
                Literal("0", ElementaryType("uint256")),
            ]

        else:
            ident = Identifier(yul_builtin(ident.value.name))

    if isinstance(ident.value, Function):
        return CallExpression(ident, args, vars_to_typestr(ident.value.returns))
    if isinstance(ident.value, SolidityFunction):
        return CallExpression(ident, args, types_to_typestr(ident.value.return_type))

    raise SlitherException(f"unexpected function call target type {type(ident.value)!s}")


def _with_suffix(identifier: Expression, suffix: str | None) -> Expression:
    """
    "x.length", "fp.address" and "fp.selector" are the members of the same names, and so is
    "x.offset" of a state variable (its byte offset in its slot, which the storage layout of the
    contract defines) and of a calldata variable (the offset of its data, which `x.offset := v`
    changes without changing its length). Otherwise "x.slot" is the variable itself: in Yul, a
    storage variable denotes its slot. A storage pointer is always at the start of its slot.
    """
    if suffix in ("length", "address", "selector"):
        member_type = {"length": "uint256", "address": "address", "selector": "bytes4"}[suffix]
        return MemberAccess(suffix, member_type, identifier)
    if suffix == "offset" and isinstance(identifier, Identifier):
        variable = identifier.value
        if isinstance(variable, LocalVariable) and variable.is_storage:
            return Literal("0", ElementaryType("uint256"))
        is_calldata = isinstance(variable, LocalVariable) and variable.location == "calldata"
        if isinstance(variable, StateVariable) or is_calldata:
            # The offset of a calldata array is one of its two words, with its length
            return MemberAccess("offset", "uint256", identifier)
    return identifier


def _yul_declaration(root: YulScope, name: str, block_path: tuple[str, ...]) -> Expression | None:
    """The Yul variable or function named name, in root or the scopes enclosing it"""
    variable = root.get_yul_local_variable_from_name(name)
    if variable:
        return Identifier(variable.underlying)
    scope: YulScope | None = root
    while scope is not None:
        func = scope.get_yul_local_function_from_name(name, block_path)
        if func:
            return Identifier(func.underlying)
        scope = scope.root if isinstance(scope, YulFunction) else None
    return None


def parse_yul_identifier(root: YulScope, _node: YulNode, ast: dict[str, Any]) -> Expression | None:
    name = ast["name"]
    # A Yul declaration can be named like a builtin of a later EVM version
    declaration = _yul_declaration(root, name, _node.block_path)
    if declaration is not None:
        return declaration
    external = root.block.external_identifier(ast["src"])
    if external is not None:
        return external
    if name in builtins:
        return Identifier(YulBuiltin(name))
    raise SlitherException(
        f"unresolved reference to identifier {name} at {ast['src']} in {root.parent_func}: "
        "solc reports no Solidity declaration for it"
    )


def parse_yul_literal(_root: YulScope, _node: YulNode, ast: dict[str, Any]) -> Expression | None:
    kind = ast["kind"]

    if kind == "string":
        # Solc 0.8.0 use value, 0.8.16 use hexValue - not sure when this changed was made
        if "value" in ast:
            value = ast["value"]
        else:
            value = ast["hexValue"]
    else:
        # number/bool
        value = ast["value"]

    if not kind:
        kind = "bool" if value in ["true", "false"] else "uint256"

    if kind == "number":
        kind = "uint256"

    return Literal(value, ElementaryType(kind))


def parse_yul_typed_name(root: YulScope, _node: YulNode, ast: dict[str, Any]) -> Expression | None:
    var = root.get_declared_yul_local_variable(ast["name"])

    i = Identifier(var.underlying)
    var_type = var.underlying.type
    # yul local variables are always typed with an ElementaryType
    assert var_type is not None, f"{var.underlying} is untyped"
    i.type = var_type
    return i


def parse_yul_unsupported(
    _root: YulScope, _node: YulNode, ast: dict[str, Any]
) -> Expression | None:
    raise SlitherException(f"no parser available for {ast['nodeType']} {json.dumps(ast, indent=2)}")


def parse_yul(root: YulScope, node: YulNode, ast: dict[str, Any]) -> Expression | None:
    op: Expression | None = parsers.get(ast["nodeType"], parse_yul_unsupported)(root, node, ast)
    if op is not None:
        op.set_offset(ast["src"], root.compilation_unit)
    return op


parsers = {
    "YulVariableDeclaration": parse_yul_variable_declaration,
    "YulAssignment": parse_yul_assignment,
    "YulFunctionCall": parse_yul_function_call,
    "YulIdentifier": parse_yul_identifier,
    "YulTypedName": parse_yul_typed_name,
    "YulLiteral": parse_yul_literal,
}


# endregion
###################################################################################
###################################################################################


class _HasType(Protocol):
    @property
    def type(self) -> object: ...


def vars_to_typestr(rets: Sequence[_HasType]) -> str:
    return types_to_typestr([ret.type for ret in rets])


def types_to_typestr(types: Sequence[object]) -> str:
    if len(types) == 0:
        return ""
    if len(types) == 1:
        return str(types[0])
    return f"tuple({','.join(str(t) for t in types)})"


def vars_to_val(
    vars_to_convert: Sequence[Identifier | MemberAccess],
) -> Identifier | MemberAccess | TupleExpression:
    if len(vars_to_convert) == 1:
        return vars_to_convert[0]
    tuple_elements: list[Expression | None] = list(vars_to_convert)
    return TupleExpression(tuple_elements)
