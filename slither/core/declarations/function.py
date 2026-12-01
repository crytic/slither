"""
Function module
"""

import builtins
import logging
import warnings
from abc import abstractmethod, ABCMeta
from collections import namedtuple
from enum import Enum
from itertools import groupby
from typing import Any, Protocol, TYPE_CHECKING, Optional, TypeVar, Union
from collections.abc import Callable

from slither.core.declarations.visibility import Visibility
from slither.core.string_enum import member_of
from slither.analyses.manager import AnalysisContext
from slither.core.cfg.scope import Scope
from slither.core.declarations.solidity_variables import (
    SolidityVariable,
)
from slither.core.solidity_types.type import Type
from slither.core.source_mapping.source_mapping import Source, SourceMapping
from slither.core.variables.local_variable import LocalVariable
from slither.core.variables.state_variable import StateVariable
from slither.utils.type import convert_type_for_solidity_signature_to_string
from slither.utils.utils import unroll
from slither.utils.deprecation import warn_deprecated
from slither.exceptions import SlitherException


if TYPE_CHECKING:
    from slither.core.declarations import Contract, FunctionContract
    from slither.core.cfg.node import Node, NodeType
    from slither.core.variables.variable import Variable
    from slither.slithir.variables.variable import SlithIRVariable
    from slither.slithir.variables import (
        LocalIRVariable,
        StateIRVariable,
        ReferenceVariable,
        TemporaryVariable,
        TupleVariable,
    )

    # The SlithIR variables of the non SSA form that are not source variables
    NonSSAIRVariable = ReferenceVariable | TemporaryVariable | TupleVariable
    from slither.core.expressions.expression import Expression
    from slither.core.expressions.call_expression import CallExpression
    from slither.slithir.operations import (
        HighLevelCall,
        InternalCall,
        LibraryCall,
        LowLevelCall,
        SolidityCall,
        Operation,
    )
    from slither.slithir.utils.ssa_form import IncomingValue, SSALinks, SSAStep
    from slither.core.declarations.binding import Call
    from slither.core.compilation_unit import SlitherCompilationUnit
    from slither.core.scope.scope import FileScope

LOGGER = logging.getLogger("Function")


def _warn_deprecated(name: str, replacement: str) -> None:
    warnings.warn(
        f"{name} is deprecated: use {replacement} (slither.core.declarations.binding)",
        DeprecationWarning,
        stacklevel=3,
    )


ReacheableNode = namedtuple("ReacheableNode", ["node", "ir"])

# A modifier call (Function) or an explicit base constructor call (Contract)
_ModifierT = TypeVar("_ModifierT", "Contract", "Function")
_T = TypeVar("_T")
_IRVarT = TypeVar("_IRVarT", "StateIRVariable", "LocalIRVariable")


def _distinct_by_text(expressions: list["Expression"]) -> list["Expression"]:
    """One expression per text, the first of each in sorted order"""
    return [next(group) for _, group in groupby(sorted(expressions, key=str), str)]


class _ExpressionVisitorWithResult(Protocol):
    def result(self) -> list[Any]: ...


class ModifierStatements[ModifierT: ("Contract", "Function")]:
    def __init__(
        self,
        modifier: ModifierT,
        entry_point: "Node",
        nodes: list["Node"],
        in_inheritance_list: bool = False,
    ) -> None:
        """in_inheritance_list: a base constructor call whose arguments the contract gives in its
        inheritance list (contract B is A(1)), not on its constructor"""
        self._modifier: ModifierT = modifier
        self._entry_point = entry_point
        self._nodes = nodes
        self._in_inheritance_list = in_inheritance_list

    @property
    def in_inheritance_list(self) -> bool:
        return self._in_inheritance_list

    @property
    def modifier(self) -> ModifierT:
        return self._modifier

    @property
    def entry_point(self) -> "Node":
        return self._entry_point

    @entry_point.setter
    def entry_point(self, entry_point: "Node"):
        self._entry_point = entry_point

    @property
    def nodes(self) -> list["Node"]:
        return self._nodes

    @nodes.setter
    def nodes(self, nodes: list["Node"]):
        self._nodes = nodes


class FunctionType(Enum):
    NORMAL = 0
    CONSTRUCTOR = 1
    FALLBACK = 2
    RECEIVE = 3
    CONSTRUCTOR_VARIABLES = 10  # Fake function to hold variable declaration statements
    CONSTRUCTOR_CONSTANT_VARIABLES = 11  # Fake function to hold variable declaration statements


def _variable_type(variable: "Variable") -> Type:
    """
    Type of a parameter/return variable, which is always a solidity Type once parsed
    """
    t = variable.type
    if t is None:
        raise SlitherException(f"Unexpected type {t!r} for variable {variable}")
    return t


class FunctionLanguage(Enum):
    Solidity = 0
    Yul = 1
    Vyper = 2


def _ordered_merge[T](values: list[T]) -> list[T]:
    """Values without duplicates, in a deterministic order (by SSA name)"""
    unique = {id(value): value for value in values}
    return sorted(unique.values(), key=str)


def _storage_targets(
    rvalues: list[Any], function: "Function"
) -> set["SlithIRVariable | TemporaryVariable"]:
    """What a storage pointer of function merging rvalues refers to: the state variables, and
    the targets of the storage pointers (ssa_builder.own_targets)"""
    from slither.slithir.utils.ssa_builder import own_targets
    from slither.slithir.utils.ssa_form import pointer_targets
    from slither.slithir.variables import LocalIRVariable, StateIRVariable

    targets: set[SlithIRVariable | TemporaryVariable] = set()
    for rvalue in rvalues:
        if isinstance(rvalue, StateIRVariable):
            targets.add(rvalue)
        elif isinstance(rvalue, LocalIRVariable) and rvalue.is_storage:
            targets |= own_targets(pointer_targets(rvalue), function)
    return targets


class Function(SourceMapping, metaclass=ABCMeta):
    """
    Function class
    """

    def __init__(self, compilation_unit: "SlitherCompilationUnit") -> None:
        super().__init__()
        # The data dependency tables are filled on first read (slither.analyses.manager)
        self._context = AnalysisContext(compilation_unit)
        self._internal_scope: list[str] = []
        self._name: str | None = None
        self._view: bool = False
        self._pure: bool = False
        self._payable: bool = False
        self._visibility: Visibility | None = None
        self._virtual: bool = False
        self._overrides: list[FunctionContract] = []
        self._overridden_by: list[FunctionContract] = []

        self._is_implemented: bool | None = None
        self._is_empty: bool | None = None
        self._entry_point: Node | None = None
        self._ssa_links: SSALinks | None = None
        self._nodes: list[Node] = []
        self._variables: dict[str, LocalVariable] = {}
        # slithir Temporary and references variables (but not SSA)
        self._slithir_variables: list[NonSSAIRVariable] = []
        self._parameters: list[LocalVariable] = []
        self._parameters_ssa: list[LocalIRVariable] = []
        self._parameters_src: SourceMapping = SourceMapping()
        # This is used for vyper calls with default arguments: the parsed default values
        self._default_args_as_expressions: list[Expression] = []
        self._default_argument_nodes: list[Node] | None = None
        # Vyper's @raw_return: the function returns its Bytes value as the return data, without
        # ABI encoding
        self.returns_raw = False
        self._returns: list[LocalVariable] = []
        self._returns_ssa: list[LocalIRVariable] = []
        self._returns_src: SourceMapping = SourceMapping()
        self._return_values: list[SlithIRVariable] | None = None
        self._return_values_ssa: list[SlithIRVariable] | None = None
        self._vars_read: list[Variable | SolidityVariable] = []
        self._vars_written: list[Variable] = []
        self._state_vars_read: list[StateVariable] = []
        self._vars_read_or_written: list[Variable | SolidityVariable] = []
        self._solidity_vars_read: list[SolidityVariable] = []
        self._state_vars_written: list[StateVariable] = []
        # The state variables accessed through storage pointers are not yet in the read/write
        # sets of the function and its nodes: reading one computes the storage pointer
        # analysis (slither.pipeline sets it once the SSA is built)
        self.read_write_pending = False
        self._calls: dict[Node, list[Call]] | None = None
        self._solidity_calls: list[SolidityCall] = []
        self._low_level_calls: list[LowLevelCall] = []
        self._high_level_calls: list[tuple[Contract, HighLevelCall]] = []
        self._external_calls_as_expressions: list[CallExpression] = []
        # None: computed from the nodes when first read (see _expression_aggregates)
        self._expression_vars_read: list[Expression] | None = None
        self._expression_vars_written: list[Expression] = []
        self._expression_calls: list[CallExpression] = []
        self._modifiers: list[ModifierStatements[Function]] = []
        self._explicit_base_constructor_calls: list[ModifierStatements[Contract]] = []
        self._is_implicit_constructor = False

        self._expressions: list[Expression] | None = None
        self._slithir_operations: list[Operation] | None = None
        self._slithir_ssa_operations: list[Operation] | None = None

        self._all_expressions: list[Expression] | None = None
        self._all_slithir_operations: list[Operation] | None = None
        self._all_calls: list[Call] | None = None
        self._all_internals_calls: list[InternalCall] | None = None
        self._all_high_level_calls: list[tuple[Contract, HighLevelCall]] | None = None
        self._all_library_calls: list[LibraryCall] | None = None
        self._all_low_level_calls: list[LowLevelCall] | None = None
        self._all_solidity_calls: list[SolidityCall] | None = None
        self._all_variables_read: list[Variable | SolidityVariable] | None = None
        self._all_variables_written: list[Variable] | None = None
        self._all_state_variables_read: list[StateVariable] | None = None
        self._all_solidity_variables_read: list[SolidityVariable] | None = None
        self._all_state_variables_written: list[StateVariable] | None = None
        self._all_slithir_variables: list[NonSSAIRVariable] | None = None
        self._all_nodes: list[Node] | None = None
        self._all_bound_nodes: list[tuple[Function, Node]] | None = None
        self._all_conditional_state_variables_read: list[StateVariable] | None = None
        self._all_conditional_state_variables_read_with_loop: list[StateVariable] | None = None
        self._all_conditional_solidity_variables_read: list[SolidityVariable] | None = None
        self._all_conditional_solidity_variables_read_with_loop: list[SolidityVariable] | None = (
            None
        )
        self._all_solidity_variables_used_as_args: list[SolidityVariable] | None = None

        self._is_shadowed: bool = False
        self._shadows: bool = False

        self._reachable_from_nodes: set[ReacheableNode] = set()
        self._reachable_from_functions: set[Function] = set()
        self._all_reachable_from_functions: set[Function] | None = None

        # Constructor, fallback, State variable constructor
        self._function_type: FunctionType | None = None
        self._is_constructor: bool | None = None

        # Computed on the fly, can be True of False
        self._can_reenter: bool | None = None
        self._can_send_eth: bool | None = None

        self._nodes_ordered_dominators: list[Node] | None = None

        self._counter_nodes = 0
        # See slither/utils/control_flow_lowering.py
        self.control_flow_lowered = False

        # Memoize parameters:
        # TODO: identify all the memoize parameters and add a way to undo the memoization
        self._full_name: str | None = None
        self._signature: tuple[str, list[str], list[str]] | None = None
        self._solidity_signature: str | None = None
        self._signature_str: str | None = None
        self._canonical_name: str | None = None
        self._is_protected: bool | None = None

        self.compilation_unit: SlitherCompilationUnit = compilation_unit

        self.function_language: FunctionLanguage = (
            FunctionLanguage.Solidity if compilation_unit.is_solidity else FunctionLanguage.Vyper
        )

        self._id: int | None = None

        # To be improved with a parsing of the documentation
        self.has_documentation: bool = False

    ###################################################################################
    ###################################################################################
    # region General properties
    ###################################################################################
    ###################################################################################

    @property
    def name(self) -> str:
        """
        str: function name
        """
        if self._name == "" and self._function_type == FunctionType.CONSTRUCTOR:
            return "constructor"
        if self._name == "" and self._function_type == FunctionType.FALLBACK:
            return "fallback"
        if self._function_type == FunctionType.RECEIVE:
            return "receive"
        if self._function_type == FunctionType.CONSTRUCTOR_VARIABLES:
            return "slitherConstructorVariables"
        if self._function_type == FunctionType.CONSTRUCTOR_CONSTANT_VARIABLES:
            return "slitherConstructorConstantVariables"
        if self._name is None:
            raise SlitherException("Function name accessed before being set")
        return self._name

    @name.setter
    def name(self, new_name: str):
        self._name = new_name

    @property
    def internal_scope(self) -> list[str]:
        """
        Return a list of name representing the scope of the function
        This is used to model nested functions declared in YUL

        :return:
        """
        return self._internal_scope

    @internal_scope.setter
    def internal_scope(self, new_scope: list[str]):
        self._internal_scope = new_scope

    @property
    def full_name(self) -> str:
        """
        str: func_name(type1,type2)
        Return the function signature without the return values
        The difference between this function and solidity_function is that full_name does not translate the underlying
        type (ex: structure, contract to address, ...)
        """
        if self._full_name is None:
            name, parameters, _ = self.signature
            full_name = ".".join(self._internal_scope + [name]) + "(" + ",".join(parameters) + ")"
            self._full_name = full_name
        return self._full_name

    @property
    @abstractmethod
    def canonical_name(self) -> str:
        """
        str: contract.func_name(type1,type2)
        Return the function signature without the return values
        """
        return ""

    @property
    def contains_assembly(self) -> bool:
        """The function has an inline assembly block (a node closing one, which the IR keeps)"""
        from slither.core.cfg.node import NodeType

        return any(node.type is NodeType.ENDASSEMBLY for node in self.nodes)

    def can_reenter(self, callstack: list[Union["Function", "Variable"]] | None = None) -> bool:
        """
        Check if the function can re-enter
        Follow internal calls.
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
            for ir in self.all_slithir_operations():
                if isinstance(ir, Call) and ir.can_reenter(callstack):
                    self._can_reenter = True
                    return True
        return self._can_reenter

    def can_send_eth(self) -> bool:
        """
        Check if the function or any internal (not external) functions called by it can send eth
        :return bool:
        """
        from slither.slithir.operations import Call

        if self._can_send_eth is None:
            self._can_send_eth = False
            for ir in self.all_slithir_operations():
                if isinstance(ir, Call) and ir.can_send_eth():
                    self._can_send_eth = True
                    return True
        return self._can_send_eth

    @property
    def is_checked(self) -> bool:
        """
        Return true if the overflow are enabled by default (always in Vyper)
        """
        if not self.compilation_unit.is_solidity:
            return True
        return self.compilation_unit.solc_at_least(0, 8)

    @property
    def id(self) -> int | None:
        """
        Return the reference ID of the function, if available.

        :return:
        :rtype:
        """
        return self._id

    @id.setter
    def id(self, new_id: int) -> None:
        self._id = new_id

    @property
    @abstractmethod
    def file_scope(self) -> "FileScope":
        pass

    # endregion
    ###################################################################################
    ###################################################################################
    # region Type (FunctionType)
    ###################################################################################
    ###################################################################################

    def set_function_type(self, t: FunctionType) -> None:
        assert isinstance(t, FunctionType)
        self._function_type = t

    @property
    def function_type(self) -> FunctionType | None:
        return self._function_type

    @function_type.setter
    def function_type(self, t: FunctionType):
        self._function_type = t

    @property
    def is_constructor(self) -> bool:
        """
        bool: True if the function is the constructor
        """
        return self._function_type == FunctionType.CONSTRUCTOR

    @property
    def is_implicit_constructor(self) -> bool:
        """
        bool: True for the constructor slither adds to a contract without one that gives arguments
        to base constructors in its inheritance list (contract B is A(1) {}), to hold their calls
        """
        return self._is_implicit_constructor

    @is_implicit_constructor.setter
    def is_implicit_constructor(self, implicit: bool) -> None:
        self._is_implicit_constructor = implicit

    @property
    def is_constructor_variables(self) -> bool:
        """
        bool: True if the function is the constructor of the variables
        Slither has inbuilt functions to hold the state variables initialization
        """
        return self._function_type in [
            FunctionType.CONSTRUCTOR_VARIABLES,
            FunctionType.CONSTRUCTOR_CONSTANT_VARIABLES,
        ]

    @property
    def is_fallback(self) -> bool:
        """
            Determine if the function is the fallback function for the contract
        Returns
            (bool)
        """
        return self._function_type == FunctionType.FALLBACK

    @property
    def is_receive(self) -> bool:
        """
            Determine if the function is the receive function for the contract
        Returns
            (bool)
        """
        return self._function_type == FunctionType.RECEIVE

    # endregion
    ###################################################################################
    ###################################################################################
    # region Payable
    ###################################################################################
    ###################################################################################

    @property
    def payable(self) -> bool:
        """
        bool: True if the function is payable
        """
        return self._payable

    @payable.setter
    def payable(self, p: bool):
        self._payable = p

    # endregion
    ###################################################################################
    ###################################################################################
    # region Virtual
    ###################################################################################
    ###################################################################################

    @property
    def is_virtual(self) -> bool:
        """
        Note for Solidity < 0.6.0 it will always be false
        bool: True if the function is virtual
        """
        return self._virtual

    @is_virtual.setter
    def is_virtual(self, v: bool):
        self._virtual = v

    @property
    def is_override(self) -> bool:
        """
        Note for Solidity < 0.6.0 it will always be false
        bool: True if the function overrides a base function
        """
        return len(self._overrides) > 0

    @property
    def overridden_by(self) -> list["FunctionContract"]:
        """
        List["FunctionContract"]: List of functions in child contracts that override this function
        This may include distinct instances of the same function due to inheritance
        """
        return self._overridden_by

    @property
    def overrides(self) -> list["FunctionContract"]:
        """
        List["FunctionContract"]: List of functions in parent contracts that this function overrides
        This may include distinct instances of the same function due to inheritance
        """
        return self._overrides

    # endregion
    ###################################################################################
    ###################################################################################
    # region Visibility
    ###################################################################################
    ###################################################################################

    @property
    def visibility(self) -> Visibility:
        assert self._visibility is not None
        return self._visibility

    @visibility.setter
    def visibility(self, v: Visibility | str) -> None:
        """A string visibility is deprecated: pass a Visibility"""
        self._visibility = member_of(Visibility, v)

    def set_visibility(self, v: Visibility | str) -> None:
        """A string visibility is deprecated: pass a Visibility"""
        self._visibility = member_of(Visibility, v)

    @property
    def view(self) -> bool:
        """
        bool: True if the function is declared as view
        """
        return self._view

    @view.setter
    def view(self, v: bool):
        self._view = v

    @property
    def pure(self) -> bool:
        """
        bool: True if the function is declared as pure
        """
        return self._pure

    @pure.setter
    def pure(self, p: bool):
        self._pure = p

    @property
    def is_shadowed(self) -> bool:
        return self._is_shadowed

    @is_shadowed.setter
    def is_shadowed(self, is_shadowed):
        self._is_shadowed = is_shadowed

    @property
    def shadows(self) -> bool:
        return self._shadows

    @shadows.setter
    def shadows(self, _shadows: bool):
        self._shadows = _shadows

    # endregion
    ###################################################################################
    ###################################################################################
    # region Function's body
    ###################################################################################
    ###################################################################################

    @property
    def is_implemented(self) -> bool:
        """
        bool: True if the function is implemented
        """
        return self._is_implemented is True

    @is_implemented.setter
    def is_implemented(self, is_impl: bool):
        self._is_implemented = is_impl

    @property
    def is_empty(self) -> bool | None:
        """
        bool: True if the function is empty, None if the function is an interface
        """
        return self._is_empty

    @is_empty.setter
    def is_empty(self, empty: bool):
        self._is_empty = empty

    # endregion
    ###################################################################################
    ###################################################################################
    # region Nodes
    ###################################################################################
    ###################################################################################

    @property
    def nodes(self) -> list["Node"]:
        """
        list(Node): List of the nodes
        """
        return list(self._nodes)

    @nodes.setter
    def nodes(self, nodes: list["Node"]):
        self._nodes = nodes

    @property
    def entry_point(self) -> Optional["Node"]:
        """
        Node: Entry point of the function
        """
        return self._entry_point

    @entry_point.setter
    def entry_point(self, node: "Node"):
        self._entry_point = node

    @property
    def ssa_links(self) -> "SSALinks":
        """What the SSA of this function receives from other functions (each function object
        is its own binding)."""
        if self._ssa_links is None:
            from slither.slithir.utils.ssa_form import SSALinks

            self._ssa_links = SSALinks()
        return self._ssa_links

    @ssa_links.setter
    def ssa_links(self, links: "SSALinks") -> None:
        self._ssa_links = links

    def add_node(self, node: "Node") -> None:
        if not self._entry_point:
            self._entry_point = node
        self._nodes.append(node)

    @property
    def nodes_ordered_dominators(self) -> list["Node"]:
        # TODO: does not work properly; most likely due to modifier call
        # This will not work for modifier call that lead to multiple nodes
        if self._nodes_ordered_dominators is None:
            self._nodes_ordered_dominators = []
            if self.entry_point:
                self._compute_nodes_ordered_dominators(self.entry_point)

            for node in self.nodes:
                if node not in self._nodes_ordered_dominators:
                    self._compute_nodes_ordered_dominators(node)

        return self._nodes_ordered_dominators

    def _compute_nodes_ordered_dominators(self, node: "Node"):
        assert self._nodes_ordered_dominators is not None
        if node in self._nodes_ordered_dominators:
            return
        self._nodes_ordered_dominators.append(node)
        for dom in node.dominance_exploration_ordered:
            self._compute_nodes_ordered_dominators(dom)

    # endregion
    ###################################################################################
    ###################################################################################
    # region Parameters
    ###################################################################################
    ###################################################################################

    @property
    def parameters(self) -> list["LocalVariable"]:
        """
        list(LocalVariable): List of the parameters
        """
        return list(self._parameters)

    @property
    def default_argument_nodes(self) -> list["Node"]:
        """The default values of the trailing parameters (Vyper), lowered into IR: one RETURN
        node each, outside the CFG. An internal call evaluates the defaults it lacks at the
        call site; the dispatcher of an external call runs these nodes, left to right."""
        from slither.core.cfg.node import Node, NodeType

        if self._default_argument_nodes is None:
            nodes = []
            for expression in self._default_args_as_expressions:
                node = Node(NodeType.RETURN, -1, self, self.file_scope)
                node.set_function(self)
                node.add_expression(expression)
                node.slithir_generation()
                nodes.append(node)
            self._default_argument_nodes = nodes
        return self._default_argument_nodes

    def add_parameters(self, p: "LocalVariable") -> None:
        self._parameters.append(p)

    @property
    def parameters_ssa(self) -> list["LocalIRVariable"]:
        """
        list(LocalIRVariable): List of the parameters (SSA form)
        """
        return list(self._parameters_ssa)

    def add_parameter_ssa(self, var: "LocalIRVariable") -> None:
        self._parameters_ssa.append(var)

    def parameters_src(self) -> SourceMapping:
        return self._parameters_src

    # endregion
    ###################################################################################
    ###################################################################################
    # region Return values
    ###################################################################################
    ###################################################################################

    @property
    def return_type(self) -> list[Type] | None:
        """
        Return the list of return type
        If no return, return None
        """
        returns = self.returns
        if returns:
            return [_variable_type(r) for r in returns]
        return None

    def returns_src(self) -> SourceMapping:
        return self._returns_src

    @property
    def type(self) -> list[Type] | None:
        """
        Return the list of return type
        If no return, return None
        Alias of return_type
        """
        return self.return_type

    @property
    def returns(self) -> list["LocalVariable"]:
        """
        list(LocalVariable): List of the return variables
        """
        return list(self._returns)

    def add_return(self, r: "LocalVariable") -> None:
        self._returns.append(r)

    @property
    def returns_ssa(self) -> list["LocalIRVariable"]:
        """
        list(LocalIRVariable): List of the return variables (SSA form)
        """
        return list(self._returns_ssa)

    def add_return_ssa(self, var: "LocalIRVariable") -> None:
        self._returns_ssa.append(var)

    # endregion
    ###################################################################################
    ###################################################################################
    # region Modifiers
    ###################################################################################
    ###################################################################################

    @property
    def modifiers(self) -> list["Function"]:
        """
        list(Modifier): List of the modifiers this binding runs, in the contract it runs in
        (constructor's calls of base contracts are in explicit_base_constructor_calls)

        """
        return [self.modifier_of(c) for c in self._modifiers]

    def modifier_of(self, statement: "ModifierStatements[Function]") -> "Function":
        """The modifier a modifier statement of this binding's body invokes in this binding: the
        target of the statement's modifier call (statement.modifier before the IR exists)."""
        from slither.core.declarations.modifier import Modifier

        for call in self.calls_at(statement.nodes[-1]):
            target = call.target
            if isinstance(target, Modifier):
                return target
        return statement.modifier

    def add_modifier(self, modif: "ModifierStatements[Function]") -> None:
        self._modifiers.append(modif)

    @property
    def modifiers_statements(self) -> list["ModifierStatements[Function]"]:
        """
        list(ModifierCall): List of the modifiers call (include expression and irs)
        """
        return list(self._modifiers)

    @property
    def explicit_base_constructor_calls(self) -> list["Function"]:
        """
        list(Function): List of the base constructors called explicitly by this presumed constructor definition.

                        Base constructors implicitly or explicitly called by the contract definition will not be
                        included.
        """
        # This is a list of contracts internally, so we convert it to a list of constructor functions.
        constructors = [
            c.modifier.constructors_declared for c in self._explicit_base_constructor_calls
        ]
        return [c for c in constructors if c is not None]

    @property
    def explicit_base_constructor_calls_statements(self) -> list["ModifierStatements[Contract]"]:
        """
        list(ModifierCall): List of the base constructors called explicitly by this presumed constructor definition.

        """
        # This is a list of contracts internally, so we convert it to a list of constructor functions.
        return list(self._explicit_base_constructor_calls)

    def add_explicit_base_constructor_calls_statements(
        self, modif: "ModifierStatements[Contract]"
    ) -> None:
        self._explicit_base_constructor_calls.append(modif)

    # endregion
    ###################################################################################
    ###################################################################################
    # region Variables
    ###################################################################################
    ###################################################################################

    @property
    def variables(self) -> list[LocalVariable]:
        """
        Return all local variables
        Include parameters and return values
        """
        return list(self._variables.values())

    @property
    def local_variables(self) -> list[LocalVariable]:
        """
        Return all local variables (dont include parameters and return values)
        """
        excluded = {*self.returns, *self.parameters}
        return [v for v in dict.fromkeys(self.variables) if v not in excluded]

    @property
    def variables_as_dict(self) -> dict[str, LocalVariable]:
        return self._variables

    @property
    def variables_read(self) -> list[Union["Variable", SolidityVariable]]:
        """
        list(Variable): Variables read (local/state/solidity)
        """
        if self.read_write_pending:
            self.complete_read_write()
        return list(self._vars_read)

    @property
    def variables_written(self) -> list["Variable"]:
        """
        list(Variable): Variables written (local/state/solidity)
        """
        if self.read_write_pending:
            self.complete_read_write()
        return list(self._vars_written)

    @property
    def state_variables_read(self) -> list["StateVariable"]:
        """
        list(StateVariable): State variables read
        """
        if self.read_write_pending:
            self.complete_read_write()
        return list(self._state_vars_read)

    @property
    def solidity_variables_read(self) -> list["SolidityVariable"]:
        """
        list(SolidityVariable): Solidity variables read
        """
        return list(self._solidity_vars_read)

    @property
    def state_variables_written(self) -> list["StateVariable"]:
        """
        list(StateVariable): State variables written
        """
        if self.read_write_pending:
            self.complete_read_write()
        return list(self._state_vars_written)

    @property
    def variables_read_or_written(self) -> list[Union["Variable", SolidityVariable]]:
        """
        list(Variable): Variables read or written (local/state/solidity)
        """
        if self.read_write_pending:
            self.complete_read_write()
        return list(self._vars_read_or_written)

    @property
    def variables_read_as_expression(self) -> list["Expression"]:
        """Deprecated: the expressions of the variables read (read variables_read)"""
        warn_deprecated("Function.variables_read_as_expression", "variables_read")
        return self._expression_aggregates()[0]

    @property
    def variables_written_as_expression(self) -> list["Expression"]:
        """Deprecated: the expressions of the variables written (read variables_written)"""
        warn_deprecated("Function.variables_written_as_expression", "variables_written")
        return self._expression_aggregates()[1]

    @property
    def slithir_variables(self) -> list["NonSSAIRVariable"]:
        """
        Temporary and Reference Variables (not SSA form)
        """

        return list(self._slithir_variables)

    # endregion
    ###################################################################################
    ###################################################################################
    # region Calls
    ###################################################################################
    ###################################################################################

    @property
    def has_own_body(self) -> bool:
        """Whether the nodes, variables and IR are this object's own, False for a binding
        sharing the body of its declaration (slither.core.declarations.bound)."""
        return True

    @property
    def body_function(self) -> "Function":
        """The function holding the body this one runs: itself, or the declaration of a
        binding. Its nodes, IR variables and locals name it (`node.function`)."""
        return self if self.has_own_body else self.function

    @property
    def function(self) -> "Function":
        """The declaration this binding runs (itself, unless it is an inherited copy)."""
        return self

    def _calls_by_node(self) -> "dict[Node, list[Call]]":
        if self._calls is None:
            from slither.core.declarations.binding import call_of

            calls: dict[Node, list[Call]] = {}
            for node in self.nodes:
                found = [call for ir in node.irs if (call := call_of(self, ir)) is not None]
                if found:
                    calls[node] = found
            self._calls = calls
        return self._calls

    @property
    def calls(self) -> list["Call"]:
        """The calls of this binding, in node and IR order (slither.core.declarations.binding)"""
        return [call for calls in self._calls_by_node().values() for call in calls]

    def calls_at(self, node: "Node") -> list["Call"]:
        """The calls of this binding at node, in IR order."""
        return list(self._calls_by_node().get(node, ()))

    def operations_at(self, node: "Node") -> list["Operation"]:
        """The operations of node (of this binding's body) and of the functions its internal
        calls reach in this binding, recursively (all_slithir_operations)."""
        from slither.core.declarations.binding import CallKind

        operations = list(node.irs)
        for call in self.calls_at(node):
            callee = call.inline_callee
            if call.kind is CallKind.INTERNAL and callee is not None:
                operations += callee.all_slithir_operations()
        return operations

    def all_calls(self) -> list["Call"]:
        """The calls of this binding and of the functions it reaches through internal and
        library calls and modifiers (see _explore_functions)."""
        if self._all_calls is None:
            self._all_calls = self._explore_functions(lambda x: x.calls)
        return self._all_calls

    @property
    def internal_calls(self) -> list["InternalCall"]:
        """The internal call operations (to functions and modifiers), in IR order"""
        from slither.slithir.operations import InternalCall

        return [c.operation for c in self.calls if isinstance(c.operation, InternalCall)]

    @property
    def solidity_calls(self) -> list["SolidityCall"]:
        """
        list(SolidityCall): List of IR operations for Solidity calls
        """
        return list(self._solidity_calls)

    @property
    def high_level_calls(self) -> list[tuple["Contract", "HighLevelCall"]]:
        """
        list(Tuple(Contract, "HighLevelCall")): List of call target contract and IR of the high level call
        A variable is called in case of call to a public state variable
        Include library calls

        Deprecated: use `calls` (kinds EXTERNAL and LIBRARY, `Call.target_contract`).
        """
        _warn_deprecated("Function.high_level_calls", "Function.calls")
        return list(self._high_level_calls)

    @property
    def library_calls(self) -> list["LibraryCall"]:
        """The library call operations, in IR order"""
        from slither.slithir.operations import LibraryCall

        return [c.operation for c in self.calls if isinstance(c.operation, LibraryCall)]

    @property
    def low_level_calls(self) -> list["LowLevelCall"]:
        """
        list(LowLevelCall): List of IR operations for low level calls
        A low level call is defined by
        - the variable called
        - the name of the function (call/delegatecall/callcode)
        """
        return list(self._low_level_calls)

    @property
    def external_calls_as_expressions(self) -> list["CallExpression"]:
        """
        Deprecated: list(ExpressionCall): List of message calls (that creates a transaction)
        """
        warn_deprecated("Function.external_calls_as_expressions", "high_level_calls")
        return list(self._expression_aggregates()[3])

    # endregion
    ###################################################################################
    ###################################################################################
    # region Expressions
    ###################################################################################
    ###################################################################################

    @property
    def calls_as_expressions(self) -> list["CallExpression"]:
        """Deprecated: the call expressions (read the call operations)"""
        warn_deprecated("Function.calls_as_expressions", "slithir_operations")
        return self._expression_aggregates()[2]

    @property
    def expressions(self) -> list["Expression"]:
        """
        list(Expression): List of the expressions
        """
        if self._expressions is None:
            expressionss = [n.expression for n in self.nodes]
            expressions = [e for e in expressionss if e]
            self._expressions = expressions
        return self._expressions

    @property
    def return_values(self) -> list["SlithIRVariable"]:
        """
        list(Return Values): List of the return values
        """
        from slither.core.cfg.node import NodeType
        from slither.slithir.operations import Return
        from slither.slithir.variables import Constant

        if self._return_values is None:
            return_values = []
            returns = [n for n in self.nodes if n.type == NodeType.RETURN]
            [return_values.extend(ir.values) for node in returns for ir in node.irs_of(Return)]
            self._return_values = list(
                dict.fromkeys(x for x in return_values if not isinstance(x, Constant))
            )
        return self._return_values

    @property
    def return_values_ssa(self) -> list["SlithIRVariable"]:
        """
        list(Return Values in SSA form): List of the return values in ssa form
        """
        from slither.core.cfg.node import NodeType
        from slither.slithir.operations import Return
        from slither.slithir.variables import Constant

        if self._return_values_ssa is None:
            return_values_ssa = []
            returns = [n for n in self.nodes if n.type == NodeType.RETURN]
            [
                return_values_ssa.extend(ir.values)
                for node in returns
                for ir in node.irs_ssa_of(Return)
            ]
            self._return_values_ssa = list(
                {x for x in return_values_ssa if not isinstance(x, Constant)}
            )
        return self._return_values_ssa

    # endregion
    ###################################################################################
    ###################################################################################
    # region SlithIR
    ###################################################################################
    ###################################################################################

    @property
    def slithir_operations(self) -> list["Operation"]:
        """
        list(Operation): List of the slithir operations
        """
        if self._slithir_operations is None:
            operationss = [n.irs for n in self.nodes]
            operations = [item for sublist in operationss for item in sublist if item]
            self._slithir_operations = operations
        return self._slithir_operations

    @property
    def slithir_ssa_operations(self) -> list["Operation"]:
        """
        list(Operation): List of the slithir operations (SSA)
        """
        if self._slithir_ssa_operations is None:
            operationss = [n.irs_ssa for n in self.nodes]
            operations = [item for sublist in operationss for item in sublist if item]
            self._slithir_ssa_operations = operations
        return self._slithir_ssa_operations

    def irs_of[T: Operation](self, kind: builtins.type[T]) -> list[T]:
        """The operations of the nodes' `irs` that are instances of `kind`, in node order"""
        return [ir for node in self.nodes for ir in node.irs_of(kind)]

    # endregion
    ###################################################################################
    ###################################################################################
    # region Signature
    ###################################################################################
    ###################################################################################

    @property
    def solidity_signature(self) -> str:
        """
        Return a signature following the Solidity Standard
        Contract and converted into address

        It might still keep internal types (ex: structure name) for internal functions.
        The reason is that internal functions allows recursive structure definition, which
        can't be converted following the Solidity stand ard

        :return: the solidity signature
        """
        if self._solidity_signature is None:
            parameters = [
                convert_type_for_solidity_signature_to_string(_variable_type(x))
                for x in self.parameters
            ]
            self._solidity_signature = self.name + "(" + ",".join(parameters) + ")"
        return self._solidity_signature

    @property
    def signature(self) -> tuple[str, list[str], list[str]]:
        """
        (str, list(str), list(str)): Function signature as
        (name, list parameters type, list return values type)
        """
        # FIXME memoizing this function is not working properly for vyper
        return (
            self.name,
            [str(x.type) for x in self.parameters],
            [str(x.type) for x in self.returns],
        )

    @property
    def signature_str(self) -> str:
        """
        str: func_name(type1,type2) returns (type3)
        Return the function signature as a str (contains the return values)
        """
        if self._signature_str is None:
            name, parameters, returnVars = self.signature
            self._signature_str = (
                name + "(" + ",".join(parameters) + ") returns(" + ",".join(returnVars) + ")"
            )
        return self._signature_str

    # endregion
    ###################################################################################
    ###################################################################################
    # region Functions
    ###################################################################################
    ###################################################################################

    @property
    @abstractmethod
    def functions_shadowed(self) -> list["Function"]:
        pass

    # endregion
    ###################################################################################
    ###################################################################################
    # region Reachable
    ###################################################################################
    ###################################################################################

    @property
    def reachable_from_nodes(self) -> set[ReacheableNode]:
        """
        Return
            ReacheableNode
        """
        return self._reachable_from_nodes

    @property
    def reachable_from_functions(self) -> set["Function"]:
        return self._reachable_from_functions

    @property
    def all_reachable_from_functions(self) -> set["Function"]:
        """
        Give the recursive version of reachable_from_functions (all the functions that lead to call self in the CFG)
        """
        if self._all_reachable_from_functions is None:
            functions: set[Function] = set()

            new_functions = self.reachable_from_functions
            # iterate until we have are finding new functions
            while new_functions and not new_functions.issubset(functions):
                functions = functions.union(new_functions)
                # Use a temporary set, because we iterate over new_functions
                new_functionss: set[Function] = set()
                for f in new_functions:
                    new_functionss = new_functionss.union(f.reachable_from_functions)
                new_functions = new_functionss - functions

            self._all_reachable_from_functions = functions
        return self._all_reachable_from_functions

    def add_reachable_from_node(self, n: "Node", ir: "Operation", caller: "Function") -> None:
        """Record that caller (a binding) reaches this function through ir at n."""
        self._reachable_from_nodes.add(ReacheableNode(n, ir))
        self._reachable_from_functions.add(caller)

    # endregion
    ###################################################################################
    ###################################################################################
    # region Recursive getters
    ###################################################################################
    ###################################################################################

    def _explore_functions(self, f_new_values: Callable[["Function"], list[_T]]) -> list[_T]:
        """The values of the function and of the functions it reaches through internal and
        library calls and modifiers, without duplicates.

        Functions are explored breadth-first in call order and the values keep their first
        position, so the result does not depend on object hashes (it is the same in every run).
        """
        from slither.core.declarations.binding import CallKind

        values: dict[_T, None] = {}
        explored: dict[Function, None] = {self: None}
        to_explore: list[Function] = [self]
        for f in to_explore:
            values.update(dict.fromkeys(f_new_values(f)))
            calls = f.calls
            # Internal calls first, then library calls (the order of the first values)
            callees = [c.inline_callee for c in calls if c.kind is CallKind.INTERNAL]
            callees += [c.inline_callee for c in calls if c.kind is CallKind.LIBRARY]
            for callee in [*callees, *f.modifiers]:
                if isinstance(callee, Function) and callee not in explored:
                    explored[callee] = None
                    to_explore.append(callee)
        return list(values)

    def all_variables_read(self) -> list[Union["Variable", SolidityVariable]]:
        """recursive version of variables_read"""
        if self._all_variables_read is None:
            self._all_variables_read = self._explore_functions(lambda x: x.variables_read)
        return self._all_variables_read

    def all_variables_written(self) -> list["Variable"]:
        """recursive version of variables_written"""
        if self._all_variables_written is None:
            self._all_variables_written = self._explore_functions(lambda x: x.variables_written)
        return self._all_variables_written

    def all_state_variables_read(self) -> list["StateVariable"]:
        """
        recursive version of variables_read
        Reads through storage parameters of the callees are attributed with the arguments
        of each call site (see slither.analyses.storage_pointer)
        """
        from slither.analyses.storage_pointer import (
            context_free_state_variables_read,
            transitive_state_variables_read,
        )

        if self._all_state_variables_read is None:
            read = self._explore_functions(context_free_state_variables_read)
            read += self.state_variables_read
            read += transitive_state_variables_read(self)
            self._all_state_variables_read = list(dict.fromkeys(read))
        return self._all_state_variables_read

    def all_solidity_variables_read(self) -> list[SolidityVariable]:
        """recursive version of solidity_read"""
        if self._all_solidity_variables_read is None:
            self._all_solidity_variables_read = self._explore_functions(
                lambda x: x.solidity_variables_read
            )
        return self._all_solidity_variables_read

    def all_slithir_variables(self) -> list["NonSSAIRVariable"]:
        """recursive version of slithir_variables"""
        if self._all_slithir_variables is None:
            self._all_slithir_variables = self._explore_functions(lambda x: x.slithir_variables)
        return self._all_slithir_variables

    def all_nodes(self) -> list["Node"]:
        """recursive version of nodes"""
        if self._all_nodes is None:
            self._all_nodes = self._explore_functions(lambda x: x.nodes)
        return self._all_nodes

    def all_bound_nodes(self) -> list[tuple["Function", "Node"]]:
        """all_nodes with the binding each node runs in: this binding, then the bindings its
        internal and library calls and modifiers reach (a node of a shared body runs in each
        binding of it)"""
        if self._all_bound_nodes is None:
            self._all_bound_nodes = self._explore_functions(
                lambda x: [(x, node) for node in x.nodes]
            )
        return self._all_bound_nodes

    def all_expressions(self) -> list["Expression"]:
        """recursive version of variables_read"""
        if self._all_expressions is None:
            self._all_expressions = self._explore_functions(lambda x: x.expressions)
        return self._all_expressions

    def all_slithir_operations(self) -> list["Operation"]:
        if self._all_slithir_operations is None:
            self._all_slithir_operations = self._explore_functions(lambda x: x.slithir_operations)
        return self._all_slithir_operations

    def all_state_variables_written(self) -> list[StateVariable]:
        """
        recursive version of variables_written
        Writes through storage parameters of the callees are attributed with the arguments
        of each call site (see slither.analyses.storage_pointer)
        """
        from slither.analyses.storage_pointer import (
            context_free_state_variables_written,
            transitive_state_variables_written,
        )

        if self._all_state_variables_written is None:
            written = self._explore_functions(context_free_state_variables_written)
            written += self.state_variables_written
            written += transitive_state_variables_written(self)
            self._all_state_variables_written = list(dict.fromkeys(written))
        return self._all_state_variables_written

    def all_internal_calls(self) -> list["InternalCall"]:
        """recursive version of internal_calls"""
        if self._all_internals_calls is None:
            self._all_internals_calls = self._explore_functions(lambda x: x.internal_calls)
        return self._all_internals_calls

    def all_low_level_calls(self) -> list["LowLevelCall"]:
        """recursive version of low_level calls"""
        if self._all_low_level_calls is None:
            self._all_low_level_calls = self._explore_functions(lambda x: x.low_level_calls)
        return self._all_low_level_calls

    def all_high_level_calls(self) -> list[tuple["Contract", "HighLevelCall"]]:
        """recursive version of high_level calls

        Deprecated: use `all_calls` (kinds EXTERNAL and LIBRARY, `Call.target_contract`).
        """
        _warn_deprecated("Function.all_high_level_calls", "Function.all_calls")
        return self._all_high_level_call_pairs()

    def _all_high_level_call_pairs(self) -> list[tuple["Contract", "HighLevelCall"]]:
        """all_high_level_calls without the deprecation warning, for the deprecated callers"""
        if self._all_high_level_calls is None:
            self._all_high_level_calls = self._explore_functions(
                lambda x: list(x._high_level_calls)
            )
        return self._all_high_level_calls

    def all_library_calls(self) -> list["LibraryCall"]:
        """recursive version of library calls"""
        if self._all_library_calls is None:
            self._all_library_calls = self._explore_functions(lambda x: x.library_calls)
        return self._all_library_calls

    def all_solidity_calls(self) -> list["SolidityCall"]:
        """recursive version of solidity calls"""
        if self._all_solidity_calls is None:
            self._all_solidity_calls = self._explore_functions(lambda x: x.solidity_calls)
        return self._all_solidity_calls

    @staticmethod
    def _explore_func_cond_read(func: "Function", include_loop: bool) -> list["StateVariable"]:
        ret = [n.state_variables_read for n in func.nodes if n.is_conditional(include_loop)]
        return [item for sublist in ret for item in sublist]

    def all_conditional_state_variables_read(self, include_loop=True) -> list["StateVariable"]:
        """
        Return the state variable used in a condition

        Over approximate and also return index access
        It won't work if the variable is assigned to a temp variable
        """
        if include_loop:
            if self._all_conditional_state_variables_read_with_loop is None:
                self._all_conditional_state_variables_read_with_loop = self._explore_functions(
                    lambda x: self._explore_func_cond_read(x, include_loop)
                )
            return self._all_conditional_state_variables_read_with_loop
        if self._all_conditional_state_variables_read is None:
            self._all_conditional_state_variables_read = self._explore_functions(
                lambda x: self._explore_func_cond_read(x, include_loop)
            )
        return self._all_conditional_state_variables_read

    @staticmethod
    def _solidity_variable_in_binary(node: "Node") -> list[SolidityVariable]:
        from slither.slithir.operations.binary import Binary

        ret: list[Any] = []
        for ir in node.irs_of(Binary):
            ret += ir.read
        return [var for var in ret if isinstance(var, SolidityVariable)]

    @staticmethod
    def _explore_func_conditional(
        func: "Function",
        f: Callable[["Node"], list[SolidityVariable]],
        include_loop: bool,
    ) -> list[SolidityVariable]:
        ret = [f(n) for n in func.nodes if n.is_conditional(include_loop)]
        return [item for sublist in ret for item in sublist]

    def all_conditional_solidity_variables_read(
        self, include_loop: bool = True
    ) -> list[SolidityVariable]:
        """
        Return the Solidity variables directly used in a condition

        Use of the IR to filter index access
        Assumption: the solidity vars are used directly in the conditional node
        It won't work if the variable is assigned to a temp variable
        """
        if include_loop:
            if self._all_conditional_solidity_variables_read_with_loop is None:
                self._all_conditional_solidity_variables_read_with_loop = self._explore_functions(
                    lambda x: self._explore_func_conditional(
                        x, self._solidity_variable_in_binary, include_loop
                    )
                )
            return self._all_conditional_solidity_variables_read_with_loop

        if self._all_conditional_solidity_variables_read is None:
            self._all_conditional_solidity_variables_read = self._explore_functions(
                lambda x: self._explore_func_conditional(
                    x, self._solidity_variable_in_binary, include_loop
                )
            )
        return self._all_conditional_solidity_variables_read

    @staticmethod
    def _solidity_variable_in_internal_calls(node: "Node") -> list[SolidityVariable]:
        from slither.slithir.operations.internal_call import InternalCall

        ret: list[Any] = []
        for ir in node.irs_of(InternalCall):
            ret += ir.read
        return [var for var in ret if isinstance(var, SolidityVariable)]

    @staticmethod
    def _explore_func_nodes(
        func: "Function", f: Callable[["Node"], list[SolidityVariable]]
    ) -> list[SolidityVariable]:
        ret = [f(n) for n in func.nodes]
        return [item for sublist in ret for item in sublist]

    def all_solidity_variables_used_as_args(self) -> list[SolidityVariable]:
        """
        Return the Solidity variables directly used in a call

        Use of the IR to filter index access
        Used to catch check(msg.sender)
        """
        if self._all_solidity_variables_used_as_args is None:
            self._all_solidity_variables_used_as_args = self._explore_functions(
                lambda x: self._explore_func_nodes(x, self._solidity_variable_in_internal_calls)
            )
        return self._all_solidity_variables_used_as_args

    # endregion
    ###################################################################################
    ###################################################################################
    # region Visitor
    ###################################################################################
    ###################################################################################

    def apply_visitor(
        self, Visitor: Callable[["Expression"], _ExpressionVisitorWithResult]
    ) -> list[Any]:
        """
            Apply a visitor to all the function expressions
        Args:
            Visitor: slither.visitors
        Returns
            list(): results of the visit
        """
        expressions = self.expressions
        v = [Visitor(e).result() for e in expressions]
        return [item for sublist in v for item in sublist]

    # endregion
    ###################################################################################
    ###################################################################################
    # region Getters from/to object
    ###################################################################################
    ###################################################################################

    def get_local_variable_from_name(self, variable_name: str) -> LocalVariable | None:
        """
            Return a local variable from a name

        Args:
            variable_name (str): name of the variable
        Returns:
            LocalVariable
        """
        return next((v for v in self.variables if v.name == variable_name), None)

    # endregion
    ###################################################################################
    ###################################################################################
    # region Export
    ###################################################################################
    ###################################################################################

    def cfg_to_dot(self, filename: str):
        """
            Export the function to a dot file
        Args:
            filename (str)
        """
        with open(filename, "w", encoding="utf8") as f:
            f.write("digraph{\n")
            for node in self.nodes:
                f.write(f'{node.node_id}[label="{node!s}"];\n')
                for son in node.sons:
                    f.write(f"{node.node_id}->{son.node_id};\n")

            f.write("}\n")

    def dominator_tree_to_dot(self, filename: str):
        """
            Export the dominator tree of the function to a dot file
        Args:
            filename (str)
        """

        def description(node):
            desc = f"{node}\n"
            desc += f"id: {node.node_id}"
            if node.dominance_frontier:
                desc += f"\ndominance frontier: {[n.node_id for n in node.dominance_frontier]}"
            return desc

        with open(filename, "w", encoding="utf8") as f:
            f.write("digraph{\n")
            for node in self.nodes:
                f.write(f'{node.node_id}[label="{description(node)}"];\n')
                if node.immediate_dominator:
                    f.write(f"{node.immediate_dominator.node_id}->{node.node_id};\n")

            f.write("}\n")

    def slithir_cfg_to_dot(self, filename: str):
        """
        Export the CFG to a DOT file. The nodes includes the Solidity expressions and the IRs
        :param filename:
        :return:
        """
        content = self.slithir_cfg_to_dot_str()
        with open(filename, "w", encoding="utf8") as f:
            f.write(content)

    def slithir_cfg_to_dot_str(self, skip_expressions: bool = False) -> str:
        """
        Export the CFG to a DOT format. The nodes includes the Solidity expressions and the IRs
        :return: the DOT content
        :rtype: str
        """
        from slither.core.cfg.node import NodeType

        content = ""
        content += "digraph{\n"
        for node in self.nodes:
            label = f"Node Type: {node.type.value} {node.node_id}\n"
            if node.expression and not skip_expressions:
                label += f"\nEXPRESSION:\n{node.expression}\n"
            if node.irs and not skip_expressions:
                label += "\nIRs:\n" + "\n".join([str(ir) for ir in node.irs])
            content += f'{node.node_id}[label="{label}"];\n'
            if node.type in [NodeType.IF, NodeType.IFLOOP]:
                true_node = node.son_true
                if true_node:
                    content += f'{node.node_id}->{true_node.node_id}[label="True"];\n'
                false_node = node.son_false
                if false_node:
                    content += f'{node.node_id}->{false_node.node_id}[label="False"];\n'
            else:
                for son in node.sons:
                    content += f"{node.node_id}->{son.node_id};\n"

        content += "}\n"
        return content

    # endregion
    ###################################################################################
    ###################################################################################
    # region Summary information
    ###################################################################################
    ###################################################################################

    def is_reading(self, variable: "Variable") -> bool:
        """
            Check if the function reads the variable
        Args:
            variable (Variable):
        Returns:
            bool: True if the variable is read
        """
        return variable in self.variables_read

    def is_reading_in_conditional_node(self, variable: "Variable") -> bool:
        """
            Check if the function reads the variable in a IF node
        Args:
            variable (Variable):
        Returns:
            bool: True if the variable is read
        """
        variables_reads = [n.variables_read for n in self.nodes if n.contains_if()]
        variables_read = [item for sublist in variables_reads for item in sublist]
        return variable in variables_read

    def is_reading_in_require_or_assert(self, variable: "Variable") -> bool:
        """
            Check if the function reads the variable in an require or assert
        Args:
            variable (Variable):
        Returns:
            bool: True if the variable is read
        """
        variables_reads = [n.variables_read for n in self.nodes if n.contains_require_or_assert()]
        variables_read = [item for sublist in variables_reads for item in sublist]
        return variable in variables_read

    def is_writing(self, variable: "Variable") -> bool:
        """
            Check if the function writes the variable
        Args:
            variable (Variable):
        Returns:
            bool: True if the variable is written
        """
        return variable in self.variables_written

    @abstractmethod
    def get_summary(
        self,
    ) -> (
        tuple[str, str, str, list[str], list[str], list[str], list[str], list[str]]
        | tuple[str, str, str, list[str], list[str], list[str], list[str], list[str], int]
    ):
        """
        FunctionContract adds the cyclomatic complexity as a last element
        """

    def is_protected(self) -> bool:
        """
            Determine if the function is protected by a check on msg.sender

            A constructor is protected, and so is a function with an onlyOwner modifier.
            Otherwise the function is protected when an arbitrary caller cannot complete it:
            every path reverts on a condition comparing msg.sender, or a value returned from
            it (`_msgSender()`), with an address in storage, an immutable or a constant
            (see slither.analyses.access_control). Passing msg.sender to a call is not a check.
        Returns
            (bool)
        """
        from slither.analyses.access_control import is_caller_restricted

        if self._is_protected is None:
            if self.is_constructor or "onlyOwner" in [m.name for m in self.modifiers]:
                self._is_protected = True
            else:
                self._is_protected = is_caller_restricted(self)
        return self._is_protected

    @property
    def is_reentrant(self) -> bool:
        """
        Determine if the function can be re-entered
        """
        reentrancy_modifier = "nonReentrant"

        if self.function_language == FunctionLanguage.Vyper:
            # Vyper >= 0.4: a single lock guards every @nonreentrant function
            reentrancy_modifier = "nonreentrant"

        # TODO: compare with hash of known nonReentrant modifier instead of the name
        if reentrancy_modifier in [m.name for m in self.modifiers]:
            return False

        if self.visibility in ["public", "external"]:
            return True

        # If it's an internal function, check if all its entry points have the nonReentrant modifier
        all_entry_points = [
            f for f in self.all_reachable_from_functions if f.visibility in ["public", "external"]
        ]
        if not all_entry_points:
            return True
        return not all(
            reentrancy_modifier in [m.name for m in f.modifiers] for f in all_entry_points
        )

    # endregion
    ###################################################################################
    ###################################################################################
    # region Analyses
    ###################################################################################
    ###################################################################################

    def _expression_aggregates(
        self,
    ) -> tuple[
        list["Expression"], list["Expression"], list["CallExpression"], list["CallExpression"]
    ]:
        """The deprecated *_as_expression(s) views of the nodes: the variables read and
        written, the calls and the external calls, computed when first read"""
        if self._expression_vars_read is None:
            uses = [node._expression_uses() for node in self.nodes]
            self._expression_vars_written = _distinct_by_text(
                list(dict.fromkeys(e for node_uses in uses for e in node_uses[1]))
            )
            self._expression_vars_read = _distinct_by_text([e for u in uses for e in u[0]])
            self._expression_calls = list(dict.fromkeys(e for u in uses for e in u[2]))
            self._external_calls_as_expressions = list(dict.fromkeys(e for u in uses for e in u[4]))
        return (
            self._expression_vars_read,
            self._expression_vars_written,
            self._expression_calls,
            self._external_calls_as_expressions,
        )

    def _analyze_read_write(self) -> None:
        """Compute variables read/written/..."""
        self._expression_vars_read = None

        # Distinct variables can share a name (a storage parameter "arr" and the state
        # variable "arr" it refers to), so deduplicate by identity rather than by name
        written = {v for node in self.nodes for v in node.variables_written}
        self._vars_written = sorted(written, key=str)

        read = {v for node in self.nodes for v in node.variables_read}
        self._vars_read = sorted(read, key=str)

        self._state_vars_written = [
            x for x in self.variables_written if isinstance(x, StateVariable)
        ]
        self._state_vars_read = [x for x in self.variables_read if isinstance(x, StateVariable)]
        self._solidity_vars_read = [
            x for x in self.variables_read if isinstance(x, SolidityVariable)
        ]

        self._vars_read_or_written = self._vars_written + self._vars_read

        slithir_variables = [x.slithir_variables for x in self.nodes]
        slithir_variables = [x for x in slithir_variables if x]
        self._slithir_variables = [item for sublist in slithir_variables for item in sublist]

    def _analyze_calls(self) -> None:
        self._expression_vars_read = None
        self._calls = None
        self._solidity_calls = list({ir: None for node in self.nodes for ir in node.solidity_calls})

        low_level_calls = [x.low_level_calls for x in self.nodes]
        low_level_calls = [x for x in low_level_calls if x]
        low_level_calls = [item for sublist in low_level_calls for item in sublist]
        self._low_level_calls = list(dict.fromkeys(low_level_calls))

        high_level_calls = [x._high_level_calls for x in self.nodes]
        high_level_calls = [x for x in high_level_calls if x]
        high_level_calls = [item for sublist in high_level_calls for item in sublist]
        self._high_level_calls = list(dict.fromkeys(high_level_calls))

    # endregion
    ###################################################################################
    ###################################################################################
    # region Nodes
    ###################################################################################
    ###################################################################################

    def new_node(
        self, node_type: "NodeType", src: str | Source, scope: Union[Scope, "Function"]
    ) -> "Node":
        from slither.core.cfg.node import Node

        node = Node(node_type, self._counter_nodes, scope, self.file_scope)
        node.set_offset(src, self.compilation_unit)
        self._counter_nodes += 1
        node.set_function(self)
        self._nodes.append(node)

        return node

    # endregion
    ###################################################################################
    ###################################################################################
    # region SlithIr and SSA
    ###################################################################################
    ###################################################################################

    def ssa_definition(self, value: "Variable | SolidityVariable") -> "SSAStep | None":
        """The step defining an SSA value of this function: an operation, a block parameter
        (a merge, or the value received at entry) or a result of an operation. None for a
        value the function does not define (a constant, a non-SSA variable)."""
        from slither.analyses.dataflow import def_use

        return def_use.definition(self, value)

    def ssa_uses(self, value: "Variable | SolidityVariable") -> list["SSAStep"]:
        """The steps of this function reading an SSA value, in execution order."""
        from slither.analyses.dataflow import def_use

        return def_use.uses(self, value)

    def ssa_definitions(self, variable: "Variable") -> list["SSAStep"]:
        """The operations and results of this function writing a variable: the definition of
        an SSA value, or the writes of every version of a non-SSA variable."""
        from slither.analyses.dataflow import def_use

        return def_use.definitions(self, variable)

    def _get_last_ssa_variable_instances(
        self, target: builtins.type[_IRVarT]
    ) -> dict[str, set[_IRVarT]]:
        """
        target: StateIRVariable or LocalIRVariable
        """
        from slither.slithir.variables import ReferenceVariable
        from slither.slithir.utils.ssa_form import ssa_sequence
        from slither.core.cfg.node import NodeType

        if not (self.is_implemented or self.is_constructor_variables):
            return {}

        if self._entry_point is None:
            return {}
        # node, values
        to_explore: list[tuple[Node, dict[str, set[_IRVarT]]]] = [(self._entry_point, {})]
        # node -> values
        explored: dict[Node, dict[str, set[_IRVarT]]] = {}
        # name -> instances
        ret: dict[str, set[_IRVarT]] = {}

        while to_explore:
            node, values = to_explore[0]
            to_explore = to_explore[1::]

            if node.type != NodeType.ENTRYPOINT:
                for step in ssa_sequence(node, self.ssa_links):
                    lvalue = step.lvalue
                    if isinstance(lvalue, ReferenceVariable):
                        lvalue = lvalue.points_to_origin
                    # In SSA, state/local lvalues are StateIRVariable/LocalIRVariable
                    if isinstance(lvalue, target):
                        values[lvalue.canonical_name] = {lvalue}

            # Check for fixpoint
            if node in explored:
                if values == explored[node]:
                    continue
                for k, instances in values.items():
                    if k not in explored[node]:
                        explored[node][k] = set()
                    explored[node][k] |= instances
                values = explored[node]
            else:
                explored[node] = values

            # Return condition
            if node.will_return:
                for name, instances in values.items():
                    if name not in ret:
                        ret[name] = set()
                    ret[name] |= instances

            for son in node.sons:
                to_explore.append((son, dict(values)))

        return ret

    def get_last_ssa_state_variables_instances(
        self,
    ) -> dict[str, set["StateIRVariable"]]:
        from slither.slithir.variables import StateIRVariable

        return self._get_last_ssa_variable_instances(StateIRVariable)

    def get_last_ssa_local_variables_instances(
        self,
    ) -> dict[str, set["LocalIRVariable"]]:
        from slither.slithir.variables import LocalIRVariable

        return self._get_last_ssa_variable_instances(LocalIRVariable)

    def _link_entry(
        self,
        node: "Node",
        last_state_variables_instances: dict[str, list["StateIRVariable"]],
        initial_state_variables_instances: dict[str, "StateIRVariable"],
        state_entry_values: "dict[str, list[StateIRVariable]]",
    ) -> None:
        """Bind the entry parameters: a state variable receives its initial version and its
        versions at the end of every function, a parameter the arguments of the internal
        callers."""
        from slither.slithir.variables import StateIRVariable

        entry_args: list[list[Any]] = []
        for param in node.ssa_block_params:
            if isinstance(param, StateIRVariable):
                # The same for every function of the contract: computed once, shared
                name = param.canonical_name
                if name not in state_entry_values:
                    # A variable of another contract running the shared body is not in this
                    # binding's contract: only its initial version reaches the entry
                    initial = initial_state_variables_instances.get(name)
                    values = [
                        StateIRVariable(param.non_ssa_version) if initial is None else initial
                    ]
                    values += last_state_variables_instances.get(name, [])
                    state_entry_values[name] = _ordered_merge(values)
                entry_args.append(state_entry_values[name])
            else:
                entry_args.append(self._caller_arguments(param))
        self.ssa_links.entry_args = entry_args

    def _caller_arguments(self, version: "LocalIRVariable") -> list[Any]:
        """The arguments the internal callers pass to the parameter whose entry version is
        `version` (constants left out); a storage parameter refers to what they refer to."""
        from slither.slithir.variables import Constant

        index = self.parameters.index(version.non_ssa_version)
        arguments = unroll([n.ir.arguments[index] for n in self.reachable_from_nodes])
        arguments = _ordered_merge([a for a in arguments if not isinstance(a, Constant)])
        if version.is_storage:
            links = self.ssa_links
            links.pointers[version] = set(links.refers_to(version)) | _storage_targets(
                arguments, self
            )
        return arguments

    def link_ssa(
        self,
        last_state_variables_instances: dict[str, list["StateIRVariable"]],
        initial_state_variables_instances: dict[str, "StateIRVariable"],
        state_entry_values: "dict[str, list[StateIRVariable]] | None" = None,
    ) -> None:
        """Bind what the SSA of this function receives from other functions, once every
        function has its SSA: the values of the entry parameters (callers' arguments, state
        versions at the end of the functions), the sources of the state results of calls
        and placeholders (the versions at the end of the callee, or of every function of the
        contract for a call that may reenter and for a placeholder), and what the storage
        pointers refer to through the storage the callers pass (SSALinks.pointers)."""
        from slither.slithir.utils.ssa_builder import propagate_storage_references
        from slither.slithir.utils.ssa_form import BlockParameter, SSAResult, ssa_sequence
        from slither.slithir.variables import LocalIRVariable

        links = self.ssa_links
        if links.entry is None:
            # A binding of a shared body: the SSA is the declaration's
            links.entry = self.function.ssa_links.entry
        # The end versions of each callee, computed once
        callee_ends: dict[Function, dict[str, set[StateIRVariable]]] = {}
        for node in self.nodes:
            if node == self.entry_point:
                self._link_entry(
                    node,
                    last_state_variables_instances,
                    initial_state_variables_instances,
                    {} if state_entry_values is None else state_entry_values,
                )
            for ir in node.irs_ssa:
                self._link_state_results(ir, last_state_variables_instances, callee_ends)
            for step in ssa_sequence(node, links):
                # A storage pointer version whose targets come from the callers (a storage
                # parameter merged with the pointers passed to it)
                if not isinstance(step, (BlockParameter, SSAResult)):
                    continue
                lvalue = step.lvalue
                if isinstance(lvalue, LocalIRVariable) and lvalue.is_storage:
                    if not links.refers_to(lvalue):
                        links.pointers[lvalue] = _storage_targets(links.read(step), self)

        propagate_storage_references(self.nodes, links, bound=True)

    def _link_state_results(
        self,
        ir: "Operation",
        last_state_variables_instances: dict[str, list["StateIRVariable"]],
        callee_ends: "dict[Function, dict[str, set[StateIRVariable]]]",
    ) -> None:
        from slither.core.declarations.binding import CallKind, call_of
        from slither.slithir.operations import ResultKind

        call = call_of(self, ir)
        for result in ir.ssa_results:
            if result.kind is not ResultKind.STATE:
                continue
            name = result.lvalue.canonical_name
            if call is not None and call.kind is CallKind.INTERNAL:
                # The callee may leave the variable unchanged on some paths
                callee = call.inline_callee
                assert callee is not None, f"Unresolved internal call {ir}"
                if callee not in callee_ends:
                    callee_ends[callee] = callee.get_last_ssa_state_variables_instances()
                written = list(callee_ends[callee].get(name, set()))
            else:
                written = last_state_variables_instances.get(name, [])
            sources: list[IncomingValue] = [
                v for v in _ordered_merge(written) if v is not result.previous
            ]
            self.ssa_links.state_sources[result] = sources

    def generate_slithir_and_analyze(self) -> None:
        from slither.utils.control_flow_lowering import lower_control_flow

        # Conditionals and short-circuiting operators become branches of the CFG first
        lower_control_flow(self)
        for node in _slithir_order(self.nodes):
            node.slithir_generation()
        # The clauses of a try/catch read the result of the TRY node's call
        for node in self.nodes:
            if node.try_catch_clause is not None:
                node.try_clause_slithir_generation()

        self._analyze_read_write()
        self._analyze_calls()

    @abstractmethod
    def generate_slithir_ssa(self, all_ssa_state_variables_instances):
        pass

    def prepare_slithir_ssa(self) -> None:
        """Dominators and SSA indexes of the IR's temporaries, before the SSA is built"""
        from slither.core.dominators.utils import compute_dominance_frontier, compute_dominators
        from slither.slithir.utils.ssa import transform_slithir_vars_to_ssa

        compute_dominators(self.nodes)
        compute_dominance_frontier(self.nodes)
        transform_slithir_vars_to_ssa(self)

    def complete_read_write(self) -> None:
        """Merge the state variables accessed through storage pointers into the read/write
        sets of the function and its nodes (see read_write_pending)."""
        from slither.analyses.storage_pointer import STORAGE_POINTERS

        self.compilation_unit.analyses.get(STORAGE_POINTERS)

    def update_read_write_from_nodes(self) -> None:
        """Recompute the function read/write sets after the nodes ones were updated"""
        self._analyze_read_write()

    def update_read_write_using_ssa(self) -> None:
        for node in self.nodes:
            node.update_read_write_using_ssa()
        self._analyze_read_write()

    ###################################################################################
    ###################################################################################
    # region Built in definitions
    ###################################################################################
    ###################################################################################

    def __str__(self) -> str:
        return self.name

    # endregion


def _slithir_order(nodes: list["Node"]) -> list["Node"]:
    """The order SlithIR is generated in: the nodes lowered from a statement's expression before
    the statement, so that the variables they compute are typed before it reads them."""
    order: list[Node] = []
    seen: set[int] = set()
    for node in nodes:
        origin = node.expression_control_flow
        if origin is None:
            order.append(node)
            continue
        if id(origin) in seen:
            continue
        seen.add(id(origin))
        lowered = [
            n for n in nodes if n.expression_control_flow is origin and n is not origin.statement
        ]
        order += lowered
        if origin.statement is not None:
            order.append(origin.statement)
    return order
