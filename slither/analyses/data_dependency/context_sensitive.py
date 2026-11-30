"""
Fill the data dependency API with the context- and field-sensitive analysis.

The results use the same context keys as the context-insensitive analysis, so
`is_dependent`, `is_tainted`, `get_dependencies` and the other functions of
`data_dependency` work unchanged. Differences from the insensitive analysis:

- the callers of an internal function do not share dependencies (#1742): a call's
  result depends only on its own arguments;
- fields and elements are kept apart: reading `s.y` does not depend on writes to
  `s.x` in the same transaction or in other functions;
- a function's table already holds transitive dependencies, so only storage
  (`StorageRead`) is closed over at the contract level.
"""

from abc import abstractmethod
from collections.abc import Iterable, Iterator, Mapping
from types import MappingProxyType
from typing import TYPE_CHECKING, TypeVar

from slither.analyses.manager import Analysis
from slither.analyses.access_path import AccessPath, SlotRoot, StateRoot
from slither.analyses.dataflow.markers import Formal, StorageRead
from slither.analyses.dataflow.dependency import Binding, DependencyDriver, substitute
from slither.analyses.dataflow.dependency_transfer import Dep, Deps, Replay, Source
from slither.analyses.dataflow.ssa import parameter_versions
from slither.core.declarations import Contract, Function, FunctionContract
from slither.core.declarations.solidity_variables import SolidityVariable
from slither.core.variables.variable import Variable

if TYPE_CHECKING:
    from slither.core.compilation_unit import SlitherCompilationUnit


def compute_context_sensitive(
    compilation_unit: "SlitherCompilationUnit", keys: tuple[str, str]
) -> DependencyDriver:
    """Store the SSA dependency tables under `keys` (all functions, unprotected functions).

    The tables are read-only mappings whose entries are computed when first read: most
    variables are never queried, and an entry costs as much as its transitive dependencies.
    When a function or contract has the same table from unprotected roots as from every
    root, both keys hold the same table object.
    """
    key_ssa, key_unprotected = keys
    driver = DependencyDriver()
    functions = all_functions(compilation_unit)
    protected = {f: f.is_protected() for f in functions}
    formals = _Formals()
    instances, unprotected_instances = _function_instances(driver, functions, protected, formals)
    for function in functions:
        table = _function_table(instances.get(function))
        function.context[key_ssa] = table
        unprotected = unprotected_instances.get(function)
        if unprotected is not instances.get(function):
            table = _function_table(unprotected)
        function.context[key_unprotected] = table
    # A library's internal functions run on the storage of the contracts calling them: its
    # storage reads resolve against the writes of those contracts and of the libraries they
    # (or the library) call
    worlds = compilation_unit.analyses.get(LIBRARY_WORLDS)
    library_storage: dict[tuple[frozenset[Contract], bool], _StorageResolver] = {}

    def library_resolver(library: Contract, with_protected: bool) -> _StorageResolver:
        world = worlds.get(library, frozenset({library}))
        key = (world, with_protected)
        if key not in library_storage:
            source = instances if with_protected else unprotected_instances
            writers = [
                i
                for f, i in source.items()
                if (with_protected or not protected[f]) and _in_world(f, world)
            ]
            library_storage[key] = _StorageResolver(writers, formals)
        return library_storage[key]

    for contract in compilation_unit.contracts:
        members = contract.functions + list(contract.modifiers)
        library = contract.is_library
        everyone = [instances.get(f) for f in members]
        storage = library_resolver(contract, True) if library else None
        table = ContractTable(everyone, formals, storage)
        contract.context[key_ssa] = table
        unprotected = [unprotected_instances.get(f) for f in members if not protected[f]]
        if (
            library
            or len(unprotected) != len(everyone)
            or any(mine is not theirs for mine, theirs in zip(unprotected, everyone, strict=True))
        ):
            storage = library_resolver(contract, False) if library else None
            table = ContractTable(unprotected, formals, storage)
        contract.context[key_unprotected] = table
    driver.release_summaries()
    return driver


def _called_libraries(contract: Contract) -> set[Contract]:
    called: set[Contract] = set()
    for function in contract.functions + list(contract.modifiers):
        for ir in function.internal_calls + function.library_calls:
            callee = ir.function
            if isinstance(callee, FunctionContract) and callee.contract.is_library:
                called.add(callee.contract)
    return called


def _reached_libraries(contract: Contract, calls: dict[Contract, set[Contract]]) -> set[Contract]:
    reached: set[Contract] = set()
    pending = list(calls[contract])
    while pending:
        library = pending.pop()
        if library not in reached:
            reached.add(library)
            pending.extend(calls[library])
    return reached


def _library_worlds(
    compilation_unit: "SlitherCompilationUnit",
) -> dict[Contract, frozenset[Contract]]:
    """For each library, the contracts whose storage its code may run on, with the libraries
    they reach: the contracts calling it (transitively, through other libraries), and the
    library and the libraries it calls."""
    contracts = compilation_unit.contracts
    calls = {contract: _called_libraries(contract) for contract in contracts}
    reached = {contract: _reached_libraries(contract, calls) for contract in contracts}
    worlds: dict[Contract, set[Contract]] = {}
    for library in (c for c in contracts if c.is_library):
        worlds[library] = {library, *reached[library]}
    for contract in contracts:
        if contract.is_library:
            continue
        for library in reached[contract]:
            worlds[library].update({contract, *reached[contract]})
    return {library: frozenset(world) for library, world in worlds.items()}


# For each library, the contracts whose storage its code may run on (_library_worlds)
LIBRARY_WORLDS: Analysis[dict[Contract, frozenset[Contract]]] = Analysis(
    "library-worlds", _library_worlds
)


def _in_world(function: Function, world: frozenset[Contract]) -> bool:
    """Top-level functions may run on any storage."""
    return not isinstance(function, FunctionContract) or function.contract in world


def all_functions(compilation_unit: "SlitherCompilationUnit") -> list[Function]:
    seen: dict[Function, None] = {}
    for contract in compilation_unit.contracts:
        for function in contract.functions + list(contract.modifiers):
            seen[function] = None
    for function in compilation_unit.functions_top_level:
        seen[function] = None
    return list(seen)


class _Instance:
    """A function's dependencies in all its contexts (formals substituted, then replaced by
    the parameters they stand for), computed per variable when first asked."""

    def __init__(
        self, function: Function, replay: Replay, binding: Binding, formals: "_Formals"
    ) -> None:
        self.function = function
        self.table = replay.table
        self.exit_paths = replay.exit_paths
        self.entry_paths = replay.entry_paths
        self._binding = binding
        self._formals = formals
        self._cache: dict[Variable, set[Dep]] = {}

    def deps(self, var: Variable) -> set[Dep]:
        cached = self._cache.get(var)
        if cached is None:
            cached = self._formals.canonical(substitute(self.table[var], self._binding))
            self._cache[var] = cached
        return cached


def _function_instances(
    driver: DependencyDriver,
    functions: list[Function],
    protected: dict[Function, bool],
    formals: "_Formals",
) -> tuple[dict[Function, _Instance], dict[Function, _Instance]]:
    """Each function's instance in its contexts from every root, and from unprotected roots
    (for unprotected functions only). The two are the same object when the function's
    contexts bind it the same way."""
    unprotected = [f for f in functions if not protected[f]]
    bindings = driver.context_bindings(functions)
    unprotected_bindings = driver.context_bindings(unprotected)
    instances: dict[Function, _Instance] = {}
    for function in functions:
        binding = bindings.get(function)
        if binding is not None:
            instances[function] = _Instance(function, driver.analyze(function), binding, formals)
    unprotected_instances: dict[Function, _Instance] = {}
    for function in unprotected:
        binding = unprotected_bindings.get(function)
        if binding is None:
            continue
        if binding == bindings.get(function):
            unprotected_instances[function] = instances[function]
        else:
            replay = driver.analyze(function)
            unprotected_instances[function] = _Instance(function, replay, binding, formals)
    return instances, unprotected_instances


K = TypeVar("K")
V = TypeVar("V")
# The keys and values of the non-SSA tables (data_dependency.SUPPORTED_TYPES)
SupportedType = Variable | SolidityVariable


class LazyTable(Mapping[K, V]):
    """A read-only dependency table whose values are computed when first read."""

    __slots__ = ("_values",)

    def __init__(self) -> None:
        self._values: dict[K, V] | None = None

    @abstractmethod
    def _keyed(self) -> Mapping[K, object]:
        """A mapping whose keys are the table's keys, in order."""

    @abstractmethod
    def _compute(self, key: K) -> V:
        """The value of key, a key of the table."""

    def __getitem__(self, key: K) -> V:
        values = self._values
        if values is not None and key in values:
            return values[key]
        if key not in self._keyed():
            raise KeyError(key)
        value = self._compute(key)
        if values is None:
            values = dict[K, V]()
            self._values = values
        values[key] = value
        return value

    def __contains__(self, key: object) -> bool:
        return key in self._keyed()

    def __iter__(self) -> Iterator[K]:
        return iter(self._keyed())

    def __len__(self) -> int:
        return len(self._keyed())


EMPTY_TABLE: Mapping[Variable, set[Source]] = MappingProxyType({})


def _function_table(instance: _Instance | None) -> Mapping[Variable, set[Source]]:
    return EMPTY_TABLE if instance is None else FunctionTable(instance)


class FunctionTable(LazyTable[Variable, set[Source]]):
    """A function's table: its variables' sources in all its contexts."""

    __slots__ = ("_instance",)

    def __init__(self, instance: _Instance) -> None:
        super().__init__()
        self._instance = instance

    def _keyed(self) -> Mapping[Variable, object]:
        return self._instance.table

    def _compute(self, key: Variable) -> set[Source]:
        return _finish(key, self._instance.deps(key), None)


class ContractTable(LazyTable[Variable, set[Source]]):
    """The union of the tables of a contract's functions, with storage read at transaction
    start resolved through what any of the functions writes there."""

    __slots__ = ("_holders", "_members", "_storage")

    def __init__(
        self,
        members: list[_Instance | None],
        formals: "_Formals",
        storage: "_StorageResolver | None" = None,
    ) -> None:
        """storage resolves the members' storage reads, by default against their own writes."""
        super().__init__()
        self._members = [instance for instance in members if instance is not None]
        self._holders: dict[Variable, list[_Instance]] | None = None
        self._storage = storage or _StorageResolver(self._members, formals)

    def _keyed(self) -> Mapping[Variable, list[_Instance]]:
        holders = self._holders
        if holders is None:
            holders = dict[Variable, list[_Instance]]()
            for instance in self._members:
                for var in instance.table:
                    holders.setdefault(var, []).append(instance)
            self._holders = holders
        return holders

    def _compute(self, key: Variable) -> set[Source]:
        values: set[Source] = set()
        for instance in self._keyed()[key]:
            values |= _finish(key, instance.deps(key), self._storage, instance.function)
        return values

    @property
    def storage(self) -> "_StorageResolver":
        """How the table resolves storage reads: through the writes of these functions."""
        return self._storage

    def sources(self, deps: Iterable[Dep], function: Function) -> set[Source]:
        """deps of a variable of function with the storage reads resolved through the
        contract's writes, formals dropped."""
        return _finish(None, deps, self._storage, function)


class NonSsaTable(LazyTable[SupportedType, set[SupportedType]]):
    """convert_to_non_ssa(table): each non-SSA variable's sources, over all its versions."""

    __slots__ = ("_table", "_versions")

    def __init__(self, table: Mapping[SupportedType, set[SupportedType]]) -> None:
        super().__init__()
        self._table = table
        self._versions: dict[SupportedType, list[SupportedType]] | None = None

    def _keyed(self) -> Mapping[SupportedType, list[SupportedType]]:
        from slither.analyses.data_dependency.data_dependency import convert_variable_to_non_ssa

        versions = self._versions
        if versions is None:
            versions = dict[SupportedType, list[SupportedType]]()
            for var in self._table:
                versions.setdefault(convert_variable_to_non_ssa(var), []).append(var)
            self._versions = versions
        return versions

    def _compute(self, key: SupportedType) -> set[SupportedType]:
        from slither.analyses.data_dependency.data_dependency import convert_variable_to_non_ssa

        return {
            convert_variable_to_non_ssa(dep)
            for version in self._keyed()[key]
            for dep in self._table[version]
        }


DirectSources = tuple[set[Source], set[StorageRead]]


class _StorageResolver:
    """Variables each storage read may depend on, through any chain of storage writes: the
    direct sources of every storage read reachable from it.

    A read sees what the contract's functions leave in storage at the end of a transaction,
    and, in a function called internally, what the transaction wrote before each call
    reaching it (the callers' writes, transitively; an internal call can read a value its
    caller overwrites afterwards)."""

    def __init__(self, members: list[_Instance], formals: "_Formals") -> None:
        self._members = members
        self._formals = formals
        self._writes: dict[AccessPath, set[Dep]] | None = None
        self._callers: dict[Function, list[tuple[Function, dict[AccessPath, Deps]]]] | None = None
        self._entries: dict[Function, dict[AccessPath, set[Dep]]] = {}
        self._direct: dict[tuple[StorageRead, Function | None], DirectSources] = {}
        self._resolved: dict[tuple[StorageRead, Function | None], set[Source]] = {}

    @property
    def writers(self) -> list[Function]:
        """The functions whose writes the storage reads resolve against."""
        return [instance.function for instance in self._members]

    def resolved(self, marker: StorageRead, function: Function | None = None) -> set[Source]:
        key = (marker, function)
        cached = self._resolved.get(key)
        if cached is not None:
            return cached
        result: set[Source] = set()
        seen = {marker}
        pending = [marker]
        while pending:
            variables, nested = self._direct_of(pending.pop(), function)
            result |= variables
            for other in nested - seen:
                seen.add(other)
                pending.append(other)
        self._resolved[key] = result
        return result

    def _direct_of(self, marker: StorageRead, function: Function | None) -> DirectSources:
        key = (marker, function)
        direct = self._direct.get(key)
        if direct is None:
            direct = _direct_sources(marker, self._storage_writes())
            if function is not None:
                variables, nested = direct
                entry_variables, entry_nested = _direct_sources(marker, self._entry(function))
                direct = (variables | entry_variables, nested | entry_nested)
            self._direct[key] = direct
        return direct

    def _storage_writes(self) -> dict[AccessPath, set[Dep]]:
        if self._writes is None:
            writes: dict[AccessPath, set[Dep]] = {}
            for instance in self._members:
                for path, deps in instance.exit_paths.items():
                    root = path.root
                    if isinstance(root, StateRoot) or (
                        isinstance(root, SlotRoot) and not root.transient
                    ):
                        writes.setdefault(path, set()).update(self._formals.canonical(deps))
            self._writes = writes
        return self._writes

    def _entry(self, function: Function) -> dict[AccessPath, set[Dep]]:
        """The storage written before the calls reaching function, by any chain of callers
        among the members."""
        cached = self._entries.get(function)
        if cached is not None:
            return cached
        if self._callers is None:
            callers: dict[Function, list[tuple[Function, dict[AccessPath, Deps]]]] = {}
            for instance in self._members:
                for callee, written in instance.entry_paths:
                    callers.setdefault(callee, []).append((instance.function, written))
            self._callers = callers
        entry: dict[AccessPath, set[Dep]] = {}
        # Placed first so that recursive calls end
        self._entries[function] = entry
        pending = [function]
        reached = {function}
        while pending:
            for caller, written in self._callers.get(pending.pop(), []):
                for path, deps in written.items():
                    entry.setdefault(path, set()).update(self._formals.canonical(deps))
                if caller not in reached:
                    reached.add(caller)
                    pending.append(caller)
        return entry


class _Formals:
    """Replace formals by the parameter variables they stand for.

    The entry versions of a function's parameters are fixed once its SSA is built, and are
    computed once per function instead of once per dependency.
    """

    def __init__(self) -> None:
        self._entries: dict[Function, list[Variable | None]] = {}

    def canonical(self, deps: Iterable[Dep]) -> set[Dep]:
        result: set[Dep] = set()
        for dep in deps:
            if not isinstance(dep, Formal):
                result.add(dep)
                continue
            entries = self._entries.get(dep.function)
            if entries is None:
                entries = parameter_versions(dep.function)
                self._entries[dep.function] = entries
            param = entries[dep.index] if dep.index < len(entries) else None
            if param is not None:
                result.add(param)
        return result


def _finish(
    var: Variable | None,
    deps: Iterable[Dep],
    storage: _StorageResolver | None,
    function: Function | None = None,
) -> set[Source]:
    """The sources of var: storage reads resolved (at the contract level), formals dropped."""
    values: set[Source] = set()
    for dep in deps:
        if isinstance(dep, StorageRead):
            # A read of storage depends on the state variable read (through a pointer too)
            root = dep.path.root
            if isinstance(root, StateRoot):
                values.add(root.variable)
            if storage is not None:
                values |= storage.resolved(dep, function)
        elif not isinstance(dep, Formal):
            values.add(dep)
    if var is not None:
        values.discard(var)
    return values


def _direct_sources(marker: StorageRead, writes: dict[AccessPath, set[Dep]]) -> DirectSources:
    """What the writes overlapping a storage read stored: sources and further storage reads."""
    variables: set[Source] = set()
    nested: set[StorageRead] = set()
    for path, deps in writes.items():
        if not marker.path.may_alias(path):
            continue
        for dep in deps:
            if isinstance(dep, StorageRead):
                nested.add(dep)
            elif not isinstance(dep, Formal):
                variables.add(dep)
    return variables, nested


class _OpaqueCalls:
    """The analyses in which external call results depend on nothing, computed when first
    asked (DependencyDriver.opaque_calls), and the storage tables built on them."""

    def __init__(self) -> None:
        self.driver = DependencyDriver(opaque_calls=True)
        self.tables: dict[Contract, ContractTable] = {}


OPAQUE_CALLS: Analysis[_OpaqueCalls] = Analysis(
    "data-dependency-opaque-calls", lambda _unit: _OpaqueCalls()
)


def _opaque_replay(function: Function) -> Replay | None:
    """function's analysis with external call results depending on nothing."""
    if not function.is_implemented or not function.nodes:
        return None
    return function.compilation_unit.analyses.get(OPAQUE_CALLS).driver.analyze(function)


def opaque_contract_table(contract: Contract) -> ContractTable:
    """contract's storage, written by the analyses in which external call results depend on
    nothing: what the opaque queries' storage reads resolve against (a library's, against
    the contracts calling it). Computed when first asked."""
    unit = contract.compilation_unit
    tables = unit.analyses.get(OPAQUE_CALLS).tables
    cached = tables.get(contract)
    if cached is not None:
        return cached
    if contract.is_library:
        world = unit.analyses.get(LIBRARY_WORLDS).get(contract, frozenset({contract}))
        members = [f for f in all_functions(unit) if _in_world(f, world)]
    else:
        members = contract.functions + list(contract.modifiers)
    formals = _Formals()
    instances: list[_Instance | None] = []
    for function in members:
        replay = _opaque_replay(function)
        if replay is not None:
            instances.append(_Instance(function, replay, {}, formals))
    table = ContractTable(instances, formals)
    tables[contract] = table
    return table


def local_dependencies(
    function: Function,
    variables: Iterable[Variable],
    storage: ContractTable | None,
    through_external_calls: bool = True,
) -> tuple[set[Source], frozenset[Formal]]:
    """What variables (SSA versions of function) depend on with the function's parameters
    left unknown, whatever its callers pass: the sources, storage read at transaction start
    resolved by storage (the function's contract table) when given, and the parameters
    (with the path below them) they depend on. Without through_external_calls, an external
    call's results do not depend on its arguments."""
    driver = driver_of(function.compilation_unit)
    if not through_external_calls and driver is not None:
        replay = _opaque_replay(function)
    else:
        replay = driver.results.get(function) if driver is not None else None
    if replay is None:
        return set(), frozenset()
    deps: set[Dep] = set()
    entries = parameter_versions(function)
    for variable in variables:
        deps.update(replay.table.get(variable, ()))
        # A parameter's entry version is defined by no operation: it is the formal
        for index, parameter in enumerate(function.parameters):
            if variable is parameter or (index < len(entries) and variable is entries[index]):
                deps.add(Formal(function, index))
    return resolve_dependencies(function, deps, storage)


def resolve_dependencies(
    function: Function, deps: Iterable[Dep], storage: ContractTable | None
) -> tuple[set[Source], frozenset[Formal]]:
    """deps of a variable of function: the sources, storage reads resolved by storage when
    given, and the formals of function among them."""
    deps = list(deps)
    formals = frozenset(d for d in deps if isinstance(d, Formal) and d.function is function)
    sources = storage.sources(deps, function) if storage is not None else _finish(None, deps, None)
    return sources, formals


def ssa_versions(function: Function) -> Mapping[Variable, list[Variable]]:
    """The SSA variables of function's dependency table, by the variable they are versions
    of (SSA variables are their own key too)."""
    from slither.analyses.data_dependency.data_dependency import convert_variable_to_non_ssa

    driver = driver_of(function.compilation_unit)
    replay = driver.results.get(function) if driver is not None else None
    versions: dict[Variable, list[Variable]] = {}
    if replay is None:
        return versions
    for variable in replay.table:
        versions.setdefault(variable, []).append(variable)
        original = convert_variable_to_non_ssa(variable)
        if isinstance(original, Variable) and original is not variable:
            versions.setdefault(original, []).append(variable)
    return versions


def replay_of(function: Function, through_external_calls: bool = True) -> Replay | None:
    """The analysis of function the dependency tables were built from, or, without
    through_external_calls, the one in which external call results depend on nothing."""
    if not through_external_calls:
        return _opaque_replay(function)
    driver = driver_of(function.compilation_unit)
    return driver.results.get(function) if driver is not None else None


def driver_of(compilation_unit: "SlitherCompilationUnit") -> DependencyDriver | None:
    """The driver of the context-sensitive analysis, None with the context-insensitive one."""
    from slither.analyses.data_dependency.data_dependency import DATA_DEPENDENCY

    return compilation_unit.analyses.get(DATA_DEPENDENCY)
