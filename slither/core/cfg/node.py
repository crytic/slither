"""
Node module
"""

import builtins
import warnings
from collections.abc import Iterable, Mapping
from enum import Enum
from types import MappingProxyType
from typing import Any, Optional, Union, TYPE_CHECKING

from slither.all_exceptions import SlitherException
from slither.core.declarations import Contract, Function
from slither.core.cfg.try_catch import TryCatchClause
from slither.core.declarations.solidity_variables import (
    SolidityVariable,
    SolidityFunction,
)
from slither.core.expressions.call_expression import CallExpression
from slither.core.expressions.expression import Expression
from slither.core.solidity_types import ElementaryType
from slither.core.source_mapping.source_mapping import SourceMapping
from slither.core.variables.local_variable import LocalVariable
from slither.core.variables.state_variable import StateVariable
from slither.core.variables.variable import Variable
from slither.slithir.convert import convert_expression
from slither.utils.deprecation import warn_deprecated
from slither.slithir.operations import (
    Delete,
    HighLevelCall,
    Index,
    InternalCall,
    Length,
    LibraryCall,
    LowLevelCall,
    Member,
    SolidityCall,
    Return,
    Operation,
)
from slither.slithir.utils.ssa_form import pointer_targets
from slither.slithir.utils.try_catch import try_clause_irs
from slither.slithir.utils.utils import RVALUE
from slither.slithir.variables import (
    Constant,
    LocalIRVariable,
    ReferenceVariable,
    StateIRVariable,
    TemporaryVariable,
    TupleVariable,
)

if TYPE_CHECKING:
    from slither.core.declarations.dispatch import DispatchSite
    from slither.slithir.variables.variable import SlithIRVariable
    from slither.core.compilation_unit import SlitherCompilationUnit
    from slither.core.cfg.scope import Scope
    from slither.core.scope.scope import FileScope


###################################################################################
###################################################################################
# region NodeType
###################################################################################
###################################################################################


def _append_missing(variables: list[Any], variable: Variable) -> None:
    if variable not in variables:
        variables.append(variable)


class NodeType(Enum):
    ENTRYPOINT = "ENTRY_POINT"  # no expression

    # Nodes that may have an expression

    EXPRESSION = "EXPRESSION"  # normal case
    RETURN = "RETURN"  # RETURN may contain an expression
    IF = "IF"
    VARIABLE = "NEW VARIABLE"  # Variable declaration
    ASSEMBLY = "INLINE ASM"
    ENDASSEMBLY = "END INLINE ASM"
    IFLOOP = "IF_LOOP"

    # Nodes where control flow merges
    # Can have SSA block parameters
    ENDIF = "END_IF"  # ENDIF node source mapping points to the if/else "body"
    STARTLOOP = "BEGIN_LOOP"  # STARTLOOP node source mapping points to the entire loop "body"
    ENDLOOP = "END_LOOP"  # ENDLOOP node source mapping points to the entire loop "body"

    # Below the nodes do not have an expression but are used to expression CFG structure.

    # Absorbing node
    THROW = "THROW"

    # Loop related nodes
    BREAK = "BREAK"
    CONTINUE = "CONTINUE"

    # Only modifier node
    PLACEHOLDER = "_"

    # try/catch: the TRY node holds the external call (or contract creation).
    # Its sons are the clause nodes, which all flow into an ENDTRY node:
    # - CATCH_NORMAL: the success clause, entered only when the call returns
    # - CATCH_ERROR: a catch clause, entered only when the call reverts (exceptional edge)
    TRY = "TRY"
    CATCH_NORMAL = "CATCH_NORMAL"
    CATCH_ERROR = "CATCH_ERROR"
    CATCH = "CATCH_ERROR"  # Deprecated alias of CATCH_ERROR
    ENDTRY = "END_TRY"

    # Node not related to the CFG
    # Use for state variable declaration
    OTHER_ENTRYPOINT = "OTHER_ENTRYPOINT"


# endregion


def node_order_key(node: "Node") -> tuple[str, int]:
    """A total order of nodes that is the same in every run: node ids are only unique within
    a function, and ordering by object (hash or id) changes between runs."""
    return (node.function.canonical_name, node.node_id)


class ExpressionControlFlow:
    """The nodes that lowering the control flow inside one statement's expression made: its
    conditionals (`c ? a : b`) and short-circuiting `&&` and `||` become branches, and the
    operands evaluated before them nodes of their own. The statement's node, when it remains,
    belongs to it too. Metrics on the source-level control flow (cyclomatic complexity) count
    these nodes as the statement.

    The edges from these nodes to other nodes stand for the statement's edges, except that the
    lowering can add or merge some: `offset` corrects their number.
    """

    def __init__(self) -> None:
        self.offset = 0
        # The statement's node when it remains (its expression reads what the others compute)
        self.statement: Node | None = None
        # The text of the statement's expression as written, before the lowering split it
        self.source_text: str | None = None
        # The variables holding the values the lowering computes (short_circuit_0...)
        self.variables: set[LocalVariable] = set()
        # The decisions the statement's conditionals add to the source-level control flow, as
        # splitting the statement on each made them: one, two for a branching condition (both
        # copies branch), none for a return (each copy returns)
        self.decisions = 0

    def exits(self, nodes: Iterable["Node"]) -> int:
        """The number of edges from the lowered nodes to other nodes"""
        return sum(
            1
            for node in nodes
            if node.expression_control_flow is self
            for son in node.sons
            if son.expression_control_flow is not self
        )

    def sons(self, nodes: Iterable["Node"]) -> int:
        """The number of successors of the statement"""
        return self.exits(nodes) + self.offset


_NO_DISPATCH_SITES: "Mapping[Function, DispatchSite | None]" = MappingProxyType({})


class Node(SourceMapping):
    """
    Node class

    """

    __slots__ = (
        "_all_slithir_operations",
        "_asm_source_code",
        "_can_reenter",
        "_can_send_eth",
        "_dispatch_sites",
        "_dom_successors",
        "_dominance_frontier",
        "_expression",
        "_expression_calls",
        "_expression_control_flow",
        "_expression_vars_read",
        "_expression_vars_written",
        "_external_calls_as_expressions",
        "_fathers",
        "_function",
        "_high_level_calls",
        "_immediate_dominator",
        "_internal_calls",
        "_internal_calls_as_expressions",
        "_irs",
        "_irs_ssa",
        "_is_reachable",
        "_library_calls",
        "_local_vars_read",
        "_local_vars_written",
        "_low_level_calls",
        "_node_id",
        "_node_type",
        "_slithir_vars",
        "_solidity_calls",
        "_solidity_vars_read",
        "_sons",
        "_ssa_block_params",
        "_ssa_jump_args",
        "_ssa_local_vars_read",
        "_ssa_local_vars_written",
        "_ssa_state_vars_read",
        "_ssa_state_vars_written",
        "_ssa_vars_read",
        "_ssa_vars_written",
        "_state_vars_read",
        "_state_vars_written",
        "_try_catch_clause",
        "_variable_declaration",
        "_vars_read",
        "_vars_written",
        "file_scope",
        "is_yul",
        "scope",
    )

    def __init__(
        self,
        node_type: NodeType,
        node_id: int,
        scope: Union["Scope", "Function"],
        file_scope: "FileScope",
    ) -> None:
        super().__init__()
        self._node_type = node_type
        self._expression_control_flow: ExpressionControlFlow | None = None

        # TODO: rename to explicit CFG
        self._sons: list[Node] = []
        self._fathers: list[Node] = []

        ## Dominators info
        self._immediate_dominator: Node | None = None
        ## Nodes of the dominators tree
        self._dom_successors: set[Node] = set()
        # Dominance frontier
        self._dominance_frontier: set[Node] = set()
        # SSA block arguments: the parameters this node declares, and the arguments
        # this node passes to the parameters of each successor
        self._ssa_block_params: list[LocalIRVariable | StateIRVariable] = []
        self._ssa_jump_args: dict[Node, list[LocalIRVariable | StateIRVariable]] = {}
        # The dispatch site of each function or modifier the IR of the node refers to
        # (slither.core.declarations.dispatch); None for one referred to by different sites
        self._dispatch_sites: dict[Function, DispatchSite | None] | None = None
        # Entry node: the values the callers bind to each block parameter

        self._expression: Expression | None = None
        self._variable_declaration: LocalVariable | None = None
        self._node_id: int = node_id

        self._vars_written: list[Variable] = []
        self._vars_read: list[Variable | SolidityVariable] = []

        self._ssa_vars_written: list[SlithIRVariable] = []
        self._ssa_vars_read: list[SlithIRVariable] = []

        self._internal_calls: list[InternalCall] = []
        self._solidity_calls: list[SolidityCall] = []
        self._high_level_calls: list[tuple[Contract, HighLevelCall]] = []  # contains library calls
        self._library_calls: list[LibraryCall] = []
        self._low_level_calls: list[LowLevelCall] = []
        self._external_calls_as_expressions: list[CallExpression] = []
        self._internal_calls_as_expressions: list[CallExpression] = []
        self._irs: list[Operation] = []
        self._all_slithir_operations: list[Operation] | None = None
        self._irs_ssa: list[Operation] = []

        self._state_vars_written: list[StateVariable] = []
        self._state_vars_read: list[StateVariable] = []
        self._solidity_vars_read: list[SolidityVariable] = []

        self._ssa_state_vars_written: list[StateIRVariable] = []
        self._ssa_state_vars_read: list[StateIRVariable] = []

        self._local_vars_read: list[LocalVariable] = []
        self._local_vars_written: list[LocalVariable] = []

        # non SSA
        self._slithir_vars: set[ReferenceVariable | TemporaryVariable | TupleVariable] = set()

        self._ssa_local_vars_read: list[LocalIRVariable] = []
        self._ssa_local_vars_written: list[LocalIRVariable] = []

        self._expression_vars_written: list[Expression] = []
        # None: tracked, not computed yet (see track_expression_uses)
        self._expression_vars_read: list[Expression] | None = []
        self._expression_calls: list[CallExpression] = []

        # Computed on the fly, can be True of False
        self._can_reenter: bool | None = None
        self._can_send_eth: bool | None = None

        self._asm_source_code: str | dict[str, Any] | None = None
        # The node comes from Yul (inline assembly), whose evaluation order is Yul's own
        self.is_yul = False

        self.scope: Scope | Function = scope
        self.file_scope: FileScope = file_scope
        self._function: Function | None = None

        self._is_reachable: bool = False
        self._try_catch_clause: TryCatchClause | None = None

    ###################################################################################
    ###################################################################################
    # region General's properties
    ###################################################################################
    ###################################################################################

    @property
    def compilation_unit(self) -> "SlitherCompilationUnit":
        return self.function.compilation_unit

    @property
    def node_id(self) -> int:
        """Unique node id."""
        return self._node_id

    @property
    def type(self) -> NodeType:
        """
        NodeType: type of the node
        """
        return self._node_type

    @type.setter
    def type(self, new_type: NodeType) -> None:
        self._node_type = new_type

    @property
    def expression_control_flow(self) -> ExpressionControlFlow | None:
        """The statement whose expression's control flow this node was lowered from, if any
        (see slither/utils/control_flow_lowering.py)"""
        return self._expression_control_flow

    @expression_control_flow.setter
    def expression_control_flow(self, origin: ExpressionControlFlow | None) -> None:
        self._expression_control_flow = origin

    @property
    def will_return(self) -> bool:
        if not self.sons and self.type != NodeType.THROW:
            solidity_calls = [ir.function for ir in self.solidity_calls]
            if SolidityFunction("revert()") not in solidity_calls:
                if SolidityFunction("revert(string)") not in solidity_calls:
                    return True
        return False

    def set_function(self, function: "Function") -> None:
        self._function = function

    @property
    def function(self) -> "Function":
        if self._function is None:
            raise SlitherException(f"Node {self.node_id} is not attached to a function")
        return self._function

    @property
    def is_reachable(self) -> bool:
        return self._is_reachable

    def set_is_reachable(self, new_is_reachable: bool) -> None:
        self._is_reachable = new_is_reachable

    @property
    def try_catch_clause(self) -> TryCatchClause | None:
        """The clause handled by a CATCH_NORMAL or CATCH_ERROR node, None for other nodes"""
        return self._try_catch_clause

    def set_try_catch_clause(self, clause: TryCatchClause | None) -> None:
        self._try_catch_clause = clause

    # endregion
    ###################################################################################
    ###################################################################################
    # region Variables
    ###################################################################################
    ###################################################################################

    @property
    def variables_read(self) -> list[Variable | SolidityVariable]:
        """
        list(Variable): Variables read (local/state/solidity)
        """
        function = self._function
        if function is not None and function.read_write_pending:
            function.complete_read_write()
        return list(self._vars_read)

    @property
    def state_variables_read(self) -> list[StateVariable]:
        """
        list(StateVariable): State variables read
        """
        function = self._function
        if function is not None and function.read_write_pending:
            function.complete_read_write()
        return list(self._state_vars_read)

    @property
    def local_variables_read(self) -> list[LocalVariable]:
        """
        list(LocalVariable): Local variables read
        """
        return list(self._local_vars_read)

    @property
    def solidity_variables_read(self) -> list[SolidityVariable]:
        """
        list(SolidityVariable): State variables read
        """
        return list(self._solidity_vars_read)

    @property
    def ssa_variables_read(self) -> list["SlithIRVariable"]:
        """
        list(Variable): Variables read (local/state/solidity)
        """
        return list(self._ssa_vars_read)

    @property
    def ssa_state_variables_read(self) -> list[StateIRVariable]:
        """
        list(StateVariable): State variables read
        """
        return list(self._ssa_state_vars_read)

    @property
    def ssa_local_variables_read(self) -> list[LocalIRVariable]:
        """
        list(LocalVariable): Local variables read
        """
        return list(self._ssa_local_vars_read)

    @property
    def variables_read_as_expression(self) -> list[Expression]:
        """Deprecated: the expressions of the variables read (read variables_read)"""
        warn_deprecated("Node.variables_read_as_expression", "variables_read")
        return self._expression_uses()[0]

    @variables_read_as_expression.setter
    def variables_read_as_expression(self, exprs: list[Expression]) -> None:
        self._expression_vars_read = exprs

    @property
    def slithir_variables(
        self,
    ) -> list[ReferenceVariable | TemporaryVariable | TupleVariable]:
        return list(self._slithir_vars)

    @property
    def variables_written(self) -> list[Variable]:
        """
        list(Variable): Variables written (local/state/solidity)
        """
        function = self._function
        if function is not None and function.read_write_pending:
            function.complete_read_write()
        return list(self._vars_written)

    @property
    def state_variables_written(self) -> list[StateVariable]:
        """
        list(StateVariable): State variables written
        """
        function = self._function
        if function is not None and function.read_write_pending:
            function.complete_read_write()
        return list(self._state_vars_written)

    @property
    def local_variables_written(self) -> list[LocalVariable]:
        """
        list(LocalVariable): Local variables written
        """
        function = self._function
        if function is not None and function.read_write_pending:
            function.complete_read_write()
        return list(self._local_vars_written)

    @property
    def ssa_variables_written(self) -> list["SlithIRVariable"]:
        """
        list(Variable): Variables written (local/state/solidity)
        """
        return list(self._ssa_vars_written)

    @property
    def ssa_state_variables_written(self) -> list[StateIRVariable]:
        """
        list(StateVariable): State variables written
        """
        return list(self._ssa_state_vars_written)

    @property
    def ssa_local_variables_written(self) -> list[LocalIRVariable]:
        """
        list(LocalVariable): Local variables written
        """
        return list(self._ssa_local_vars_written)

    @property
    def variables_written_as_expression(self) -> list[Expression]:
        """Deprecated: the expressions of the variables written (read variables_written)"""
        warn_deprecated("Node.variables_written_as_expression", "variables_written")
        return self._expression_uses()[1]

    @variables_written_as_expression.setter
    def variables_written_as_expression(self, exprs: list[Expression]) -> None:
        self._expression_vars_written = exprs

    # endregion
    ###################################################################################
    ###################################################################################
    # region Calls
    ###################################################################################
    ###################################################################################

    @property
    def internal_calls(self) -> list[InternalCall]:
        """
        list(InternalCall): List of IR operations with internal/solidity function calls
        """
        return list(self._internal_calls)

    @property
    def solidity_calls(self) -> list[SolidityCall]:
        """
        list(SolidityCall): List of IR operations with solidity calls
        """
        return list(self._solidity_calls)

    @property
    def high_level_calls(self) -> list[tuple[Contract, HighLevelCall]]:
        """
        list((Contract, HighLevelCall)): List of IR operations with high level calls
        (external calls), with the destination contract.
        Include library calls

        Deprecated: use `function.calls_at(node)` (kinds EXTERNAL and LIBRARY,
        `Call.target_contract`).
        """
        warnings.warn(
            "Node.high_level_calls is deprecated: use Function.calls_at "
            "(slither.core.declarations.binding)",
            DeprecationWarning,
            stacklevel=2,
        )
        return list(self._high_level_calls)

    @property
    def library_calls(self) -> list[LibraryCall]:
        """
        list(LibraryCall): List of IR operations with library calls.
        """
        return list(self._library_calls)

    @property
    def low_level_calls(self) -> list[LowLevelCall]:
        """
        list(LowLevelCall): List of IR operations with low_level call
        """
        return list(self._low_level_calls)

    @property
    def external_calls_as_expressions(self) -> list[CallExpression]:
        """
        Deprecated: list(CallExpression): List of message calls (that creates a transaction)
        """
        warn_deprecated("Node.external_calls_as_expressions", "high_level_calls")
        return self._expression_uses()[4]

    @external_calls_as_expressions.setter
    def external_calls_as_expressions(self, exprs: list[CallExpression]) -> None:
        self._external_calls_as_expressions = exprs

    @property
    def internal_calls_as_expressions(self) -> list[CallExpression]:
        """
        Deprecated: list(CallExpression): List of internal calls (that dont create a transaction)
        """
        warn_deprecated("Node.internal_calls_as_expressions", "internal_calls")
        return self._expression_uses()[3]

    @internal_calls_as_expressions.setter
    def internal_calls_as_expressions(self, exprs: list[CallExpression]) -> None:
        self._internal_calls_as_expressions = exprs

    @property
    def calls_as_expression(self) -> list[CallExpression]:
        """Deprecated: the call expressions (read the call operations of irs)"""
        warn_deprecated("Node.calls_as_expression", "irs")
        return list(self._expression_uses()[2])

    def track_expression_uses(self) -> None:
        """Give the node the deprecated *_as_expression(s) views of its expression, computed
        when first read"""
        self._expression_vars_read = None

    def _expression_uses(
        self,
    ) -> tuple[
        list[Expression],
        list[Expression],
        list[CallExpression],
        list[CallExpression],
        list[CallExpression],
    ]:
        """The variables read and written, the calls, the internal and the external calls of
        the expression (computed once tracked, see track_expression_uses)"""
        if self._expression_vars_read is None:
            from slither.visitors.expression.node_uses import compute_expression_uses

            self._expression_vars_read = []
            compute_expression_uses(self)
        return (
            self._expression_vars_read,
            self._expression_vars_written,
            self._expression_calls,
            self._internal_calls_as_expressions,
            self._external_calls_as_expressions,
        )

    @calls_as_expression.setter
    def calls_as_expression(self, exprs: list[CallExpression]) -> None:
        self._expression_calls = exprs

    def can_reenter(self, callstack: list[Function | Variable] | None = None) -> bool:
        """
        Check if the node can re-enter
        Do not consider CREATE as potential re-enter, but check if the
        destination's constructor can contain a call (recurs. follow nested CREATE)
        For Solidity > 0.5, filter access to public variables and constant/pure/view
        For call to this. check if the destination can re-enter
        Do not consider Send/Transfer as there is not enough gas
        :param callstack: used internally to check for recursion
        :return bool:
        """

        from slither.slithir.operations import Call

        if self._can_reenter is None:
            self._can_reenter = False
            for ir in self.irs_of(Call):
                if ir.can_reenter(callstack):
                    self._can_reenter = True
                    return True
        return self._can_reenter

    def can_send_eth(self) -> bool:
        """
        Check if the node can send eth

        Deprecated: what its internal calls reach depends on the binding the node runs in,
        use `function.operations_at(node)`.
        :return bool:
        """

        from slither.slithir.operations import Call

        if self._can_send_eth is None:
            self._can_send_eth = False
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", DeprecationWarning)
                operations = self.all_slithir_operations()
            warnings.warn(
                "Node.can_send_eth is deprecated: use Function.operations_at",
                DeprecationWarning,
                stacklevel=2,
            )
            for ir in operations:
                if isinstance(ir, Call) and ir.can_send_eth():
                    self._can_send_eth = True
                    return True
        return self._can_send_eth

    # endregion
    ###################################################################################
    ###################################################################################
    # region Expressions
    ###################################################################################
    ###################################################################################

    @property
    def expression(self) -> Expression | None:
        """
        Expression: Expression of the node
        """
        return self._expression

    @property
    def source_text(self) -> str:
        """The text of the node's expression as written, "" without expression. A node made by
        lowering the control flow of an expression (`x = a && f()` is `t = a; IF(t) -> t = f();
        x = t`) that names a variable of the lowering is described by its statement."""
        group = self.expression_control_flow
        if group is not None and group.source_text is not None:
            used = {*self.local_variables_read, *self.local_variables_written}
            if used & group.variables:
                return group.source_text
        return str(self._expression) if self._expression is not None else ""

    def add_expression(self, expression: Expression, bypass_verif_empty: bool = False) -> None:
        assert self._expression is None or bypass_verif_empty
        self._expression = expression

    def add_variable_declaration(self, var: LocalVariable) -> None:
        assert self._variable_declaration is None
        self._variable_declaration = var
        if var.expression:
            self._vars_written += [var]
            self._local_vars_written += [var]

    @property
    def variable_declaration(self) -> LocalVariable | None:
        """
        Returns:
            LocalVariable
        """
        return self._variable_declaration

    # endregion
    ###################################################################################
    ###################################################################################
    # region Summary information
    ###################################################################################
    ###################################################################################

    def contains_require_or_assert(self) -> bool:
        """
            Check if the node has a require or assert call
        Returns:
            bool: True if the node has a require or assert call
        """
        return any(
            ir.function is not None
            and ir.function.name
            in ["require(bool)", "require(bool,string)", "require(bool,error)", "assert(bool)"]
            for ir in self.solidity_calls
        )

    def contains_if(self, include_loop: bool = True) -> bool:
        """
            Check if the node is a IF node
        Returns:
            bool: True if the node is a conditional node (IF or IFLOOP)
        """
        if include_loop:
            return self.type in [NodeType.IF, NodeType.IFLOOP]
        return self.type == NodeType.IF

    def is_conditional(self, include_loop: bool = True) -> bool:
        """
            Check if the node is a conditional node
            A conditional node is either a IF or a require/assert or a RETURN bool
        Returns:
            bool: True if the node is a conditional node
        """
        if self.contains_if(include_loop) or self.contains_require_or_assert():
            return True
        if self.irs:
            last_ir = self.irs[-1]
            if last_ir:
                if isinstance(last_ir, Return):
                    for r in last_ir.read:
                        if r.type == ElementaryType("bool"):
                            return True
        return False

    # endregion
    ###################################################################################
    ###################################################################################
    # region EVM
    ###################################################################################
    ###################################################################################

    @property
    def inline_asm(self) -> str | dict[str, Any] | None:
        return self._asm_source_code

    def add_inline_asm(self, asm: str | dict[str, Any]) -> None:
        self._asm_source_code = asm

    # endregion
    ###################################################################################
    ###################################################################################
    # region Graph
    ###################################################################################
    ###################################################################################

    def add_father(self, father: "Node") -> None:
        """Add a father node

        Args:
            father: father to add
        """
        self._fathers.append(father)

    def set_fathers(self, fathers: list["Node"]) -> None:
        """Set the father nodes

        Args:
            fathers: list of fathers to add
        """
        self._fathers = fathers

    @property
    def fathers(self) -> list["Node"]:
        """Returns the father nodes

        Returns:
            list(Node): list of fathers
        """
        return list(self._fathers)

    def remove_father(self, father: "Node") -> None:
        """Remove the father node. Do nothing if the node is not a father

        Args:
            :param father:
        """
        self._fathers = [x for x in self._fathers if x.node_id != father.node_id]

    def remove_son(self, son: "Node") -> None:
        """Remove the son node. Do nothing if the node is not a son

        Args:
            :param son:
        """
        self._sons = [x for x in self._sons if x.node_id != son.node_id]

    def add_son(self, son: "Node") -> None:
        """Add a son node

        Args:
            son: son to add
        """
        self._sons.append(son)

    def replace_son(self, ori_son: "Node", new_son: "Node") -> None:
        """Replace a son node. Do nothing if the node to replace is not a son

        Args:
            ori_son: son to replace
            new_son: son to replace with
        """
        for i, s in enumerate(self._sons):
            if s.node_id == ori_son.node_id:
                idx = i
                break
        else:
            return
        self._sons[idx] = new_son

    def set_sons(self, sons: list["Node"]) -> None:
        """Set the son nodes

        Args:
            sons: list of fathers to add
        """
        self._sons = sons

    @property
    def sons(self) -> list["Node"]:
        """Returns the son nodes

        Returns:
            list(Node): list of sons
        """
        return list(self._sons)

    @property
    def son_true(self) -> Optional["Node"]:
        if self.type in [NodeType.IF, NodeType.IFLOOP]:
            return self._sons[0]
        return None

    @property
    def son_false(self) -> Optional["Node"]:
        if self.type in [NodeType.IF, NodeType.IFLOOP] and len(self._sons) >= 2:
            return self._sons[1]
        return None

    @property
    def son_try_success(self) -> Optional["Node"]:
        """For a TRY node, the clause entered when the call returns"""
        if self.type is not NodeType.TRY:
            return None
        return next((son for son in self._sons if son.type is NodeType.CATCH_NORMAL), None)

    @property
    def sons_try_catch(self) -> list["Node"]:
        """For a TRY node, the clauses entered when the call reverts (exceptional edges)"""
        if self.type is not NodeType.TRY:
            return []
        return [son for son in self._sons if son.type is NodeType.CATCH_ERROR]

    # endregion
    ###################################################################################
    ###################################################################################
    # region SlithIR
    ###################################################################################
    ###################################################################################

    @property
    def irs(self) -> list[Operation]:
        """Returns the slithIR representation

        return
            list(slithIR.Operation)
        """
        return self._irs

    @irs.setter
    def irs(self, irs: list[Operation]) -> None:
        """Set the IR directly, for IR that is not lowered from an expression (e.g. SlithIR text)"""
        self._irs = irs
        self._all_slithir_operations = None

    @property
    def irs_ssa(self) -> list[Operation]:
        """Returns the slithIR representation with SSA

        return
            list(slithIR.Operation)
        """
        return self._irs_ssa

    @irs_ssa.setter
    def irs_ssa(self, irs: list[Operation]) -> None:
        self._irs_ssa = irs

    def add_ssa_ir(self, ir: Operation) -> None:
        """Append an operation to the SSA IR of the node (used by the SSA builder)"""
        ir.set_node(self)
        self._irs_ssa.append(ir)

    def irs_of[T: Operation](self, kind: builtins.type[T]) -> list[T]:
        """The operations of `irs` that are instances of `kind` (subclasses included), in order"""
        return [ir for ir in self._irs if isinstance(ir, kind)]

    def irs_ssa_of[T: Operation](self, kind: builtins.type[T]) -> list[T]:
        """The operations of `irs_ssa` that are instances of `kind` (subclasses included), in order"""
        return [ir for ir in self._irs_ssa if isinstance(ir, kind)]

    def slithir_generation(self) -> None:
        if self.expression:
            expression = self.expression
            self._irs = convert_expression(expression, self)

        self._find_read_write_call()

    def try_clause_slithir_generation(self) -> None:
        """
        Generate the IR defining the variables of a try/catch clause.
        It reads the result of the try call, so the TRY node's IR must be generated first.
        """
        self._irs = try_clause_irs(self)
        self._find_read_write_call()

    def all_slithir_operations(self) -> list[Operation]:
        """The operations of the node and of the functions its internal calls reach.

        Deprecated: what the calls reach depends on the binding the node runs in, use
        `function.operations_at(node)`.
        """
        warnings.warn(
            "Node.all_slithir_operations is deprecated: use Function.operations_at",
            DeprecationWarning,
            stacklevel=2,
        )
        if self._all_slithir_operations is None:
            irs = list(self.irs)
            for ir in self.irs_of(InternalCall):
                if ir.function is not None:
                    irs += ir.function.all_slithir_operations()
            self._all_slithir_operations = irs
        return self._all_slithir_operations

    @staticmethod
    def _is_non_slithir_var(var: object) -> bool:
        return not isinstance(var, (Constant, ReferenceVariable, TemporaryVariable, TupleVariable))

    # endregion
    ###################################################################################
    ###################################################################################
    # region Dominators
    ###################################################################################
    ###################################################################################

    @property
    def dominators(self) -> set["Node"]:
        """The nodes dominating this node, itself included (the chain of immediate dominators)"""
        dominators: set[Node] = set()
        node: Node | None = self
        while node is not None:
            dominators.add(node)
            node = node.immediate_dominator
        return dominators

    @property
    def immediate_dominator(self) -> Optional["Node"]:
        """
        Returns:
            Node or None
        """
        return self._immediate_dominator

    @immediate_dominator.setter
    def immediate_dominator(self, idom: Optional["Node"]) -> None:
        self._immediate_dominator = idom

    @property
    def dominance_frontier(self) -> set["Node"]:
        """
        Returns:
            set(Node)
        """
        return self._dominance_frontier

    @dominance_frontier.setter
    def dominance_frontier(self, doms: set["Node"]) -> None:
        """
        Returns:
            set(Node)
        """
        self._dominance_frontier = doms

    @property
    def dominator_successors(self) -> set["Node"]:
        return self._dom_successors

    @property
    def dominance_exploration_ordered(self) -> list["Node"]:
        """
        Sorted list of all the nodes to explore to follow the dom
        :return: list(nodes)
        """
        # Explore direct dominance
        to_explore = sorted(self.dominator_successors, key=lambda x: x.node_id)

        # Explore dominance frontier
        # The frontier is the limit where this node dominates
        # We need to explore it because the sub of the direct dominance
        # Might not be dominator of their own sub
        to_explore += sorted(self.dominance_frontier, key=lambda x: x.node_id)
        return to_explore

    # endregion
    ###################################################################################
    ###################################################################################
    # region SSA block arguments
    ###################################################################################
    ###################################################################################

    @property
    def ssa_block_params(self) -> list[LocalIRVariable | StateIRVariable]:
        """SSA variables defined on entry of this node, one per variable merged here.

        Each predecessor passes one argument per parameter (see ssa_jump_args). The
        parameters of the entry node are the parameters of the function and the state
        variables it reads, bound by the callers (see SSALinks.entry_args).
        """
        return list(self._ssa_block_params)

    def set_ssa_block_params(self, params: list[LocalIRVariable | StateIRVariable]) -> None:
        self._ssa_block_params = params

    @property
    def dispatch_sites(self) -> "Mapping[Function, DispatchSite | None]":
        """The dispatch site of each function or modifier the IR of the node refers to, by the
        function it reaches in this node's function (None: referred to by different sites)."""
        if self._dispatch_sites is None:
            return _NO_DISPATCH_SITES
        return self._dispatch_sites

    def set_dispatch_site(self, function: "Function", site: "DispatchSite | None") -> None:
        """Record the site of a function value as it is (None: referred to by different
        sites), as the IR text gives it."""
        if self._dispatch_sites is None:
            self._dispatch_sites = {}
        self._dispatch_sites[function] = site

    def add_dispatch_site(self, function: "Function", site: "DispatchSite") -> None:
        if self._dispatch_sites is None:
            self._dispatch_sites = {}
        known = self._dispatch_sites.get(function, site)
        self._dispatch_sites[function] = site if known == site else None

    def ssa_jump_args(self, successor: "Node") -> list[LocalIRVariable | StateIRVariable] | None:
        """Arguments passed to the block parameters of successor, in the same order.

        None if this node passes nothing to successor (no parameters, or an edge
        ignored by SSA, such as an edge from unreachable code).
        """
        args = self._ssa_jump_args.get(successor)
        return None if args is None else list(args)

    def set_ssa_jump_args(
        self, successor: "Node", args: list[LocalIRVariable | StateIRVariable]
    ) -> None:
        self._ssa_jump_args[successor] = args

    # endregion
    ###################################################################################
    ###################################################################################
    # region Analyses
    ###################################################################################
    ###################################################################################

    def _find_read_write_call(self) -> None:
        for ir in self.irs:
            self._slithir_vars |= {
                v
                for v in ir.read
                if isinstance(v, (ReferenceVariable, TemporaryVariable, TupleVariable))
            }

            var = ir.lvalue
            if isinstance(var, (ReferenceVariable, TemporaryVariable, TupleVariable)):
                self._slithir_vars.add(var)

            # Only variables are stored in _vars_read: ir.read can also contain a Contract
            # (library call destination, or member access on a contract name)
            if not isinstance(ir, (Index, Member)):
                self._vars_read += [
                    v
                    for v in ir.read
                    if isinstance(v, (Variable, SolidityVariable)) and self._is_non_slithir_var(v)
                ]
                for var in ir.read:
                    if isinstance(var, ReferenceVariable):
                        self._vars_read.append(var.points_to_origin)
            else:
                # TODO investigate types for member variable left
                var = ir.variable_left if isinstance(ir, Member) else ir.variable_right
                if isinstance(var, (Variable, SolidityVariable)) and self._is_non_slithir_var(var):
                    self._vars_read.append(var)
                if isinstance(var, ReferenceVariable):
                    origin = var.points_to_origin
                    if self._is_non_slithir_var(origin):
                        self._vars_read.append(origin)

            if isinstance(ir, (Index, Member, Length)):
                continue  # Don't consider Member and Index operations -> ReferenceVariable
            var = ir.lvalue
            if isinstance(var, ReferenceVariable):
                var = var.points_to_origin
            if var and self._is_non_slithir_var(var):
                self._vars_written.append(var)

            if isinstance(ir, InternalCall):
                self._internal_calls.append(ir)
            if isinstance(ir, SolidityCall):
                self._solidity_calls.append(ir)
            if isinstance(ir, LowLevelCall):
                assert isinstance(ir.destination, (Variable, SolidityVariable))
                self._low_level_calls.append(ir)
            elif isinstance(ir, HighLevelCall) and not isinstance(ir, LibraryCall):
                self._high_level_calls.append((self._high_level_call_destination(ir), ir))
            elif isinstance(ir, LibraryCall):
                if not isinstance(ir.destination, Contract) or not isinstance(
                    ir.function, Function
                ):
                    raise self._unresolved_call(ir, "the library call has no library function")
                self._high_level_calls.append((ir.destination, ir))
                self._library_calls.append(ir)

        self._vars_read = list(dict.fromkeys(self._vars_read))
        self._state_vars_read = [v for v in self._vars_read if isinstance(v, StateVariable)]
        self._local_vars_read = [v for v in self._vars_read if isinstance(v, LocalVariable)]
        self._solidity_vars_read = [
            v_ for v_ in self._vars_read if isinstance(v_, SolidityVariable)
        ]
        self._vars_written = list(dict.fromkeys(self._vars_written))
        self._state_vars_written = [v for v in self._vars_written if isinstance(v, StateVariable)]
        self._local_vars_written = [v for v in self._vars_written if isinstance(v, LocalVariable)]
        self._internal_calls = list(dict.fromkeys(self._internal_calls))
        self._solidity_calls = list(dict.fromkeys(self._solidity_calls))
        self._high_level_calls = list(dict.fromkeys(self._high_level_calls))
        self._library_calls = list(dict.fromkeys(self._library_calls))
        self._low_level_calls = list(dict.fromkeys(self._low_level_calls))

    def _high_level_call_destination(self, ir: HighLevelCall) -> Contract:
        """The contract called by a high level call (not a library call)"""
        from slither.core.declarations.binding import destination_contract

        contract = destination_contract(self.function, ir)
        if contract is not None:
            return contract
        destination = ir.destination
        dest_type = (
            destination.type if isinstance(destination, (Variable, SolidityVariable)) else None
        )
        raise self._unresolved_call(ir, f"the destination has the type {dest_type}, not a contract")

    def _unresolved_call(self, ir: HighLevelCall, reason: str) -> SlitherException:
        return SlitherException(
            f"Unresolved call `{ir.source_text}` in {self.function.canonical_name} "
            f"({self.source_mapping}): {reason}. slither could not bind the called function (a "
            "`using for` directive or a member it did not resolve). Please report it with the "
            "source code at https://github.com/crytic/slither/issues"
        )

    @staticmethod
    def _convert_ssa(v: Variable) -> StateVariable | LocalVariable | None:
        non_ssa_var: StateVariable | LocalVariable | None
        if isinstance(v, StateIRVariable):
            contract = v.contract
            assert v.name is not None and v.name != ""
            non_ssa_var = contract.get_state_variable_from_name(v.name)
            return non_ssa_var
        assert isinstance(v, LocalIRVariable)
        function = v.function
        assert v.name is not None and v.name != ""
        non_ssa_var = function.get_local_variable_from_name(v.name)
        return non_ssa_var

    def _update_read_using_ssa(self, ir: Operation) -> None:
        """
        Update self._ssa_vars_read
        This look for all operations that read a IRvariable
        It uses the result of the storage pointer
        - For "normal" operation, the read are mostly everything in ir.read
        - For "index", the read is the left part (the right part being a reference variable)

        """

        # For variable read, index has a special treatment
        # Index leads to read the variable right (the left variable is a ref variable, not the actual object)
        # Not that Member is a normal operation here, given we filter out constant by checking for the IRvaraible
        if not isinstance(ir, Index):
            self._ssa_vars_read += [
                v for v in ir.read if isinstance(v, (StateIRVariable, LocalIRVariable))
            ]
            for var in ir.read:
                if isinstance(var, ReferenceVariable):
                    origin = var.points_to_origin
                    if isinstance(origin, (StateIRVariable, LocalIRVariable)):
                        self._ssa_vars_read.append(origin)

                # If we read from a storage variable
                if isinstance(var, LocalIRVariable) and var.is_storage:
                    for refer_to in pointer_targets(var):
                        # the following should always be true
                        if isinstance(refer_to, (StateIRVariable, LocalIRVariable)):
                            self._ssa_vars_read.append(refer_to)

        else:
            variable_right: RVALUE = ir.variable_right
            if isinstance(variable_right, (StateIRVariable, LocalIRVariable)):
                self._ssa_vars_read.append(variable_right)

            if isinstance(variable_right, ReferenceVariable):
                origin = variable_right.points_to_origin
                if isinstance(origin, (StateIRVariable, LocalIRVariable)):
                    self._ssa_vars_read.append(origin)

    def _update_write_using_ssa(self, ir: Operation) -> None:
        """
        Update self._ssa_vars_written
        This look for all operations that write a IRvariable
        It uses the result of the storage pointer

        Index/member/Length are not considering writing to anything
        For index/member it is implictely handled when their associated RefernceVarible are written

        """

        if isinstance(ir, (Index, Member, Length)):
            return  # Don't consider Member and Index operations -> ReferenceVariable

        var = ir.lvalue
        # "p.a = x" and "delete p.a" write through the storage pointer p, while
        # "p = s" (or "S storage p = s") only re-points it and writes no storage
        writes_through_pointer = isinstance(var, ReferenceVariable) or isinstance(ir, Delete)

        if isinstance(var, ReferenceVariable):
            var = var.points_to_origin

        candidates = [var]

        # If we write through a storage pointer, add everything it points to as target
        if isinstance(var, LocalIRVariable) and var.is_storage and writes_through_pointer:
            candidates += pointer_targets(var)

        # Only store non-slithIR variables
        self._ssa_vars_written += [
            var for var in candidates if isinstance(var, (StateIRVariable, LocalIRVariable))
        ]

    def update_read_write_using_ssa(self) -> None:
        for ir in self.irs_ssa:
            self._update_read_using_ssa(ir)
            self._update_write_using_ssa(ir)

        self._ssa_vars_read = list(dict.fromkeys(self._ssa_vars_read))
        self._ssa_state_vars_read = [
            v for v in self._ssa_vars_read if isinstance(v, StateIRVariable)
        ]
        self._ssa_local_vars_read = [
            v for v in self._ssa_vars_read if isinstance(v, LocalIRVariable)
        ]
        self._ssa_vars_written = list(dict.fromkeys(self._ssa_vars_written))
        self._ssa_state_vars_written = [
            v for v in self._ssa_vars_written if v and isinstance(v, StateIRVariable)
        ]
        self._ssa_local_vars_written = [
            v for v in self._ssa_vars_written if v and isinstance(v, LocalIRVariable)
        ]

        vars_read = [self._convert_ssa(x) for x in self._ssa_vars_read]
        vars_written = [self._convert_ssa(x) for x in self._ssa_vars_written]

        self._vars_read += [v_ for v_ in vars_read if v_ and v_ not in self._vars_read]
        self._state_vars_read = [v for v in self._vars_read if isinstance(v, StateVariable)]
        self._local_vars_read = [v for v in self._vars_read if isinstance(v, LocalVariable)]

        self._vars_written += [v_ for v_ in vars_written if v_ and v_ not in self._vars_written]
        self._state_vars_written = [v for v in self._vars_written if isinstance(v, StateVariable)]
        self._local_vars_written = [v for v in self._vars_written if isinstance(v, LocalVariable)]

    def add_storage_pointer_accesses(
        self,
        read: Iterable[StateVariable],
        written: Iterable[StateVariable],
        written_through: Iterable[LocalVariable],
    ) -> None:
        """
        Merge the state variables accessed through storage pointers (computed by
        slither.analyses.storage_pointer) into the read/write sets.
        A storage pointer written through ("p.a = 1") is not itself written: only the
        storage it refers to is.
        """
        through = set(written_through)
        self._vars_written = [v for v in self._vars_written if v not in through]
        self._local_vars_written = [v for v in self._local_vars_written if v not in through]
        for variable in read:
            _append_missing(self._vars_read, variable)
            _append_missing(self._state_vars_read, variable)
        for variable in written:
            _append_missing(self._vars_written, variable)
            _append_missing(self._state_vars_written, variable)

    # endregion
    ###################################################################################
    ###################################################################################
    # region Built in definitions
    ###################################################################################
    ###################################################################################

    def __str__(self) -> str:
        additional_info = ""
        if self.expression:
            additional_info += " " + str(self.expression)
        elif self.variable_declaration:
            additional_info += " " + str(self.variable_declaration)
        txt = str(self._node_type.value) + additional_info
        return txt


# endregion
###################################################################################
###################################################################################
# region Utils
###################################################################################
###################################################################################


def link_nodes(node1: Node, node2: Node) -> None:
    node1.add_son(node2)
    node2.add_father(node1)


def insert_node(origin: Node, node_inserted: Node) -> None:
    sons = origin.sons
    link_nodes(origin, node_inserted)
    for son in sons:
        son.remove_father(origin)
        origin.remove_son(son)

        link_nodes(node_inserted, son)


# endregion
