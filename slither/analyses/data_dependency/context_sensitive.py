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

from collections.abc import Callable, Iterable, Iterator, Mapping
from types import MappingProxyType
from typing import TYPE_CHECKING, TypeVar

from slither.analyses.access_path import AccessPath, SlotRoot, StateRoot
from slither.analyses.dataflow.markers import Formal, StorageRead
from slither.analyses.dataflow.dependency import Binding, DependencyDriver, substitute
from slither.analyses.dataflow.dependency_transfer import Dep, Replay, Source
from slither.analyses.dataflow.ssa import parameter_entry_versions
from slither.core.declarations import Function
from slither.core.variables.variable import Variable

if TYPE_CHECKING:
    from slither.core.compilation_unit import SlitherCompilationUnit

KEY_DRIVER = "DATA_DEPENDENCY_DRIVER"


def compute_context_sensitive(
    compilation_unit: "SlitherCompilationUnit", keys: tuple[str, str]
) -> None:
    """Store the SSA dependency tables under `keys` (all functions, unprotected functions).

    The tables are read-only mappings whose entries are computed when first read: most
    variables are never queried, and an entry costs as much as its transitive dependencies.
    When a function or contract has the same table from unprotected roots as from every
    root, both keys hold the same table object.
    """
    key_ssa, key_unprotected = keys
    driver = DependencyDriver()
    compilation_unit.context[KEY_DRIVER] = driver
    functions = _all_functions(compilation_unit)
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
    for contract in compilation_unit.contracts:
        members = contract.functions + list(contract.modifiers)
        everyone = [instances.get(f) for f in members]
        table = ContractTable(everyone, formals)
        contract.context[key_ssa] = table
        unprotected = [unprotected_instances.get(f) for f in members if not protected[f]]
        if len(unprotected) != len(everyone) or any(
            mine is not theirs for mine, theirs in zip(unprotected, everyone, strict=True)
        ):
            table = ContractTable(unprotected, formals)
        contract.context[key_unprotected] = table
    driver.release_summaries()


def _all_functions(compilation_unit: "SlitherCompilationUnit") -> list[Function]:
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

    def __init__(self, replay: Replay, binding: Binding, formals: "_Formals") -> None:
        self.table = replay.table
        self.exit_paths = replay.exit_paths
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
            instances[function] = _Instance(driver.analyze(function), binding, formals)
    unprotected_instances: dict[Function, _Instance] = {}
    for function in unprotected:
        binding = unprotected_bindings.get(function)
        if binding is None:
            continue
        if binding == bindings.get(function):
            unprotected_instances[function] = instances[function]
        else:
            replay = driver.analyze(function)
            unprotected_instances[function] = _Instance(replay, binding, formals)
    return instances, unprotected_instances


K = TypeVar("K")
V = TypeVar("V")


class LazyTable(Mapping[K, V]):
    """A read-only dependency table whose values are computed when first read."""

    def __init__(self, keys: Callable[[], Iterable[K]], compute: Callable[[K], V]) -> None:
        self._keys_of = keys
        self._keys: dict[K, None] | None = None
        self._compute = compute
        self._values: dict[K, V] = {}

    def _key_order(self) -> dict[K, None]:
        if self._keys is None:
            keys: dict[K, None] = {}
            for key in self._keys_of():
                keys[key] = None
            self._keys = keys
            return keys
        return self._keys

    def __getitem__(self, var: K) -> V:
        value = self._values.get(var)
        if value is None:
            if var not in self._key_order():
                raise KeyError(var)
            value = self._compute(var)
            self._values[var] = value
        return value

    def __contains__(self, var: object) -> bool:
        return var in self._key_order()

    def __iter__(self) -> Iterator[K]:
        return iter(self._key_order())

    def __len__(self) -> int:
        return len(self._key_order())


EMPTY_TABLE: Mapping[Variable, set[Source]] = MappingProxyType({})


def _function_table(instance: _Instance | None) -> Mapping[Variable, set[Source]]:
    if instance is None:
        return EMPTY_TABLE
    return LazyTable(
        lambda: instance.table.keys(), lambda var: _finish(var, instance.deps(var), None)
    )


class ContractTable(LazyTable[Variable, set[Source]]):
    """The union of the tables of a contract's functions, with storage read at transaction
    start resolved through what any of the functions writes there."""

    def __init__(self, members: list[_Instance | None], formals: "_Formals") -> None:
        self._members = [instance for instance in members if instance is not None]
        self._holders: dict[Variable, list[_Instance]] = {}
        self._storage = _StorageResolver(self._members, formals)
        super().__init__(self._merged_keys, self._entry)

    def _merged_keys(self) -> Iterable[Variable]:
        for instance in self._members:
            for var in instance.table:
                self._holders.setdefault(var, []).append(instance)
        return self._holders.keys()

    def _entry(self, var: Variable) -> set[Source]:
        merged: set[Dep] = set()
        for instance in self._holders[var]:
            merged |= instance.deps(var)
        return _finish(var, merged, self._storage)


class _StorageResolver:
    """Variables each storage read may depend on, through any chain of storage writes of the
    contract's functions: the direct sources of every storage read reachable from it."""

    def __init__(self, members: list[_Instance], formals: "_Formals") -> None:
        self._members = members
        self._formals = formals
        self._writes: dict[AccessPath, set[Dep]] | None = None
        self._direct: dict[StorageRead, tuple[set[Source], set[StorageRead]]] = {}
        self._resolved: dict[StorageRead, set[Source]] = {}

    def resolved(self, marker: StorageRead) -> set[Source]:
        cached = self._resolved.get(marker)
        if cached is not None:
            return cached
        result: set[Source] = set()
        seen = {marker}
        pending = [marker]
        while pending:
            variables, nested = self._direct_of(pending.pop())
            result |= variables
            for other in nested - seen:
                seen.add(other)
                pending.append(other)
        self._resolved[marker] = result
        return result

    def _direct_of(self, marker: StorageRead) -> tuple[set[Source], set[StorageRead]]:
        direct = self._direct.get(marker)
        if direct is None:
            direct = _direct_sources(marker, self._storage_writes())
            self._direct[marker] = direct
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
                entries = parameter_entry_versions(dep.function)
                self._entries[dep.function] = entries
            param = entries[dep.index] if dep.index < len(entries) else None
            if param is not None:
                result.add(param)
        return result


def _finish(var: Variable, deps: Iterable[Dep], storage: _StorageResolver | None) -> set[Source]:
    """The sources of var: storage reads resolved (at the contract level), formals dropped."""
    values: set[Source] = set()
    for dep in deps:
        if isinstance(dep, StorageRead):
            # A read of storage depends on the state variable read (through a pointer too)
            root = dep.path.root
            if isinstance(root, StateRoot):
                values.add(root.variable)
            if storage is not None:
                values |= storage.resolved(dep)
        elif not isinstance(dep, Formal):
            values.add(dep)
    values.discard(var)
    return values


def _direct_sources(
    marker: StorageRead, writes: dict[AccessPath, set[Dep]]
) -> tuple[set[Source], set[StorageRead]]:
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


def driver_of(compilation_unit: "SlitherCompilationUnit") -> DependencyDriver | None:
    """The driver of the context-sensitive analysis, if it ran on `compilation_unit`."""
    driver = compilation_unit.context.get(KEY_DRIVER)
    return driver if isinstance(driver, DependencyDriver) else None
