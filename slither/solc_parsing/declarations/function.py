import logging
from typing import TYPE_CHECKING, Optional, TypeVar, Union

from slither.core.declarations.natspec import parse_natspec
from slither.core.declarations.visibility import Visibility
from slither.analyses.storage_pointer.propagation import is_reference_type
from slither.core.variables.data_location import DataLocation
from slither.core.cfg.node import Node, NodeType, insert_node, link_nodes
from slither.core.cfg.scope import Scope
from slither.core.cfg.try_catch import TryCatchClause, TryCatchClauseKind
from slither.core.declarations.contract import Contract
from slither.core.declarations.function import (
    Function,
    FunctionType,
    ModifierStatements,
)
from slither.core.declarations.function_contract import FunctionContract
from slither.core.declarations.modifier import Modifier
from slither.core.expressions import Identifier
from slither.core.source_mapping.source_mapping import Source, _convert_source_mapping
from slither.core.variables.local_variable import LocalVariable
from slither.core.variables.local_variable_init_from_tuple import LocalVariableInitFromTuple
from slither.solc_parsing.ast import nodes as n
from slither.solc_parsing.cfg.node import NodeSolc
from slither.solc_parsing.declarations.caller_context import CallerContextExpression
from slither.solc_parsing.resolution.binding import bind
from slither.solc_parsing.exceptions import ParsingError
from slither.solc_parsing.expressions.expression_parsing import parse_modifier_invocation
from slither.solc_parsing.variables.local_variable import LocalVariableSolc
from slither.solc_parsing.variables.local_variable_init_from_tuple import (
    LocalVariableInitFromTupleSolc,
)
from slither.solc_parsing.yul.parse_yul import YulBlock, YulNode
from slither.solc_parsing.ast.yul_nodes import YulBlock as YulAst
from slither.solc_parsing.yul.text import parse_assembly

if TYPE_CHECKING:
    from slither.core.compilation_unit import SlitherCompilationUnit
    from slither.solc_parsing.declarations.contract import ContractSolc
    from slither.solc_parsing.slither_compilation_unit_solc import SolidityCompilationUnit


LOGGER = logging.getLogger("FunctionSolc")

# What a modifier invocation calls: a modifier, or a base constructor (its contract)
_CalledT = TypeVar("_CalledT", Contract, Function)


def link_underlying_nodes(node1: NodeSolc | YulNode, node2: NodeSolc | YulNode) -> None:
    link_nodes(node1.underlying_node, node2.underlying_node)


def _link_loop_jumps(jumps: list[NodeSolc], end_loop: NodeSolc, continue_target: NodeSolc) -> None:
    """Make the end of the loop the only successor of each break, and `continue_target` the one
    of each continue: the statements after a jump were linked to it as if it fell through"""
    for jump in jumps:
        underlying = jump.underlying_node
        for son in underlying.sons:
            son.remove_father(underlying)
        underlying.set_sons([])
        target = end_loop if underlying.type is NodeType.BREAK else continue_target
        link_underlying_nodes(jump, target)


def _reference_to(declaration: n.VariableDeclaration) -> n.Identifier:
    """An identifier referring to declaration, for expressions synthesized by the parser"""
    return n.Identifier(
        src=declaration.src,
        name=declaration.name,
        referenced_declaration=declaration.id,
        type_string=declaration.type_string,
    )


_CATCH_KINDS = {
    "Error": TryCatchClauseKind.ERROR,
    "Panic": TryCatchClauseKind.PANIC,
}

_JUMP_NODE_TYPES: dict[type[n.Statement], NodeType] = {
    n.Continue: NodeType.CONTINUE,
    n.Break: NodeType.BREAK,
    n.Throw: NodeType.THROW,
}


def _is_builtin_call(expression: n.Expression, name: str) -> bool:
    """A call of the builtin `name`: a declaration of that name would have a positive id"""
    if not isinstance(expression, n.FunctionCall):
        return False
    callee = expression.expression
    return (
        isinstance(callee, n.Identifier)
        and callee.name == name
        and (callee.referenced_declaration is None or callee.referenced_declaration < 0)
    )


def _always_reverts(statement: n.Statement) -> bool:
    """`revert E()`, `revert(...)`, `require(false, ...)` and `assert(false)`: the statements
    after it are unreachable"""
    if isinstance(statement, n.RevertStatement):
        return True
    if not isinstance(statement, n.ExpressionStatement):
        return False
    expression = statement.expression
    if _is_builtin_call(expression, "revert"):
        return True
    if not (_is_builtin_call(expression, "require") or _is_builtin_call(expression, "assert")):
        return False
    assert isinstance(expression, n.FunctionCall)
    condition = expression.arguments[0] if expression.arguments else None
    return isinstance(condition, n.Literal) and condition.value == "false"


def _expression_statement(statement: n.Statement) -> tuple[NodeType, n.Expression | None]:
    """The node type and expression of a statement that is a single expression node"""
    if isinstance(statement, n.Return):
        return NodeType.RETURN, statement.expression
    if isinstance(statement, n.EmitStatement):
        return NodeType.EXPRESSION, statement.event_call
    if isinstance(statement, n.RevertStatement):
        return NodeType.EXPRESSION, statement.error_call
    if isinstance(statement, n.ExpressionStatement):
        return NodeType.EXPRESSION, statement.expression
    raise ParsingError(f"Statement not parsed {type(statement).__name__} at {statement.src}")


class FunctionSolc(CallerContextExpression):
    # elems = [(type, name)]

    def __init__(
        self,
        function: Function,
        function_data: n.FunctionDefinition | n.ModifierDefinition,
        contract_parser: Optional["ContractSolc"],
        slither_parser: "SolidityCompilationUnit",
    ) -> None:
        self._slither_parser: SolidityCompilationUnit = slither_parser
        self._contract_parser = contract_parser
        self._function = function

        self._function.name = function_data.name
        if function_data.id is not None:
            self._function.id = function_data.id

        self._functionNotParsed = function_data
        self._returnsNotParsed: list[n.VariableDeclaration] = []
        self._params_was_analyzed = False
        self._content_was_analyzed = False

        self._counter_scope_local_variables = 0
        # variable renamed will map the solc id
        # to the variable.
        # Later if an expression provides the referencedDeclaration attr
        # we can retrieve the variable
        # It only matters if two variables have the same name in the function
        # which is only possible with solc > 0.5
        self._variables_renamed: dict[int, LocalVariableSolc | LocalVariableInitFromTupleSolc] = {}

        self._analyze_type()
        # Known from the declaration alone, so set before any body is parsed: a body can refer to
        # a function whose header (parameters, overrides) is analyzed after it
        self._analyze_declared_attributes()

        self._node_to_nodesolc: dict[Node, NodeSolc] = {}
        # The break and continue nodes of each loop being parsed, innermost last
        self._loop_jumps: list[list[NodeSolc]] = []
        # The nodes of statements that always revert: no statement runs after them
        self._reverting_nodes: set[Node] = set()
        self._node_to_yulobject: dict[Node, YulBlock] = {}

        self._local_variables_parser: list[LocalVariableSolc | LocalVariableInitFromTupleSolc] = []

        if function_data.documentation is not None:
            function.has_documentation = True
        function.natspec = parse_natspec(function_data.documentation)

    @property
    def underlying_function(self) -> Function:
        return self._function

    @property
    def contract_parser(self) -> Optional["ContractSolc"]:
        return self._contract_parser

    @property
    def slither_parser(self) -> "SolidityCompilationUnit":
        return self._slither_parser

    @property
    def compilation_unit(self) -> "SlitherCompilationUnit":
        return self._function.compilation_unit

    ###################################################################################
    ###################################################################################
    # region Variables
    ###################################################################################
    ###################################################################################

    @property
    def variables_renamed(
        self,
    ) -> dict[int, LocalVariableSolc | LocalVariableInitFromTupleSolc]:
        return self._variables_renamed

    def _add_local_variable(
        self, local_var_parser: LocalVariableSolc | LocalVariableInitFromTupleSolc
    ) -> None:
        # If two local variables have the same name
        # We add a suffix to the new variable
        # This is done to prevent collision during SSA translation
        # Use of while in case of collision
        # In the worst case, the name will be really long
        local_variable = local_var_parser.underlying_variable
        name = local_variable.name
        # Set from the declaration's name, which is "" for an unnamed variable
        assert name is not None
        if name != "":
            known_variables = [v.name for v in self._function.variables]
            while name in known_variables:
                name += f"_scope_{self._counter_scope_local_variables}"
                local_variable.name = name
                self._counter_scope_local_variables += 1
                known_variables = [v.name for v in self._function.variables]
        if local_var_parser.reference_id is not None:
            self._variables_renamed[local_var_parser.reference_id] = local_var_parser
        self._function.variables_as_dict[name] = local_variable
        self._local_variables_parser.append(local_var_parser)

    # endregion
    ###################################################################################
    ###################################################################################
    # region Analyses
    ###################################################################################
    ###################################################################################

    @property
    def function_not_parsed(self) -> n.FunctionDefinition | n.ModifierDefinition:
        return self._functionNotParsed

    def _analyze_type(self) -> None:
        """
        Analyz the type of the function
        Myst be called in the constructor as the name might change according to the function's type
        For example both the fallback and the receiver will have an empty name
        :return:
        """
        data = self._functionNotParsed
        if data.name == "":
            self._function.function_type = FunctionType.FALLBACK
            # 0.6.x introduced the receiver function
            # It has also an empty name, so we need to check the kind attribute
            if isinstance(data, n.FunctionDefinition) and data.kind == "receive":
                self._function.function_type = FunctionType.RECEIVE
        else:
            self._function.function_type = FunctionType.NORMAL

        if isinstance(self._function, FunctionContract):
            if self._function.name == self._function.contract_declarer.name:
                self._function.function_type = FunctionType.CONSTRUCTOR

    def _analyze_declared_attributes(self) -> None:
        """Visibility, mutability, kind and virtual, as the declaration states them."""
        data = self._functionNotParsed
        if isinstance(data, n.FunctionDefinition):
            self._analyze_function_attributes(data)
        self._function.visibility = Visibility(data.visibility)
        self._function.is_virtual = data.virtual

    def _analyze_function_attributes(self, data: n.FunctionDefinition) -> None:
        if data.state_mutability == "payable":
            self._function.payable = True
        elif data.state_mutability == "pure":
            self._function.pure = True
            self._function.view = True
        elif data.state_mutability == "view":
            self._function.view = True

        if data.kind == "constructor":
            self._function.function_type = FunctionType.CONSTRUCTOR
        self._function.is_implicit_constructor = data.implicit

    def link_overrides(self, function: Function) -> None:
        """Link function (the declaration parsed here, or a binding of it) to the functions of
        the bases of its contract that it overrides."""
        data = self._functionNotParsed
        if isinstance(data, n.FunctionDefinition):
            self._add_overrides(function, data.base_functions)

    def _add_overrides(self, function: Function, base_functions: list[int]) -> None:
        if not base_functions or not isinstance(function, FunctionContract):
            return
        for f_id in base_functions:
            for f in self.slither_parser.functions_by_id[f_id]:
                # Do not consider leaf contracts as overrides.
                # B is A { function a() override {} } and C is A { function a() override {} } override A.a(), not each other.
                if not isinstance(f, FunctionContract):
                    continue
                if f.contract == function.contract or f.contract in function.contract.inheritance:
                    function.overrides.append(f)
                    f.overridden_by.append(function)

    def _analyze_overrides(self) -> None:
        """Link the functions this one overrides, which needs every function to exist."""
        self.link_overrides(self._function)
        data = self._functionNotParsed

        # Attaches reference to override specifier e.g. X is referenced by "function a() override(X)"
        for override in data.overrides:
            if override.referenced_declaration is None:
                continue
            overridden_contract = self.slither_parser.contracts_by_id.get(
                override.referenced_declaration, None
            )
            if overridden_contract:
                overridden_contract.add_reference_from_raw_source(
                    override.src, self.compilation_unit
                )

    def analyze_params(self) -> None:
        # Can be re-analyzed due to inheritance
        if self._params_was_analyzed:
            return

        self._params_was_analyzed = True

        self._analyze_overrides()

        self._parse_params(self._functionNotParsed.parameters)
        if isinstance(self._functionNotParsed, n.FunctionDefinition):
            self._parse_returns(self._functionNotParsed.return_parameters)

    def analyze_content(self) -> None:
        if self._content_was_analyzed:
            return

        self._content_was_analyzed = True

        data = self._functionNotParsed
        assert isinstance(data, n.FunctionDefinition)

        self._function.is_implemented = data.body is not None
        if data.body is not None:
            self._parse_cfg(data.body)

        # Parse modifier after parsing all the block
        # In the case a local variable is used in the modifier
        for modifier in data.modifiers:
            self._parse_modifier(modifier)

        for local_var_parser in self._local_variables_parser:
            local_var_parser.analyze(self)

        for node_parser in self._node_to_nodesolc.values():
            node_parser.analyze_expressions(self)

        for yul_parser in self._node_to_yulobject.values():
            yul_parser.analyze_expressions()

        self._remove_alone_endif()

        self._fix_implicit_return(data.return_parameters)

        if self._function.entry_point:
            self._update_reachability(self._function.entry_point)

    # endregion
    ###################################################################################
    ###################################################################################
    # region Nodes
    ###################################################################################
    ###################################################################################

    def _new_node(
        self, node_type: NodeType, src: str | Source, scope: Union[Scope, "Function"]
    ) -> NodeSolc:
        node = self._function.new_node(node_type, src, scope)
        node_parser = NodeSolc(node)
        self._node_to_nodesolc[node] = node_parser
        return node_parser

    def _bind_external_reference(self, declaration: int) -> Identifier:
        """The Identifier of the Solidity declaration an assembly identifier refers to"""
        return Identifier(bind(declaration, None, self))

    def _new_yul_block(
        self,
        src: str,
        father_scope: Scope | Function,
        external_references: dict[str, n.ExternalReference],
    ) -> YulBlock:
        scope = Scope(False, True, father_scope)
        node = self._function.new_node(NodeType.ASSEMBLY, src, scope)
        contract = None
        if isinstance(self._function, FunctionContract):
            contract = self._function.contract
        # Numbered across the overloads of the function: the names of the Yul functions and
        # locals of each block are unique in the contract
        index = self._slither_parser.next_assembly_index(contract, self._function.name)
        yul_object = YulBlock(
            contract,
            node,
            [self._function.name, f"asm_{index}"],
            scope,
            (external_references, self._bind_external_reference),
        )
        self._node_to_yulobject[node] = yul_object
        return yul_object

    # endregion
    ###################################################################################
    ###################################################################################
    # region Parsing function
    ###################################################################################
    ###################################################################################

    def _parse_if(
        self, if_statement: n.IfStatement, node: NodeSolc, scope: Scope | Function
    ) -> NodeSolc:
        # IfStatement = 'if' '(' Expression ')' Statement ( 'else' Statement )?
        condition = if_statement.condition
        # Note: check if the expression could be directly
        # parsed here
        condition_node = self._new_node(NodeType.IF, condition.src, scope)
        condition_node.add_unparsed_expression(condition)
        link_underlying_nodes(node, condition_node)
        true_scope = Scope(scope.is_checked, False, scope)
        trueStatement = self._parse_statement(if_statement.true_body, condition_node, true_scope)
        falseStatement = None
        if if_statement.false_body is not None:
            false_scope = Scope(scope.is_checked, False, scope)
            falseStatement = self._parse_statement(
                if_statement.false_body, condition_node, false_scope
            )

        endIf_node = self._new_node(NodeType.ENDIF, if_statement.src, scope)
        link_underlying_nodes(trueStatement, endIf_node)
        if trueStatement is condition_node and falseStatement is not None:
            # An empty true branch adds no son, so the false branch was linked first: the
            # end-if just appended is the true son and must come first
            underlying = condition_node.underlying_node
            sons = underlying.sons
            underlying.set_sons([sons[-1], *sons[:-1]])

        if falseStatement:
            link_underlying_nodes(falseStatement, endIf_node)
        else:
            link_underlying_nodes(condition_node, endIf_node)
        return endIf_node

    def _parse_while(
        self, while_statement: n.WhileStatement, node: NodeSolc, scope: Scope | Function
    ) -> NodeSolc:
        # WhileStatement = 'while' '(' Expression ')' Statement

        node_startWhile = self._new_node(NodeType.STARTLOOP, while_statement.src, scope)

        body_scope = Scope(scope.is_checked, False, scope)
        condition = while_statement.condition
        node_condition = self._new_node(NodeType.IFLOOP, condition.src, scope)
        node_condition.add_unparsed_expression(condition)
        self._loop_jumps.append([])
        statement = self._parse_statement(while_statement.body, node_condition, body_scope)
        jumps = self._loop_jumps.pop()

        node_endWhile = self._new_node(NodeType.ENDLOOP, while_statement.src, scope)

        link_underlying_nodes(node, node_startWhile)
        link_underlying_nodes(node_startWhile, node_condition)
        link_underlying_nodes(statement, node_condition)
        link_underlying_nodes(node_condition, node_endWhile)

        _link_loop_jumps(jumps, node_endWhile, node_condition)
        return node_endWhile

    def _parse_for(
        self, statement: n.ForStatement, node: NodeSolc, scope: Scope | Function
    ) -> NodeSolc:
        # ForStatement = 'for' '(' (SimpleStatement)? ';' (Expression)? ';' (ExpressionStatement)? ')' Statement
        pre = statement.initialization_expression
        cond = statement.condition
        post = statement.loop_expression

        node_startLoop = self._new_node(NodeType.STARTLOOP, statement.src, scope)
        node_endLoop = self._new_node(NodeType.ENDLOOP, statement.src, scope)

        last_scope = scope

        if pre is not None:
            pre_scope = Scope(scope.is_checked, False, last_scope)
            last_scope = pre_scope
            node_init_expression = self._parse_statement(pre, node, pre_scope)
            link_underlying_nodes(node_init_expression, node_startLoop)
        else:
            link_underlying_nodes(node, node_startLoop)

        if cond is not None:
            cond_scope = Scope(scope.is_checked, False, last_scope)
            last_scope = cond_scope
            node_condition = self._new_node(NodeType.IFLOOP, cond.src, cond_scope)
            node_condition.add_unparsed_expression(cond)
            link_underlying_nodes(node_startLoop, node_condition)

            node_beforeBody = node_condition
        else:
            node_condition = None
            node_beforeBody = node_startLoop

        body_scope = Scope(scope.is_checked, False, last_scope)
        last_scope = body_scope
        self._loop_jumps.append([])
        node_body = self._parse_statement(statement.body, node_beforeBody, body_scope)
        jumps = self._loop_jumps.pop()

        # A continue runs the loop expression, then the condition
        continue_target = node_beforeBody
        if post is not None:
            node_loopexpression = self._parse_statement(post, node_body, last_scope)
            link_underlying_nodes(node_loopexpression, node_beforeBody)
            continue_target = node_loopexpression
        else:
            link_underlying_nodes(node_body, node_beforeBody)

        if node_condition:
            link_underlying_nodes(node_condition, node_endLoop)
        else:
            link_underlying_nodes(
                node_startLoop, node_endLoop
            )  # this is an infinite loop but we can't break our cfg

        _link_loop_jumps(jumps, node_endLoop, continue_target)
        return node_endLoop

    def _parse_dowhile(
        self, do_while_statement: n.DoWhileStatement, node: NodeSolc, scope: Scope | Function
    ) -> NodeSolc:
        node_startDoWhile = self._new_node(NodeType.STARTLOOP, do_while_statement.src, scope)
        condition_scope = Scope(scope.is_checked, False, scope)

        condition = do_while_statement.condition
        node_condition = self._new_node(NodeType.IFLOOP, condition.src, condition_scope)
        node_condition.add_unparsed_expression(condition)
        self._loop_jumps.append([])
        statement = self._parse_statement(do_while_statement.body, node_condition, condition_scope)
        jumps = self._loop_jumps.pop()

        body_scope = Scope(scope.is_checked, False, condition_scope)
        node_endDoWhile = self._new_node(NodeType.ENDLOOP, do_while_statement.src, body_scope)

        link_underlying_nodes(node, node_startDoWhile)
        # empty block, loop from the start to the condition
        if not node_condition.underlying_node.sons:
            link_underlying_nodes(node_startDoWhile, node_condition)
        else:
            link_nodes(
                node_startDoWhile.underlying_node,
                node_condition.underlying_node.sons[0],
            )
        link_underlying_nodes(statement, node_condition)
        link_underlying_nodes(node_condition, node_endDoWhile)
        _link_loop_jumps(jumps, node_endDoWhile, node_condition)
        return node_endDoWhile

    def _parse_try_catch(
        self, statement: n.TryStatement, node: NodeSolc, scope: Scope | Function
    ) -> NodeSolc:
        """
        Build the CFG of a try/catch statement:

            TRY (external call) -> CATCH_NORMAL -> success block -+
                                -> CATCH_ERROR  -> catch block   -+-> ENDTRY
                                -> CATCH_ERROR  -> catch block   -+

        The external call is the only operation whose failure reaches the catch clauses.
        The returns(...) variables are defined in the CATCH_NORMAL node, so they are only
        defined on the success edge.
        """
        if not statement.clauses:
            raise ParsingError(f"Try/Catch without clauses at {statement.src}")

        catch_scope = Scope(scope.is_checked, False, scope)
        try_node = self._new_node(NodeType.TRY, statement.src, catch_scope)
        try_node.add_unparsed_expression(statement.external_call)
        link_underlying_nodes(node, try_node)

        # The first clause is the success clause, the following ones are the catch clauses
        last_nodes = [
            self._parse_try_clause(clause, try_node, catch_scope, index == 0)
            for index, clause in enumerate(statement.clauses)
        ]
        end_try = self._new_node(NodeType.ENDTRY, statement.src, scope)
        for last_node in last_nodes:
            link_underlying_nodes(last_node, end_try)
        return end_try

    def _parse_try_clause(
        self,
        clause: n.TryCatchClause,
        try_node: NodeSolc,
        scope: Scope | Function,
        is_success: bool,
    ) -> NodeSolc:
        clause_scope = Scope(scope.is_checked, False, scope)

        node_type = NodeType.CATCH_NORMAL if is_success else NodeType.CATCH_ERROR
        clause_node = self._new_node(node_type, clause.src, clause_scope)
        link_underlying_nodes(try_node, clause_node)

        if is_success:
            kind = TryCatchClauseKind.SUCCESS
        else:
            kind = _CATCH_KINDS.get(clause.error_name, TryCatchClauseKind.ANY)
        # Catch parameters are marked as initialized so they are not reported by
        # the uninitialized-local-variables detector
        parameters = self._add_try_clause_parameters(clause, initialized=not is_success)
        clause_node.underlying_node.set_try_catch_clause(TryCatchClause(kind, parameters))

        return self._parse_statement(clause.block, clause_node, clause_scope)

    def _add_try_clause_parameters(
        self, clause: n.TryCatchClause, initialized: bool
    ) -> tuple[LocalVariable | None, ...]:
        if clause.parameters is None:
            return ()
        declarations = clause.parameters.parameters
        # returns(...) with several values: each variable is initialized from the call's tuple
        from_tuple = len(declarations) > 1
        parameters: list[LocalVariable | None] = []
        for index, declaration in enumerate(declarations):
            if not declaration.name:
                parameters.append(None)
            elif from_tuple:
                parser = self._add_param_init_tuple(declaration, index)
                parameters.append(parser.underlying_variable)
            else:
                parameters.append(self._add_param(declaration, initialized).underlying_variable)
        return tuple(parameters)

    def _parse_variable_definition(
        self, statement: n.VariableDeclarationStatement, node: NodeSolc, scope: Scope | Function
    ) -> NodeSolc:
        declaration = statement.declarations[0] if len(statement.declarations) == 1 else None
        if declaration is None:
            # var (a, b) = ...
            return self._parse_multiple_variable_definition(statement, node, scope)

        local_var = LocalVariable()
        local_var.set_function(self._function)
        local_var.set_offset(statement.src, self._function.compilation_unit)

        local_var_parser = LocalVariableSolc(local_var, declaration, statement.initial_value)
        self._add_local_variable(local_var_parser)

        new_node = self._new_node(NodeType.VARIABLE, statement.src, scope)
        new_node.underlying_node.add_variable_declaration(local_var)
        link_underlying_nodes(node, new_node)
        return new_node

    def _parse_multiple_variable_definition(
        self, statement: n.VariableDeclarationStatement, node: NodeSolc, scope: Scope | Function
    ) -> NodeSolc:
        init = statement.initial_value
        if init is None:
            raise ParsingError(f"Declaration of several variables without value at {statement.src}")
        if isinstance(init, n.TupleExpression) and len(init.components) == len(
            statement.declarations
        ):
            return self._parse_tuple_values_definition(statement, init, node, scope)
        return self._parse_tuple_definition(statement, init, node, scope)

    def _parse_tuple_values_definition(
        self,
        statement: n.VariableDeclarationStatement,
        init: n.TupleExpression,
        node: NodeSolc,
        scope: Scope | Function,
    ) -> NodeSolc:
        """var (a, b) = (1, 2) is split into one declaration per variable"""
        new_node = node
        for declaration, value in zip(statement.declarations, init.components, strict=True):
            if declaration is None:
                continue
            new_statement = n.VariableDeclarationStatement(
                src=declaration.src, declarations=[declaration], initial_value=value
            )
            new_node = self._parse_variable_definition(new_statement, new_node, scope)
        return new_node

    def _parse_tuple_definition(
        self,
        statement: n.VariableDeclarationStatement,
        init: n.Expression,
        node: NodeSolc,
        scope: Scope | Function,
    ) -> NodeSolc:
        """var (a, b) = f() is split into declarations without value,
        followed by an assignment of the tuple"""
        declarations = statement.declarations
        new_node = node
        for index, declaration in enumerate(declarations):
            if declaration is not None:
                new_node = self._parse_variable_definition_init_tuple(
                    declaration, index, new_node, scope
                )
        assignment = n.Assignment(
            src=statement.src,
            type_string="tuple()",
            operator="=",
            left_hand_side=n.TupleExpression(
                src=statement.src,
                components=[None if d is None else _reference_to(d) for d in declarations],
            ),
            right_hand_side=init,
        )
        assignment_node = self._new_node(NodeType.EXPRESSION, statement.src, scope)
        assignment_node.add_unparsed_expression(assignment)
        link_underlying_nodes(new_node, assignment_node)
        return assignment_node

    def _parse_variable_definition_init_tuple(
        self,
        declaration: n.VariableDeclaration,
        index: int,
        node: NodeSolc,
        scope: Scope | Function,
    ) -> NodeSolc:
        local_var_parser = self._add_param_init_tuple(declaration, index)

        new_node = self._new_node(NodeType.VARIABLE, declaration.src, scope)
        new_node.underlying_node.add_variable_declaration(local_var_parser.underlying_variable)
        link_underlying_nodes(node, new_node)
        return new_node

    def _parse_inline_assembly(
        self, statement: n.InlineAssembly, node: NodeSolc, scope: Scope | Function
    ) -> NodeSolc:
        # Added with solc 0.6 - the yul code is an AST; before, parsed from the source text
        yul = statement.yul
        if yul is None and statement.operations is not None:
            yul = self._legacy_yul(statement.src)
        if yul is not None and not self.compilation_unit.core.skip_assembly:
            yul_object = self._new_yul_block(statement.src, scope, statement.external_references)
            entrypoint = yul_object.entrypoint
            exitpoint = yul_object.convert(yul)

            # technically, entrypoint and exitpoint are YulNodes and we should be returning a NodeSolc here
            # but they both expose an underlying_node so oh well
            link_underlying_nodes(node, entrypoint)
            end_assembly = self._new_node(NodeType.ENDASSEMBLY, statement.src, scope)
            link_underlying_nodes(exitpoint, end_assembly)
            yul_object.end_halting_paths()
            return end_assembly

        asm_node = self._new_node(NodeType.ASSEMBLY, statement.src, scope)
        # Added with solc 0.4.12
        if statement.operations is not None:
            asm_node.underlying_node.add_inline_asm(statement.operations)
        link_underlying_nodes(node, asm_node)
        end_assembly = self._new_node(NodeType.ENDASSEMBLY, statement.src, scope)
        link_underlying_nodes(asm_node, end_assembly)
        return end_assembly

    def _legacy_yul(self, src: str) -> YulAst | None:
        """The Yul AST of the inline assembly at src, from its source text (solc < 0.6); None
        if it is in instructional style or its source is not available."""
        source = _convert_source_mapping(src, self.compilation_unit)
        code = self.compilation_unit.core.source_code.get(source.filename.absolute)
        if code is None:
            return None
        return parse_assembly(code.encode("utf-8"), src)

    def _parse_simple_statement(
        self, statement: n.Statement, node: NodeSolc, scope: Scope | Function
    ) -> NodeSolc:
        """
        Statements that become a single node.
        The successors of Continue / Break are fixed at the end of their loop, the ones of
        Return / Throw / reverts in _remove_incorrect_edges
        """
        node_type = _JUMP_NODE_TYPES.get(type(statement))
        expression: n.Expression | None = None
        if node_type is None:
            node_type, expression = _expression_statement(statement)
        new_node = self._new_node(node_type, statement.src, scope)
        if expression is not None:
            new_node.add_unparsed_expression(expression)
        link_underlying_nodes(node, new_node)
        if node_type in (NodeType.BREAK, NodeType.CONTINUE):
            if not self._loop_jumps:
                raise ParsingError(f"{node_type} outside of a loop in {self._function}")
            self._loop_jumps[-1].append(new_node)
        if _always_reverts(statement):
            self._reverting_nodes.add(new_node.underlying_node)
        return new_node

    def _parse_statement(
        self, statement: n.Statement, node: NodeSolc, scope: Scope | Function
    ) -> NodeSolc:
        """

        Return:
            node
        """
        # Statement = IfStatement | WhileStatement | ForStatement | Block | InlineAssemblyStatement |
        #            ( DoWhileStatement | PlaceholderStatement | Continue | Break | Return |
        #                          Throw | EmitStatement | SimpleStatement ) ';'
        # SimpleStatement = VariableDefinition | ExpressionStatement
        match statement:
            case n.IfStatement():
                new_node = self._parse_if(statement, node, scope)
            case n.WhileStatement():
                new_node = self._parse_while(statement, node, scope)
            case n.ForStatement():
                new_node = self._parse_for(statement, node, scope)
            case n.DoWhileStatement():
                new_node = self._parse_dowhile(statement, node, scope)
            case n.Block():
                new_node = self._parse_block(statement, node, scope)
            case n.UncheckedBlock():
                new_node = self._parse_unchecked_block(statement, node, scope)
            case n.InlineAssembly():
                new_node = self._parse_inline_assembly(statement, node, scope)
            case n.VariableDeclarationStatement():
                new_node = self._parse_variable_definition(statement, node, scope)
            case n.TryStatement():
                new_node = self._parse_try_catch(statement, node, scope)
            case _:
                new_node = self._parse_simple_statement(statement, node, scope)
        return new_node

    def _parse_block(self, block: n.Block, node: NodeSolc, scope: Scope | Function) -> NodeSolc:
        """
        Return:
            Node
        """
        new_scope = Scope(scope.is_checked, False, scope)
        for statement in block.statements:
            node = self._parse_statement(statement, node, new_scope)
        return node

    def _parse_unchecked_block(
        self, block: n.UncheckedBlock, node: NodeSolc, scope: Scope | Function
    ) -> NodeSolc:
        """
        Return:
            Node
        """
        new_scope = Scope(False, False, scope)

        for statement in block.statements:
            node = self._parse_statement(statement, node, new_scope)
        return node

    def _update_reachability(self, node: Node) -> None:
        worklist = [node]
        while worklist:
            current = worklist.pop()
            # fix point
            if not current.is_reachable:
                current.set_is_reachable(True)
                worklist.extend(current.sons)

    def _parse_cfg(self, cfg: n.Block) -> None:
        node = self._new_node(NodeType.ENTRYPOINT, cfg.src, self.underlying_function)
        self._function.entry_point = node.underlying_node

        if not cfg.statements:
            self._function.is_empty = True
        else:
            self._function.is_empty = False
            self._parse_block(cfg, node, self.underlying_function)
            self._remove_incorrect_edges()
            self._remove_alone_endif()

    # endregion
    ###################################################################################
    ###################################################################################
    # region Params, Returns, Modifiers
    ###################################################################################
    ###################################################################################

    def _add_param(
        self, param: n.VariableDeclaration, initialized: bool = False
    ) -> LocalVariableSolc:
        local_var = LocalVariable()
        local_var.set_function(self._function)
        local_var.set_offset(param.src, self._function.compilation_unit)

        local_var_parser = LocalVariableSolc(local_var, param)

        local_var_parser.analyze(self)

        if initialized:
            local_var.initialized = True

        # Before solc 0.5, a reference type parameter without a location is in memory
        # (https://docs.soliditylang.org/en/v0.4.24/types.html#data-location). A value type
        # has no location.
        if local_var.location is DataLocation.DEFAULT and is_reference_type(local_var.type):
            local_var.set_location(DataLocation.MEMORY)

        self._add_local_variable(local_var_parser)
        return local_var_parser

    def _add_param_init_tuple(
        self, declaration: n.VariableDeclaration, index: int
    ) -> LocalVariableInitFromTupleSolc:
        local_var = LocalVariableInitFromTuple()
        local_var.set_function(self._function)
        local_var.set_offset(declaration.src, self._function.compilation_unit)

        local_var_parser = LocalVariableInitFromTupleSolc(local_var, declaration, index)

        self._add_local_variable(local_var_parser)
        return local_var_parser

    def _parse_params(self, params: n.ParameterList) -> None:
        self._function.parameters_src().set_offset(params.src, self._function.compilation_unit)

        for param in params.parameters:
            local_var = self._add_param(param)
            self._function.add_parameters(local_var.underlying_variable)

    def _parse_returns(self, returns: n.ParameterList) -> None:
        self._function.returns_src().set_offset(returns.src, self._function.compilation_unit)

        self._returnsNotParsed = returns.parameters

        for ret in self._returnsNotParsed:
            local_var = self._add_param(ret)
            self._function.add_return(local_var.underlying_variable)

    def _modifier_statements(
        self,
        modifier: n.ModifierInvocation,
        called: _CalledT,
        previous_statements: list[ModifierStatements[_CalledT]],
    ) -> ModifierStatements[_CalledT]:
        """Insert the node of a modifier or base constructor call after the previous ones"""
        node_parser = self._new_node(NodeType.EXPRESSION, modifier.src, self.underlying_function)
        node_parser.add_unparsed_expression(modifier)
        # The latest entry point is the entry point, or the latest modifier/constructor call
        if previous_statements:
            latest_entry_point = previous_statements[-1].nodes[-1]
        else:
            latest_entry_point = self._function.entry_point
        assert latest_entry_point is not None
        insert_node(latest_entry_point, node_parser.underlying_node)
        return ModifierStatements(
            modifier=called,
            entry_point=latest_entry_point,
            nodes=[latest_entry_point, node_parser.underlying_node],
            in_inheritance_list=modifier.in_inheritance_list,
        )

    def _parse_modifier(self, modifier: n.ModifierInvocation) -> None:
        m = parse_modifier_invocation(modifier, self)

        # Do not parse modifier nodes for interfaces
        if not self._function.is_implemented:
            return

        # What the invocation names: a modifier or a base contract. Its arguments can name
        # other contracts (`m(Lib.f())`), which are not base constructor calls
        called = m.called
        values = [called.value] if isinstance(called, Identifier) else []
        for value in values:
            if isinstance(value, Modifier):
                self._function.add_modifier(
                    self._modifier_statements(modifier, value, self._function.modifiers_statements)
                )
            elif isinstance(value, Contract):
                previous = self._function.explicit_base_constructor_calls_statements
                self._function.add_explicit_base_constructor_calls_statements(
                    self._modifier_statements(modifier, value, previous)
                )

    def _fix_implicit_return(self, return_params: n.ParameterList) -> None:
        """
        Creates an artificial return node iff a function has a named return variable declared in its signature.
        Finds all leaf nodes in the CFG which are not return nodes, and links them to the artificial return node.
        """
        does_not_have_return_params = len(self.underlying_function.returns) == 0
        does_not_have_named_returns = all(
            ret.name == "" for ret in self.underlying_function.returns
        )
        not_implemented = not self._function.is_implemented

        if does_not_have_return_params or does_not_have_named_returns or not_implemented:
            return

        return_node = self._new_node(NodeType.RETURN, return_params.src, self.underlying_function)
        for node, node_solc in self._node_to_nodesolc.items():
            if len(node.sons) == 0 and not self._ends_path(node):
                link_underlying_nodes(node_solc, return_node)

        for _, yul_block in self._node_to_yulobject.items():
            halts = {halt.underlying_node for halt in yul_block.halts}
            for yul_node in yul_block.nodes:
                node = yul_node.underlying_node
                if len(node.sons) == 0 and node.type not in [NodeType.RETURN, NodeType.THROW]:
                    if node not in halts:
                        link_underlying_nodes(yul_node, return_node)

        return_node.add_unparsed_expression(self._implicit_return_value(return_params))
        return_node.analyze_expressions(self)

    def _implicit_return_value(self, return_params: n.ParameterList) -> n.Expression:
        """The named return variables, returned at the end of the function"""

        def reference(name: str | None) -> n.Identifier:
            declaration = next(ret for ret in self._returnsNotParsed if ret.name == name)
            return _reference_to(declaration)

        returns = self.underlying_function.returns
        if len(returns) == 1:
            return reference(returns[0].name)
        # For each named return variable, we add an identifier to the tuple.
        components: list[n.Expression | None] = [
            reference(ret.name) for ret in returns if ret.name != ""
        ]
        type_strings = [str(c.type_string) for c in components if c is not None]
        return n.TupleExpression(
            src=return_params.src,
            components=components,
            type_string="tuple(" + ",".join(type_strings) + ")",
        )

    # endregion
    ###################################################################################
    ###################################################################################
    # region Edges
    ###################################################################################
    ###################################################################################

    def _ends_path(self, node: Node) -> bool:
        return node.type in (NodeType.RETURN, NodeType.THROW) or node in self._reverting_nodes

    def _remove_incorrect_edges(self) -> None:
        for node in self._node_to_nodesolc:
            if self._ends_path(node):
                for son in node.sons:
                    son.remove_father(node)
                node.set_sons([])

        # A for loop without condition only exits through a break, linked at the end of the loop
        for node in self._node_to_nodesolc:
            if node.type in [NodeType.STARTLOOP]:
                # can we prune? only if after pruning, we have at least one son that isn't itself
                if (
                    len([son for son in node.sons if son.type != NodeType.ENDLOOP and son != node])
                    == 0
                ):
                    continue

                new_sons = []
                for son in node.sons:
                    if son.type != NodeType.ENDLOOP:
                        new_sons.append(son)
                        continue
                    son.remove_father(node)
                node.set_sons(new_sons)

    def _remove_alone_endif(self) -> None:
        """
        Can occur on:
        if(..){
            return
        }
        else{
            return
        }

        Iterate until a fix point to remove the ENDIF node
        creates on the following pattern
        if(){
            return
        }
        else if(){
            return
        }
        """
        prev_nodes = []
        while set(prev_nodes) != set(self._node_to_nodesolc.keys()):
            prev_nodes = self._node_to_nodesolc.keys()
            to_remove: list[Node] = []
            for node in self._node_to_nodesolc:
                if node.type in (NodeType.ENDIF, NodeType.ENDTRY) and not node.fathers:
                    for son in node.sons:
                        son.remove_father(node)
                    node.set_sons([])
                    to_remove.append(node)
            self._function.nodes = [n for n in self._function.nodes if n not in to_remove]
            for remove in to_remove:
                if remove in self._node_to_nodesolc:
                    del self._node_to_nodesolc[remove]

    # endregion
