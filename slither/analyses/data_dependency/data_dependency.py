"""
Compute the data dependency between all the SSA variables
"""

from collections.abc import Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from slither.analyses.access_path import TOP, Const, Key, ParamRoot
from slither.analyses.dataflow.markers import Formal, StorageRead
from slither.core.cfg.node import Node
from slither.core.declarations import (
    Contract,
    Enum,
    Function,
    SolidityFunction,
    SolidityVariable,
    SolidityVariableComposed,
    Structure,
    FunctionContract,
)
from slither.core.solidity_types.type import Type
from slither.core.variables.local_variable import LocalVariable
from slither.core.variables.state_variable import StateVariable
from slither.core.variables.top_level_variable import TopLevelVariable
from slither.core.source_mapping.source_mapping import SourceMapping
from slither.core.variables.variable import Variable
from slither.slithir.operations import (
    Index,
    OperationWithLValue,
    InternalCall,
    LibraryCall,
    Operation,
)
from slither.slithir.utils.ssa_form import BlockParameter, block_parameters
from slither.slithir.variables import (
    Constant,
    LocalIRVariable,
    ReferenceVariable,
    ReferenceVariableSSA,
    StateIRVariable,
    TemporaryVariableSSA,
    TupleVariableSSA,
)

if TYPE_CHECKING:
    from slither.analyses.data_dependency.context_sensitive import ContractTable
    from slither.core.compilation_unit import SlitherCompilationUnit

###################################################################################
###################################################################################
# region User APIs
###################################################################################
###################################################################################


SUPPORTED_TYPES = Variable | SolidityVariable

# TODO refactor the data deps to be better suited for top level function object
# Right now we allow to pass a node to ease the API, but we need something
# better
# The deps propagation for top level elements is also not working as expected
Context_types_API = Contract | Function | Node
Context_types = Contract | Function


def _get_deps(context: Context_types, key: str) -> Mapping[Variable, set[Variable]]:
    """
    Dependencies stored in the (untyped) analysis context of the contract/function
    """
    return cast("Mapping[Variable, set[Variable]]", context.context[key])


def is_dependent(
    variable: SUPPORTED_TYPES,
    source: SUPPORTED_TYPES,
    context: Context_types_API,
    only_unprotected: bool = False,
) -> bool:
    """
    If Node is provided as context, the context will be the broader context, either the
    contract or the function, depending on if the node is in a top level function or not

    Args:
        variable (Variable)
        source (Variable)
        context (Contract|Function|Node).
        only_unprotected (bool): True only unprotected function are considered
    Returns:
        bool
    """
    assert isinstance(context, (Contract, Function, Node))
    if isinstance(context, Node):
        func = context.function
        context = func.contract if isinstance(func, FunctionContract) else func

    if isinstance(variable, Constant):
        return False
    if variable == source:
        return True
    context_dict = context.context

    if only_unprotected:
        return (
            variable in context_dict[KEY_NON_SSA_UNPROTECTED]
            and source in context_dict[KEY_NON_SSA_UNPROTECTED][variable]
        )
    return variable in context_dict[KEY_NON_SSA] and source in context_dict[KEY_NON_SSA][variable]


def is_dependent_ssa(
    variable: SUPPORTED_TYPES,
    source: SUPPORTED_TYPES,
    context: Context_types_API,
    only_unprotected: bool = False,
) -> bool:
    """
    If Node is provided as context, the context will be the broader context, either the
    contract or the function, depending on if the node is in a top level function or not

    Args:
        variable (Variable)
        taint (Variable)
        context (Contract|Function)
        only_unprotected (bool): True only unprotected function are considered
    Returns:
        bool
    """
    assert isinstance(context, (Contract, Function, Node))
    if isinstance(context, Node):
        func = context.function
        context = func.contract if isinstance(func, FunctionContract) else func
    context_dict = context.context
    if isinstance(variable, Constant):
        return False
    if variable == source:
        return True
    if only_unprotected:
        return (
            variable in context_dict[KEY_SSA_UNPROTECTED]
            and source in context_dict[KEY_SSA_UNPROTECTED][variable]
        )
    return variable in context_dict[KEY_SSA] and source in context_dict[KEY_SSA][variable]


@dataclass(frozen=True)
class LocalDependency:
    """Where a variable of a function gets its dependency on some sources.

    direct: the function itself makes the variable depend on them, whatever its callers
    pass (callee results, storage written by any function of the contract included).
    call_sites: the call nodes, in callers (transitively), passing an argument that depends
    on the sources to a parameter the variable depends on.
    """

    direct: bool
    call_sites: tuple[Node, ...] = ()


KEY_SSA_VERSIONS = "DATA_DEPENDENCY_SSA_VERSIONS"


def _contract_table(function: Function, through_calls: bool = True) -> "ContractTable | None":
    """The table resolving function's storage reads: without through_calls, the storage the
    analyses with opaque external call results write."""
    from slither.analyses.data_dependency.context_sensitive import (
        ContractTable,
        opaque_contract_table,
    )

    if not isinstance(function, FunctionContract):
        return None
    if not through_calls:
        return opaque_contract_table(function.contract)
    table = function.contract.context.get(KEY_SSA)
    return table if isinstance(table, ContractTable) else None


def _with_non_ssa(sources: AbstractSet[object]) -> AbstractSet[object]:
    """An SSA version stands for its variable too."""
    return {*sources, *(_non_ssa(s) for s in sources)}


def _function_sources(
    function: Function, variables: Iterable[Variable], through_calls: bool = True
) -> tuple[AbstractSet[object], frozenset[Formal]]:
    from slither.analyses.data_dependency.context_sensitive import local_dependencies

    table = _contract_table(function, through_calls)
    sources, formals = local_dependencies(function, variables, table, through_calls)
    return _with_non_ssa(sources), formals


def _argument_sources(
    caller: Function, argument: object, formal: Formal, through_calls: bool
) -> tuple[AbstractSet[object], frozenset[Formal]]:
    """What the part of argument a callee's formal stands for depends on in caller: the
    argument itself, or the path below it the formal reads (`self._checkpoints.length` of
    a storage struct), not everything stored there."""
    from slither.analyses.data_dependency.context_sensitive import resolve_dependencies
    from slither.analyses.storage_pointer import points_to_paths
    from slither.analyses.storage_pointer.domain import map_keys

    if not isinstance(argument, Variable) or isinstance(argument, Constant):
        return {argument}, frozenset()
    bases = points_to_paths(caller, argument) if formal.steps else frozenset()
    if not bases:
        return _function_sources(caller, [argument], through_calls)
    deps: set[Formal | StorageRead] = set()
    for base in bases:
        path = map_keys(base.extend_all(formal.steps), _coarse_key)
        root = path.root
        if isinstance(root, ParamRoot) and root.function is caller:
            deps.add(Formal(caller, root.index, path.steps))
        else:
            deps.add(StorageRead(path))
    table = _contract_table(caller, through_calls)
    sources, formals = resolve_dependencies(caller, deps, table)
    return _with_non_ssa(sources), formals


def _coarse_key(key: Key) -> Key:
    """Keys other than constants name values of the caller's frame: any key."""
    return key if isinstance(key, Const) else TOP


def _non_ssa(value: object) -> object:
    """The variable an SSA version stands for; any other value itself."""
    if isinstance(value, SSA_VARIABLES):
        return value.non_ssa_version
    return value


def _versions(function: Function, variable: Variable) -> list[Variable]:
    from slither.analyses.data_dependency.context_sensitive import ssa_versions

    if KEY_SSA_VERSIONS not in function.context:
        function.context[KEY_SSA_VERSIONS] = ssa_versions(function)
    versions = cast("Mapping[Variable, list[Variable]]", function.context[KEY_SSA_VERSIONS])
    return versions.get(variable, [])


KEY_CALL_SITES = "DATA_DEPENDENCY_CALL_SITES"
CallSites = dict[Function, list[tuple[Node, InternalCall | LibraryCall]]]


def calls_to(function: Function) -> list[tuple[Node, InternalCall | LibraryCall]]:
    """The internal and library calls to function in its compilation unit (SSA)."""
    unit = function.compilation_unit
    if KEY_CALL_SITES not in unit.context:
        sites: CallSites = {}
        for caller in unit.functions_and_modifiers:
            for node in caller.nodes:
                for ir in node.irs_ssa:
                    if isinstance(ir, (InternalCall, LibraryCall)) and isinstance(
                        ir.function, Function
                    ):
                        sites.setdefault(ir.function, []).append((node, ir))
        unit.context[KEY_CALL_SITES] = sites
    return cast("CallSites", unit.context[KEY_CALL_SITES]).get(function, [])


def _tainting_call_sites(
    function: Function,
    formals: frozenset[Formal],
    sources: AbstractSet[object],
    seen: set[Function],
    through_calls: bool,
) -> list[Node]:
    sites: list[Node] = []
    for node, ir in calls_to(function):
        caller = node.function
        found: set[object] = set()
        caller_formals: set[Formal] = set()
        for formal in formals:
            if formal.index < len(ir.arguments):
                argument = ir.arguments[formal.index]
                values, more = _argument_sources(caller, argument, formal, through_calls)
                found |= values
                caller_formals |= more
        if not found.isdisjoint(sources):
            sites.append(node)
        elif caller_formals and caller not in seen:
            seen.add(caller)
            more_sites = frozenset(caller_formals)
            sites += _tainting_call_sites(caller, more_sites, sources, seen, through_calls)
    return sites


def dependency_in_function(
    variable: SUPPORTED_TYPES,
    sources: Sequence[SUPPORTED_TYPES],
    function: Function,
    through_external_calls: bool = True,
) -> LocalDependency:
    """Whether variable (SSA or not) of function depends on one of sources, and where that
    dependency comes from: function itself, or the arguments some callers pass (the call
    sites). Unlike is_dependent with a contract context, the arguments of every caller of
    function are not merged into its parameters.

    Without through_external_calls, an external call's results (return values, success
    flag, returndata) do not depend on its arguments: what a comparison of `success` or of
    a balance read decides on is not the amount sent. Taint needs the default.

    With the context-insensitive analysis, the contract-level dependency, without call sites.
    """
    targets = set(sources)
    if variable in targets:
        return LocalDependency(True)
    if not isinstance(variable, Variable) or isinstance(variable, Constant):
        return LocalDependency(False)
    from slither.analyses.data_dependency.context_sensitive import driver_of

    if driver_of(function.compilation_unit) is None:
        context = function.contract if isinstance(function, FunctionContract) else function
        return LocalDependency(any(is_dependent(variable, s, context) for s in sources))
    dependency = _local_dependency(variable, targets, function, True)
    if through_external_calls or not (dependency.direct or dependency.call_sites):
        return dependency
    # The analysis without external call results runs only where there is a dependency
    return _local_dependency(variable, targets, function, False)


def _local_dependency(
    variable: Variable, targets: AbstractSet[object], function: Function, through_calls: bool
) -> LocalDependency:
    versions = [variable, *_versions(function, variable)]
    found, formals = _function_sources(function, versions, through_calls)
    if not found.isdisjoint(targets):
        return LocalDependency(True)
    if not formals:
        return LocalDependency(False)
    sites = _tainting_call_sites(function, formals, targets, {function}, through_calls)
    return LocalDependency(False, tuple(sites))


GENERIC_TAINT = {
    SolidityVariableComposed("msg.sender"),
    SolidityVariableComposed("msg.value"),
    SolidityVariableComposed("msg.data"),
    SolidityVariableComposed("tx.origin"),
    SolidityVariableComposed("tx.gasprice"),
}


def is_tainted(
    variable: SUPPORTED_TYPES,
    context: Context_types_API,
    only_unprotected: bool = False,
    ignore_generic_taint: bool = False,
    ignore_constructor_parameters: bool = False,
) -> bool:
    """
    If Node is provided as context, the context will be the broader context, either the
    contract or the function, depending on if the node is in a top level function or not

        Args:
        variable
        context (Contract|Function)
        only_unprotected (bool): True only unprotected function are considered
        ignore_constructor_parameters (bool): True to consider only what users control once
            the contract is deployed (the deployer chooses the constructor arguments)
    Returns:
        bool
    """
    assert isinstance(context, (Contract, Function, Node))
    if isinstance(context, Node):
        func = context.function
        context = func.contract if isinstance(func, FunctionContract) else func
    assert isinstance(only_unprotected, bool)
    if isinstance(variable, Constant):
        return False
    taints = taint_sources(
        context.compilation_unit, ignore_generic_taint, ignore_constructor_parameters
    )
    key = KEY_NON_SSA_UNPROTECTED if only_unprotected else KEY_NON_SSA
    return variable in taints or _depends_on_any(variable, taints, context, key)


def taint_sources(
    compilation_unit: "SlitherCompilationUnit",
    ignore_generic_taint: bool = False,
    ignore_constructor_parameters: bool = False,
) -> set[SUPPORTED_TYPES]:
    """What is_tainted counts as user input: the parameters of public and external functions
    and, unless ignore_generic_taint, msg.sender, msg.value, msg.data, tx.origin and
    tx.gasprice."""
    taints: set[SUPPORTED_TYPES] = set(compilation_unit.context[KEY_INPUT])
    if ignore_constructor_parameters:
        taints = {t for t in taints if not _is_constructor_parameter(t)}
    if not ignore_generic_taint:
        taints = taints | GENERIC_TAINT
    return taints


def _depends_on_any(
    variable: SUPPORTED_TYPES, sources: set[SUPPORTED_TYPES], context: Context_types, key: str
) -> bool:
    """is_dependent on some source, with one set intersection instead of a test per source."""
    dependencies = _get_deps(context, key).get(variable)  # type: ignore[arg-type]
    return dependencies is not None and not dependencies.isdisjoint(sources)


def _is_constructor_parameter(variable: object) -> bool:
    function = variable.function if isinstance(variable, LocalVariable) else None
    return function is not None and function.is_constructor


def is_tainted_ssa(
    variable: SUPPORTED_TYPES,
    context: Context_types_API,
    only_unprotected: bool = False,
    ignore_generic_taint: bool = False,
) -> bool:
    """
    If Node is provided as context, the context will be the broader context, either the
    contract or the function, depending on if the node is in a top level function or not

    Args:
        variable
        context (Contract|Function)
        only_unprotected (bool): True only unprotected function are considered
    Returns:
        bool
    """
    assert isinstance(context, (Contract, Function, Node))
    if isinstance(context, Node):
        func = context.function
        context = func.contract if isinstance(func, FunctionContract) else func
    assert isinstance(only_unprotected, bool)
    if isinstance(variable, Constant):
        return False
    compilation_unit = context.compilation_unit
    taints = compilation_unit.context[KEY_INPUT_SSA]
    if not ignore_generic_taint:
        taints = taints | GENERIC_TAINT
    key = KEY_SSA_UNPROTECTED if only_unprotected else KEY_SSA
    return variable in taints or _depends_on_any(variable, taints, context, key)


def get_dependencies(
    variable: SUPPORTED_TYPES,
    context: Context_types_API,
    only_unprotected: bool = False,
) -> set[Variable]:
    """
    Return the variables for which `variable` depends on.
    If Node is provided as context, the context will be the broader context, either the
    contract or the function, depending on if the node is in a top level function or not

    :param variable: The target
    :param context: Either a function (interprocedural) or a contract (inter transactional)
    :param only_unprotected: True if consider only protected functions
    :return: set(Variable)
    """
    assert isinstance(context, (Contract, Function, Node))
    if isinstance(context, Node):
        func = context.function
        context = func.contract if isinstance(func, FunctionContract) else func
    assert isinstance(only_unprotected, bool)
    if only_unprotected:
        return _get_deps(context, KEY_NON_SSA_UNPROTECTED).get(variable, set())
    return _get_deps(context, KEY_NON_SSA).get(variable, set())


def get_all_dependencies(
    context: Context_types_API, only_unprotected: bool = False
) -> Mapping[Variable, set[Variable]]:
    """
    Return the dictionary of dependencies.
    If Node is provided as context, the context will be the broader context, either the
    contract or the function, depending on if the node is in a top level function or not

    :param context: Either a function (interprocedural) or a contract (inter transactional)
    :param only_unprotected: True if consider only protected functions
    :return: Dict(Variable, set(Variable))
    """
    assert isinstance(context, (Contract, Function, Node))
    if isinstance(context, Node):
        func = context.function
        context = func.contract if isinstance(func, FunctionContract) else func
    assert isinstance(only_unprotected, bool)
    if only_unprotected:
        return _get_deps(context, KEY_NON_SSA_UNPROTECTED)
    return _get_deps(context, KEY_NON_SSA)


def get_dependencies_ssa(
    variable: SUPPORTED_TYPES,
    context: Context_types_API,
    only_unprotected: bool = False,
) -> set[Variable]:
    """
    Return the variables for which `variable` depends on (SSA version).
    If Node is provided as context, the context will be the broader context, either the
    contract or the function, depending on if the node is in a top level function or not

    :param variable: The target (must be SSA variable)
    :param context: Either a function (interprocedural) or a contract (inter transactional)
    :param only_unprotected: True if consider only protected functions
    :return: set(Variable)
    """
    assert isinstance(context, (Contract, Function, Node))
    if isinstance(context, Node):
        func = context.function
        context = func.contract if isinstance(func, FunctionContract) else func
    assert isinstance(only_unprotected, bool)
    if only_unprotected:
        return _get_deps(context, KEY_SSA_UNPROTECTED).get(variable, set())
    return _get_deps(context, KEY_SSA).get(variable, set())


def get_all_dependencies_ssa(
    context: Context_types_API, only_unprotected: bool = False
) -> Mapping[Variable, set[Variable]]:
    """
    Return the dictionary of dependencies.
    If Node is provided as context, the context will be the broader context, either the
    contract or the function, depending on if the node is in a top level function or not

    :param context: Either a function (interprocedural) or a contract (inter transactional)
    :param only_unprotected: True if consider only protected functions
    :return: Dict(Variable, set(Variable))
    """
    assert isinstance(context, (Contract, Function, Node))
    if isinstance(context, Node):
        func = context.function
        context = func.contract if isinstance(func, FunctionContract) else func
    assert isinstance(only_unprotected, bool)
    if only_unprotected:
        return _get_deps(context, KEY_SSA_UNPROTECTED)
    return _get_deps(context, KEY_SSA)


# endregion
###################################################################################
###################################################################################
# region Module constants
###################################################################################
###################################################################################

KEY_SSA = "DATA_DEPENDENCY_SSA"
KEY_NON_SSA = "DATA_DEPENDENCY"

# Only for unprotected functions
KEY_SSA_UNPROTECTED = "DATA_DEPENDENCY_SSA_UNPROTECTED"
KEY_NON_SSA_UNPROTECTED = "DATA_DEPENDENCY_UNPROTECTED"

KEY_INPUT = "DATA_DEPENDENCY_INPUT"
KEY_INPUT_SSA = "DATA_DEPENDENCY_INPUT_SSA"


# endregion
###################################################################################
###################################################################################
# region Debug
###################################################################################
###################################################################################


def pprint_dependency(caller_context: Context_types) -> None:
    print("#### SSA ####")
    context = caller_context.context
    for k, values in context[KEY_SSA].items():
        print(f"{k} ({id(k)}):")
        for v in values:
            print(f"\t- {v}")

    print("#### NON SSA ####")
    for k, values in context[KEY_NON_SSA].items():
        print(f"{k} ({hex(id(k))}):")
        for v in values:
            print(f"\t- {v} ({hex(id(v))})")


# endregion
###################################################################################
###################################################################################
# region Analyses
###################################################################################
###################################################################################


def compute_dependency(compilation_unit: "SlitherCompilationUnit") -> None:
    """Compute the data dependencies of every function and contract of the compilation unit.

    The context-sensitive, field-sensitive analysis is used unless the core's
    `context_insensitive_data_dependency` option is set.
    """
    compilation_unit.context[KEY_INPUT] = set()
    compilation_unit.context[KEY_INPUT_SSA] = set()

    if compilation_unit.core.context_insensitive_data_dependency:
        for contract in compilation_unit.contracts:
            compute_dependency_contract(contract, compilation_unit)
        return
    _compute_dependency_context_sensitive(compilation_unit)


def _compute_dependency_context_sensitive(compilation_unit: "SlitherCompilationUnit") -> None:
    from slither.analyses.data_dependency.context_sensitive import compute_context_sensitive

    compute_context_sensitive(compilation_unit, (KEY_SSA, KEY_SSA_UNPROTECTED))
    contexts: list[Context_types] = list(compilation_unit.contracts)
    for contract in compilation_unit.contracts:
        contexts += contract.functions + list(contract.modifiers)
        for function in contract.functions + list(contract.modifiers):
            if function.visibility in ["public", "external"]:
                compilation_unit.context[KEY_INPUT].update(function.parameters)
                compilation_unit.context[KEY_INPUT_SSA].update(function.parameters_ssa)
    contexts += compilation_unit.functions_top_level
    for context in contexts:
        table = context.context[KEY_SSA]
        non_ssa = _lazy_non_ssa(table)
        context.context[KEY_NON_SSA] = non_ssa
        unprotected = context.context[KEY_SSA_UNPROTECTED]
        if unprotected is not table:
            non_ssa = _lazy_non_ssa(unprotected)
        context.context[KEY_NON_SSA_UNPROTECTED] = non_ssa


def _lazy_non_ssa(
    table: Mapping[SUPPORTED_TYPES, set[SUPPORTED_TYPES]],
) -> Mapping[SUPPORTED_TYPES, set[SUPPORTED_TYPES]]:
    """convert_to_non_ssa(table), each entry computed when first read."""
    from slither.analyses.data_dependency.context_sensitive import NonSsaTable

    return NonSsaTable(table)


def compute_dependency_contract(
    contract: Contract, compilation_unit: "SlitherCompilationUnit"
) -> None:
    if KEY_SSA in contract.context:
        return

    contract.context[KEY_SSA] = {}
    contract.context[KEY_SSA_UNPROTECTED] = {}

    for function in contract.functions + list(contract.modifiers):
        compute_dependency_function(function)

        propagate_function(contract, function, KEY_SSA, KEY_NON_SSA)
        propagate_function(contract, function, KEY_SSA_UNPROTECTED, KEY_NON_SSA_UNPROTECTED)

        if function.visibility in ["public", "external"]:
            [compilation_unit.context[KEY_INPUT].add(p) for p in function.parameters]
            [compilation_unit.context[KEY_INPUT_SSA].add(p) for p in function.parameters_ssa]

    propagate_contract(contract, KEY_SSA, KEY_NON_SSA)
    propagate_contract(contract, KEY_SSA_UNPROTECTED, KEY_NON_SSA_UNPROTECTED)


def propagate_function(
    contract: Contract, function: Function, context_key: str, context_key_non_ssa: str
) -> None:
    transitive_close_dependencies(function, context_key, context_key_non_ssa)
    # Propage data dependency
    data_depencencies = function.context[context_key]
    for key, values in data_depencencies.items():
        if key not in contract.context[context_key]:
            contract.context[context_key][key] = set(values)
        else:
            contract.context[context_key][key].update(values)


def _compute_transitive_closure(deps: dict[object, set[object]]) -> None:
    """Compute transitive closure using worklist algorithm.

    Uses a reverse dependency index to efficiently propagate dependencies:
    when node N's dependencies change, only nodes that depend on N need updating.

    Args:
        deps: Dependency graph as adjacency dict, modified in place.
    """
    # Build reverse index: for each node, who depends on it?
    reverse_deps: dict[object, set[object]] = {}
    for key, items in deps.items():
        for item in items:
            if item not in reverse_deps:
                reverse_deps[item] = set()
            reverse_deps[item].add(key)

    worklist = set(deps.keys())
    while worklist:
        node = worklist.pop()
        node_deps = deps.get(node, set())
        for dependent in reverse_deps.get(node, set()):
            new_deps = node_deps - deps[dependent] - {dependent}
            if new_deps:
                deps[dependent] |= new_deps
                for new_dep in new_deps:
                    if new_dep not in reverse_deps:
                        reverse_deps[new_dep] = set()
                    reverse_deps[new_dep].add(dependent)
                worklist.add(dependent)


def transitive_close_dependencies(
    context: Context_types, context_key: str, context_key_non_ssa: str
) -> None:
    """Compute transitive closure of data dependencies."""
    deps = context.context[context_key]
    _compute_transitive_closure(deps)
    context.context[context_key_non_ssa] = convert_to_non_ssa(deps)


def propagate_contract(contract: Contract, context_key: str, context_key_non_ssa: str) -> None:
    transitive_close_dependencies(contract, context_key, context_key_non_ssa)


def add_dependency(
    lvalue: Variable, function: Function, ir: Operation | BlockParameter, is_protected: bool
) -> None:
    read: Sequence[SourceMapping]
    if isinstance(ir, Index):
        read = [ir.variable_left]
    elif isinstance(ir, InternalCall) and ir.function:
        read = ir.function.return_values_ssa
    else:
        read = ir.read
    values = {v for v in read if not isinstance(v, Constant)}
    function.context[KEY_SSA].setdefault(lvalue, set()).update(values)
    if not is_protected:
        function.context[KEY_SSA_UNPROTECTED].setdefault(lvalue, set()).update(values)


def compute_dependency_function(function: Function) -> None:
    if KEY_SSA in function.context:
        return

    function.context[KEY_SSA] = {}
    function.context[KEY_SSA_UNPROTECTED] = {}

    is_protected = function.is_protected()
    for node in function.nodes:
        for param in block_parameters(node):
            if not (isinstance(param.lvalue, LocalIRVariable) and param.lvalue.is_storage):
                add_dependency(param.lvalue, function, param, is_protected)
        for ir in node.irs_ssa:
            if isinstance(ir, OperationWithLValue) and ir.lvalue:
                if isinstance(ir.lvalue, LocalIRVariable) and ir.lvalue.is_storage:
                    continue
                if isinstance(ir.lvalue, ReferenceVariable):
                    lvalue = ir.lvalue.points_to
                    if lvalue:
                        add_dependency(lvalue, function, ir, is_protected)
                add_dependency(ir.lvalue, function, ir, is_protected)

    _add_storage_call_dependencies(function, is_protected)

    function.context[KEY_NON_SSA] = convert_to_non_ssa(function.context[KEY_SSA])
    function.context[KEY_NON_SSA_UNPROTECTED] = convert_to_non_ssa(
        function.context[KEY_SSA_UNPROTECTED]
    )


def _add_storage_call_dependencies(function: Function, is_protected: bool) -> None:
    """
    A call writing a value through a storage parameter makes the state variable passed
    as argument depend on that value (e.g. "s.set(v)" with a library "set(S storage, uint)")
    """
    from slither.analyses.storage_pointer import storage_call_dependencies

    for state_variable, arguments in storage_call_dependencies(function):
        values = {argument for argument in arguments if not isinstance(argument, Constant)}
        function.context[KEY_SSA].setdefault(state_variable, set()).update(values)
        if not is_protected:
            unprotected = function.context[KEY_SSA_UNPROTECTED]
            unprotected.setdefault(state_variable, set()).update(values)


SSA_VARIABLES = (
    LocalIRVariable,
    StateIRVariable,
    TemporaryVariableSSA,
    ReferenceVariableSSA,
    TupleVariableSSA,
)


def convert_variable_to_non_ssa(v: SUPPORTED_TYPES) -> SUPPORTED_TYPES:
    if isinstance(v, SSA_VARIABLES):
        return v.non_ssa_version
    assert isinstance(
        v,
        (
            Constant,
            SolidityVariable,
            Contract,
            Enum,
            SolidityFunction,
            Structure,
            Function,
            Type,
            TopLevelVariable,
            # Added by _add_storage_call_dependencies
            StateVariable,
        ),
    )
    return v


def convert_to_non_ssa(
    data_depencies: dict[SUPPORTED_TYPES, set[SUPPORTED_TYPES]],
) -> dict[SUPPORTED_TYPES, set[SUPPORTED_TYPES]]:
    # Need to create new set() as its changed during iteration
    ret: dict[SUPPORTED_TYPES, set[SUPPORTED_TYPES]] = {}
    for k, values in data_depencies.items():
        var = convert_variable_to_non_ssa(k)
        if var not in ret:
            ret[var] = set()
        ret[var] = ret[var].union({convert_variable_to_non_ssa(v) for v in values})

    return ret
