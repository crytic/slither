import logging
from typing import TYPE_CHECKING, Optional, TypeVar, Union

from slither.core.cfg.node import Node, NodeType, ShortCircuitGroup, insert_node, link_nodes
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
from slither.core.expressions import AssignmentOperation, AssignmentOperationType, Identifier
from slither.core.expressions.expression import Expression
from slither.core.source_mapping.source_mapping import Source
from slither.core.variables.local_variable import LocalVariable
from slither.core.variables.local_variable_init_from_tuple import LocalVariableInitFromTuple
from slither.solc_parsing.ast import nodes as n
from slither.solc_parsing.cfg.node import NodeSolc
from slither.solc_parsing.declarations.ternary_operands import (
    location_of,
    operands_before_ternary,
    replace_operand,
)
from slither.solc_parsing.declarations.caller_context import CallerContextExpression
from slither.solc_parsing.resolution.binding import bind
from slither.solc_parsing.exceptions import ParsingError
from slither.solc_parsing.expressions.expression_parsing import parse_modifier_invocation
from slither.solc_parsing.variables.local_variable import LocalVariableSolc
from slither.solc_parsing.variables.local_variable_init_from_tuple import (
    LocalVariableInitFromTupleSolc,
)
from slither.solc_parsing.yul.parse_yul import YulBlock, YulNode
from slither.core.expressions.literal import Literal
from slither.core.expressions.tuple_expression import TupleExpression
from slither.utils.expression_manipulations import (
    SplitTernaryExpression,
    fold_short_circuit_constants,
)
from slither.visitors.expression.export_values import ExportValues
from slither.visitors.expression.has_conditional import HasConditional

if TYPE_CHECKING:
    from slither.core.compilation_unit import SlitherCompilationUnit
    from slither.solc_parsing.declarations.contract import ContractSolc
    from slither.solc_parsing.slither_compilation_unit_solc import SlitherCompilationUnitSolc


LOGGER = logging.getLogger("FunctionSolc")

# What a modifier invocation calls: a modifier, or a base constructor (its contract)
_CalledT = TypeVar("_CalledT", Contract, Function)


def link_underlying_nodes(node1: NodeSolc | YulNode, node2: NodeSolc | YulNode) -> None:
    link_nodes(node1.underlying_node, node2.underlying_node)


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
        slither_parser: "SlitherCompilationUnitSolc",
    ) -> None:
        self._slither_parser: SlitherCompilationUnitSolc = slither_parser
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
        # Where a continue jumps, for each loop header that _find_if_loop returns
        self._continue_targets: dict[Node, Node] = {}
        self._node_to_yulobject: dict[Node, YulBlock] = {}

        self._local_variables_parser: list[LocalVariableSolc | LocalVariableInitFromTupleSolc] = []

        if function_data.documentation is not None:
            function.has_documentation = True

    @property
    def underlying_function(self) -> Function:
        return self._function

    @property
    def contract_parser(self) -> Optional["ContractSolc"]:
        return self._contract_parser

    @property
    def slither_parser(self) -> "SlitherCompilationUnitSolc":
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
        self._function.visibility = data.visibility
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

    def _add_overrides(self, base_functions: list[int]) -> None:
        function = self._function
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
        data = self._functionNotParsed
        if isinstance(data, n.FunctionDefinition):
            self._add_overrides(data.base_functions)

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

        self._rewrite_ternary_as_if_else()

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
        yul_object = YulBlock(
            contract,
            node,
            [self._function.name, f"asm_{len(self._node_to_yulobject)}"],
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
        statement = self._parse_statement(while_statement.body, node_condition, body_scope)

        node_endWhile = self._new_node(NodeType.ENDLOOP, while_statement.src, scope)

        link_underlying_nodes(node, node_startWhile)
        link_underlying_nodes(node_startWhile, node_condition)
        link_underlying_nodes(statement, node_condition)
        link_underlying_nodes(node_condition, node_endWhile)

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
        node_body = self._parse_statement(statement.body, node_beforeBody, body_scope)

        if post is not None:
            node_loopexpression = self._parse_statement(post, node_body, last_scope)
            link_underlying_nodes(node_loopexpression, node_beforeBody)
            # A continue runs the loop expression, then the condition
            self._continue_targets[node_beforeBody.underlying_node] = (
                node_loopexpression.underlying_node
            )
        else:
            link_underlying_nodes(node_body, node_beforeBody)

        if node_condition:
            link_underlying_nodes(node_condition, node_endLoop)
        else:
            link_underlying_nodes(
                node_startLoop, node_endLoop
            )  # this is an infinite loop but we can't break our cfg

        return node_endLoop

    def _parse_dowhile(
        self, do_while_statement: n.DoWhileStatement, node: NodeSolc, scope: Scope | Function
    ) -> NodeSolc:
        node_startDoWhile = self._new_node(NodeType.STARTLOOP, do_while_statement.src, scope)
        condition_scope = Scope(scope.is_checked, False, scope)

        condition = do_while_statement.condition
        node_condition = self._new_node(NodeType.IFLOOP, condition.src, condition_scope)
        node_condition.add_unparsed_expression(condition)
        statement = self._parse_statement(do_while_statement.body, node_condition, condition_scope)

        body_scope = Scope(scope.is_checked, False, condition_scope)
        node_endDoWhile = self._new_node(NodeType.ENDLOOP, do_while_statement.src, body_scope)

        link_underlying_nodes(node, node_startDoWhile)
        # The body is entered from the start: a continue found from there goes to the condition
        self._continue_targets[node_startDoWhile.underlying_node] = node_condition.underlying_node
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
        self._function.contains_assembly = True
        # Added with solc 0.6 - the yul code is an AST
        if statement.yul is not None and not self.compilation_unit.core.skip_assembly:
            yul_object = self._new_yul_block(statement.src, scope, statement.external_references)
            entrypoint = yul_object.entrypoint
            exitpoint = yul_object.convert(statement.yul)

            # technically, entrypoint and exitpoint are YulNodes and we should be returning a NodeSolc here
            # but they both expose an underlying_node so oh well
            link_underlying_nodes(node, entrypoint)
            end_assembly = self._new_node(NodeType.ENDASSEMBLY, statement.src, scope)
            link_underlying_nodes(exitpoint, end_assembly)
            return end_assembly

        asm_node = self._new_node(NodeType.ASSEMBLY, statement.src, scope)
        # Added with solc 0.4.12
        if statement.operations is not None:
            asm_node.underlying_node.add_inline_asm(statement.operations)
        link_underlying_nodes(node, asm_node)
        end_assembly = self._new_node(NodeType.ENDASSEMBLY, statement.src, scope)
        link_underlying_nodes(asm_node, end_assembly)
        return end_assembly

    def _parse_simple_statement(
        self, statement: n.Statement, node: NodeSolc, scope: Scope | Function
    ) -> NodeSolc:
        """
        Statements that become a single node.
        The successors of Continue / Break / Return / Throw are fixed later
        """
        node_type = _JUMP_NODE_TYPES.get(type(statement))
        expression: n.Expression | None = None
        if node_type is None:
            node_type, expression = _expression_statement(statement)
        new_node = self._new_node(node_type, statement.src, scope)
        if expression is not None:
            new_node.add_unparsed_expression(expression)
        link_underlying_nodes(node, new_node)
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
    # region Loops
    ###################################################################################
    ###################################################################################

    def _find_end_loop(self, node: Node, visited: list[Node], counter: int) -> Node | None:
        # counter allows to explore nested loop
        if node in visited:
            return None

        if node.type == NodeType.ENDLOOP:
            if counter == 0:
                return node
            counter -= 1

        # nested loop
        if node.type == NodeType.STARTLOOP:
            counter += 1

        visited = visited + [node]
        for son in node.sons:
            ret = self._find_end_loop(son, visited, counter)
            if ret:
                return ret

        return None

    def _find_if_loop(self, node: Node, visited: list[Node], skip_if_loop: int) -> Node | None:
        if node in visited:
            return None

        # If skip_if_loop is not 0 it means we are in a nested situation
        # and we have to skip the closer n loop headers.
        # The loop header maps to the target of a continue: the loop expression of a for loop
        if node.type == NodeType.IFLOOP:
            if skip_if_loop == 0:
                return self._continue_targets.get(node, node)

        # skip_if_loop works as explained above.
        # This handle when a for loop doesn't have a condition
        # e.g. for (;;) {}
        # and decrement skip_if_loop since we are out of the nested loop
        if node.type == NodeType.STARTLOOP:
            if skip_if_loop == 0:
                return self._continue_targets.get(node, node)
            skip_if_loop -= 1

        # If we find an ENDLOOP means we are in a nested loop
        # we increment skip_if_loop counter
        if node.type == NodeType.ENDLOOP:
            skip_if_loop += 1

        visited = visited + [node]
        for father in node.fathers:
            ret = self._find_if_loop(father, visited, skip_if_loop)
            if ret:
                return ret

        return None

    def _fix_break_node(self, node: Node) -> None:
        end_node = self._find_end_loop(node, [], 0)

        if not end_node:
            # If there is not end condition on the loop
            # The exploration will reach a STARTLOOP before reaching the endloop
            # We start with -1 as counter to catch this corner case
            end_node = self._find_end_loop(node, [], -1)
            if not end_node:
                raise ParsingError(f"Break in no-loop context {node.function}")

        for son in node.sons:
            son.remove_father(node)
        node.set_sons([end_node])
        end_node.add_father(node)

    def _fix_continue_node(self, node: Node) -> None:
        if_loop_node = self._find_if_loop(node, [], 0)

        if not if_loop_node:
            raise ParsingError(f"Continue in no-loop context {node.node_id}")

        for son in node.sons:
            son.remove_father(node)
        node.set_sons([if_loop_node])
        if_loop_node.add_father(node)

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

        # see https://solidity.readthedocs.io/en/v0.4.24/types.html?highlight=storage%20location#data-location
        if local_var.location == "default":
            local_var.set_location("memory")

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

        for value in ExportValues(m).result():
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
            if len(node.sons) == 0 and node.type not in [NodeType.RETURN, NodeType.THROW]:
                link_underlying_nodes(node_solc, return_node)

        for _, yul_block in self._node_to_yulobject.items():
            for yul_node in yul_block.nodes:
                node = yul_node.underlying_node
                if len(node.sons) == 0 and node.type not in [NodeType.RETURN, NodeType.THROW]:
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

    def _remove_incorrect_edges(self):
        for node in self._node_to_nodesolc:
            if node.type in [NodeType.RETURN, NodeType.THROW]:
                for son in node.sons:
                    son.remove_father(node)
                node.set_sons([])
            if node.type in [NodeType.BREAK]:
                self._fix_break_node(node)
            if node.type in [NodeType.CONTINUE]:
                self._fix_continue_node(node)

        # this step needs to happen after all of the break statements are fixed
        # really, we should be passing some sort of context down so the break statement doesn't
        # need to be fixed out-of-band in the first place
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
    ###################################################################################
    ###################################################################################
    # region Ternary
    ###################################################################################
    ###################################################################################

    def _rewrite_ternary_as_if_else(self) -> bool:
        ternary_found = True
        updated = False
        while ternary_found:
            ternary_found = False
            for node in self._node_to_nodesolc:
                expression = node.expression
                if expression is not None and HasConditional(expression).result():
                    self._compute_operands_before_ternary(node, expression)
                    st = SplitTernaryExpression(expression)
                    condition = st.condition
                    if not condition:
                        raise ParsingError(
                            f"Incorrect ternary conversion {node.expression} {node.source_mapping}"
                        )
                    true_expr = fold_short_circuit_constants(st.true_expression)
                    false_expr = fold_short_circuit_constants(st.false_expression)
                    before = set(self._node_to_nodesolc)
                    group, sons = self._short_circuit_group(node, st.short_circuit)
                    self._split_ternary_node(node, condition, true_expr, false_expr)
                    for new_node in set(self._node_to_nodesolc) - before:
                        new_node.short_circuit_group = group
                    if group is not None:
                        group.offset = sons - ShortCircuitGroup.exits(group, self._function.nodes)
                    ternary_found = True
                    updated = True
                    break
        return updated

    def _short_circuit_group(
        self, node: Node, short_circuit: bool
    ) -> tuple[ShortCircuitGroup | None, int]:
        """The group of the nodes a split of node creates, and the number of successors of
        the source node. A conditional written in the source makes its own decisions: only a
        short-circuit split, or a split of a node already lowered from one, is grouped."""
        group = node.short_circuit_group
        if group is not None:
            return group, group.sons(self._function.nodes)
        if short_circuit:
            return ShortCircuitGroup(), len(node.sons)
        return None, 0

    def _compute_operands_before_ternary(self, node: Node, expression: Expression) -> None:
        """Compute into variables, in nodes before `node`, the operands that solc evaluates
        before the ternary that is split (see ternary_operands)."""
        if node.type in (NodeType.IFLOOP, NodeType.TRY) or self._in_call_statement(node):
            # A loop condition runs on every iteration, and these nodes keep their place in a
            # modifier or base constructor call
            return
        legacy = self._function.compilation_unit.legacy_codegen
        hoisted = operands_before_ternary(expression, legacy)
        if not hoisted:
            return
        node_solc = self._node_to_nodesolc[node]
        source = node.source_mapping
        assert source is not None
        previous: NodeSolc | None = None
        for parent, operand in hoisted:
            variable = self._ternary_operand_variable(operand)
            reference = Identifier(variable)
            reference.set_offset(operand.source_mapping or source, self._function.compilation_unit)
            reference.type_string = operand.type_string
            replace_operand(parent, operand, reference)
            assignment = AssignmentOperation(
                Identifier(variable), operand, AssignmentOperationType.ASSIGN, None
            )
            assignment.set_offset(operand.source_mapping or source, self._function.compilation_unit)
            computed = self._new_node(NodeType.EXPRESSION, source, node.scope)
            computed.underlying_node.add_expression(assignment)
            computed.analyze_expressions(self)
            if previous is None:
                self._redirect_fathers(node, computed.underlying_node)
            else:
                link_underlying_nodes(previous, computed)
            previous = computed
        assert previous is not None
        node.set_fathers([])
        link_underlying_nodes(previous, node_solc)

    def _in_call_statement(self, node: Node) -> bool:
        statements = [
            *self._function.modifiers_statements,
            *self._function.explicit_base_constructor_calls_statements,
        ]
        return any(node in statement.nodes for statement in statements)

    def _ternary_operand_variable(self, operand: Expression) -> LocalVariable:
        """A variable holding an operand computed before a ternary; it is typed by the IR."""
        names = {variable.name for variable in self._function.variables}
        index = 0
        while f"ternary_operand_{index}" in names:
            index += 1
        name = f"ternary_operand_{index}"
        variable = LocalVariable()
        variable.name = name
        variable.set_function(self._function)
        variable.set_location(location_of(operand.type_string))
        if operand.source_mapping is not None:
            variable.set_offset(operand.source_mapping, self._function.compilation_unit)
        self._function.variables_as_dict[name] = variable
        return variable

    def _split_ternary_node(
        self,
        node: Node,
        condition: Expression,
        true_expr: Expression,
        false_expr: Expression,
    ) -> None:
        if node.type is NodeType.TRY:
            self._split_ternary_try_node(node, condition, true_expr, false_expr)
            return
        if node.type in (NodeType.IF, NodeType.IFLOOP):
            self._split_ternary_branching_node(node, condition, true_expr, false_expr)
            return
        self._split_ternary_expression_node(node, condition, true_expr, false_expr)

    def _new_ternary_condition(self, node: Node, condition: Expression) -> NodeSolc:
        """The IF node evaluating the condition of a ternary found in node"""
        source = node.source_mapping
        if source is None:
            raise ParsingError(f"Ternary without source mapping {node.expression}")
        condition_node = self._new_node(NodeType.IF, source, node.scope)
        condition_node.underlying_node.add_expression(condition)
        condition_node.analyze_expressions(self)
        return condition_node

    def _new_ternary_branch(self, node: Node, expression: Expression) -> NodeSolc:
        """A branch of the expression node split on a ternary: a return node for a return"""
        source = node.source_mapping
        assert source is not None
        branch = self._new_node(NodeType.EXPRESSION, source, node.scope)
        if node.type is NodeType.VARIABLE:
            assert isinstance(expression, AssignmentOperation)
        elif node.type is NodeType.RETURN:
            branch.underlying_node.type = NodeType.RETURN
        branch.underlying_node.add_expression(expression)
        branch.analyze_expressions(self)
        return branch

    @staticmethod
    def _redirect_fathers(node: Node, new_node: Node) -> None:
        for father in node.fathers:
            father.replace_son(node, new_node)
            new_node.add_father(father)

    def _delete_node(self, node: Node) -> None:
        self._function.nodes = [n for n in self._function.nodes if n.node_id != node.node_id]
        del self._node_to_nodesolc[node]

    def _split_ternary_expression_node(
        self,
        node: Node,
        condition: Expression,
        true_expr: Expression,
        false_expr: Expression,
    ) -> None:
        condition_node = self._new_ternary_condition(node, condition)
        if node.type is NodeType.VARIABLE:
            variable_declaration = node.variable_declaration
            assert variable_declaration is not None
            condition_node.underlying_node.add_variable_declaration(variable_declaration)

        branches = [self._new_ternary_branch(node, e) for e in (true_expr, false_expr)]
        source = node.source_mapping
        assert source is not None
        endif_node = self._new_node(NodeType.ENDIF, source, node.scope)

        self._redirect_fathers(node, condition_node.underlying_node)

        for son in node.sons:
            son.remove_father(node)
            son.add_father(endif_node.underlying_node)
            endif_node.underlying_node.add_son(son)

        for branch in branches:
            link_underlying_nodes(condition_node, branch)
        for branch in branches:
            if branch.underlying_node.type is not NodeType.RETURN:
                link_underlying_nodes(branch, endif_node)

        self._replace_in_call_statements(
            node,
            [
                condition_node.underlying_node,
                *(branch.underlying_node for branch in branches),
                endif_node.underlying_node,
            ],
        )
        self._delete_node(node)

    def _replace_in_call_statements(self, node: Node, replacement: list[Node]) -> None:
        """Keep the modifier and base constructor calls on the nodes that replace a split node.

        The last node of the replacement ends the call, so it is the entry point of the next one.
        """
        function = self._function
        for statement in [
            *function.modifiers_statements,
            *function.explicit_base_constructor_calls_statements,
        ]:
            if statement.entry_point is node:
                statement.entry_point = replacement[-1]
            first, *rest = statement.nodes
            if first is node:
                first = replacement[-1]
            rest = [m for r in rest for m in (replacement if r is node else [r])]
            statement.nodes = [first, *rest]

    def _split_ternary_branching_node(
        self,
        node: Node,
        condition: Expression,
        true_expr: Expression,
        false_expr: Expression,
    ) -> None:
        """`if (c ? a : b)` becomes `if (c) { if (a) } else { if (b) }`.

        Both inner branching nodes keep the successors of the original node, so the
        branch taken still depends on the value of the whole condition. A Boolean literal
        branch (`a && f()` is `a ? f() : false`) jumps to the successor it selects.
        """
        condition_node = self._new_ternary_condition(node, condition)
        condition_underlying = condition_node.underlying_node
        source = node.source_mapping
        assert source is not None
        sons = node.sons
        for son in sons:
            son.remove_father(node)

        for expression in (true_expr, false_expr):
            value = _boolean_literal(expression)
            if value is not None and len(sons) == 2:
                target = sons[0] if value else sons[1]
                condition_underlying.add_son(target)
                target.add_father(condition_underlying)
                continue
            branch = self._new_node(node.type, source, node.scope)
            branch.underlying_node.add_expression(expression)
            branch.analyze_expressions(self)
            link_underlying_nodes(condition_node, branch)
            for son in sons:
                son.add_father(branch.underlying_node)
                branch.underlying_node.add_son(son)

        self._redirect_fathers(node, condition_underlying)
        self._delete_node(node)

    def _split_ternary_try_node(
        self,
        node: Node,
        condition: Expression,
        true_expr: Expression,
        false_expr: Expression,
    ) -> None:
        """
        A conditional expression in the try call is evaluated before the call, so each branch
        gets its own TRY node and success clause entry, both TRY nodes reaching the catch clauses:

            IF -> TRY(true_expr)  -> CATCH_NORMAL -+-> ENDIF -> success block
               -> TRY(false_expr) -> CATCH_NORMAL -+
            (both TRY nodes) -> CATCH_ERROR clauses
        """
        success = node.son_try_success
        if success is None or success.try_catch_clause is None:
            raise ParsingError(f"Try without success clause {node.source_mapping}")

        condition_node = self._new_ternary_condition(node, condition)
        self._redirect_fathers(node, condition_node.underlying_node)

        catches = node.sons_try_catch
        for son in node.sons:
            son.remove_father(node)

        for expression in (true_expr, false_expr):
            try_node = self._new_try_branch(node, expression, condition_node, success)
            for catch in catches:
                link_nodes(try_node, catch)

        # The original success clause entry now joins the two branches
        success.type = NodeType.ENDIF
        success.set_try_catch_clause(None)

        self._delete_node(node)

    def _new_try_branch(
        self, node: Node, expression: Expression, condition_node: NodeSolc, success: Node
    ) -> Node:
        """A copy of the TRY node calling expression, with its own entry to the success clause"""
        source = node.source_mapping
        success_source = success.source_mapping
        assert source is not None and success_source is not None
        try_node = self._new_node(NodeType.TRY, source, node.scope)
        try_node.underlying_node.add_expression(expression)
        try_node.analyze_expressions(self)
        link_underlying_nodes(condition_node, try_node)

        branch_success = self._new_node(NodeType.CATCH_NORMAL, success_source, success.scope)
        branch_success.underlying_node.set_try_catch_clause(success.try_catch_clause)
        link_underlying_nodes(try_node, branch_success)
        link_nodes(branch_success.underlying_node, success)
        return try_node.underlying_node

    # endregion


def _boolean_literal(expression: Expression) -> bool | None:
    """The value of a Boolean literal (possibly parenthesized), None for other expressions"""
    while isinstance(expression, TupleExpression) and len(expression.expressions) == 1:
        inner = expression.expressions[0]
        if inner is None:
            return None
        expression = inner
    if isinstance(expression, Literal) and str(expression.type) == "bool":
        return str(expression.value) == "true"
    return None
