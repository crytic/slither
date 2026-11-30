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

from collections.abc import Iterable, Sequence
from typing import TYPE_CHECKING

from slither.analyses.access_path import AccessPath, SlotRoot, StateRoot
from slither.analyses.dataflow.markers import Formal, StorageRead
from slither.analyses.dataflow.dependency import Binding, DependencyDriver, substitute
from slither.analyses.dataflow.dependency_transfer import Dep, Source
from slither.analyses.dataflow.ssa import parameter_entry_versions
from slither.core.declarations import Function
from slither.core.variables.variable import Variable

if TYPE_CHECKING:
    from slither.core.compilation_unit import SlitherCompilationUnit

KEY_DRIVER = "DATA_DEPENDENCY_DRIVER"

Table = dict[Variable, set[Dep]]


def compute_context_sensitive(
    compilation_unit: "SlitherCompilationUnit", keys: tuple[str, str]
) -> None:
    """Store the SSA dependency tables under `keys` (all functions, unprotected functions).

    When a function or contract has the same table from unprotected roots as from every
    root, both keys hold the same table object: the tables are read-only.
    """
    key_ssa, key_unprotected = keys
    driver = DependencyDriver()
    compilation_unit.context[KEY_DRIVER] = driver
    functions = _all_functions(compilation_unit)
    formals = _Formals()
    raw, raw_unprotected = _function_tables(driver, functions, formals)
    for function in functions:
        table = _finish(raw[function], None)
        function.context[key_ssa] = table
        if raw_unprotected[function] is not raw[function]:
            table = _finish(raw_unprotected[function], None)
        function.context[key_unprotected] = table
    # A library's internal functions run on the storage of the contracts calling them, which
    # every function of the unit may write
    library_writes: dict[bool, Storage] = {}

    def writes(writers: Sequence[Function], library: bool, with_protected: bool) -> Storage:
        if not library:
            return _storage_writes(driver, writers, formals)
        if with_protected not in library_writes:
            everyone = [f for f in functions if with_protected or not f.is_protected()]
            library_writes[with_protected] = _storage_writes(driver, everyone, formals)
        return library_writes[with_protected]

    for contract in compilation_unit.contracts:
        members = contract.functions + list(contract.modifiers)
        unprotected = [f for f in members if not f.is_protected()]
        library = contract.is_library
        storage = writes(members, library, True)
        table = _contract_table(raw, members, storage)
        contract.context[key_ssa] = table
        same = len(unprotected) == len(members) and all(
            raw_unprotected[f] is raw[f] for f in members
        )
        if not same or library:
            storage = writes(unprotected, library, False)
            table = _contract_table(raw_unprotected, unprotected, storage)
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


def _function_tables(
    driver: DependencyDriver, functions: list[Function], formals: "_Formals"
) -> tuple[dict[Function, Table], dict[Function, Table]]:
    """Each function's table in all its contexts: from every root, and from unprotected roots.

    A table from unprotected roots is kept only for unprotected functions. It is the table
    from every root, as the same object, when the function's contexts bind it the same way.
    """
    unprotected = [f for f in functions if not f.is_protected()]
    bindings = driver.context_bindings(functions)
    unprotected_bindings = driver.context_bindings(unprotected)
    raw = _instantiate(driver, bindings, functions, formals)
    differing = [f for f in unprotected if unprotected_bindings.get(f) != bindings.get(f)]
    raw_unprotected = _instantiate(driver, unprotected_bindings, differing, formals)
    for function in unprotected:
        raw_unprotected.setdefault(function, raw[function])
    for function in functions:
        raw_unprotected.setdefault(function, {})
    return raw, raw_unprotected


def _instantiate(
    driver: DependencyDriver,
    bindings: dict[Function, Binding],
    functions: list[Function],
    formals: "_Formals",
) -> dict[Function, Table]:
    tables: dict[Function, Table] = {}
    for function in functions:
        binding = bindings.get(function)
        if binding is None:
            tables[function] = {}
            continue
        table = driver.analyze(function).table
        tables[function] = {
            var: formals.canonical(substitute(deps, binding)) for var, deps in table.items()
        }
    return tables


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


def _finish(
    table: Table, resolved: dict[StorageRead, set[Source]] | None
) -> dict[Variable, set[Source]]:
    result: dict[Variable, set[Source]] = {}
    for var, deps in table.items():
        values: set[Source] = set()
        for dep in deps:
            if isinstance(dep, StorageRead):
                # A read of storage depends on the state variable read (through a pointer too)
                root = dep.path.root
                if isinstance(root, StateRoot):
                    values.add(root.variable)
                if resolved is not None:
                    values |= resolved.get(dep, set())
            elif not isinstance(dep, Formal):
                values.add(dep)
        values.discard(var)
        result[var] = values
    return result


Storage = dict[AccessPath, set[Dep]]


def _contract_table(
    raw: dict[Function, Table], members: Sequence[Function], storage: Storage
) -> dict[Variable, set[Source]]:
    """The table of the members, whose storage reads see the writes in storage"""
    merged: Table = {}
    for function in members:
        for var, deps in raw.get(function, {}).items():
            merged.setdefault(var, set()).update(deps)
    markers = {d for deps in merged.values() for d in deps if isinstance(d, StorageRead)}
    return _finish(merged, resolve_storage(markers, storage))


def _storage_writes(
    driver: DependencyDriver, members: Sequence[Function], formals: _Formals
) -> Storage:
    writes: Storage = {}
    for function in members:
        for path, deps in driver.analyze(function).exit_paths.items():
            root = path.root
            if isinstance(root, StateRoot) or (isinstance(root, SlotRoot) and not root.transient):
                writes.setdefault(path, set()).update(formals.canonical(deps))
    return writes


def resolve_storage(
    markers: set[StorageRead], writes: dict[AccessPath, set[Dep]]
) -> dict[StorageRead, set[Source]]:
    """Variables each storage read may depend on, through any chain of storage writes."""
    direct: dict[StorageRead, tuple[set[Source], set[StorageRead]]] = {}
    pending = list(markers)
    while pending:
        marker = pending.pop()
        if marker not in direct:
            direct[marker] = _direct_sources(marker, writes)
            pending.extend(direct[marker][1])
    resolved = {marker: set(entry[0]) for marker, entry in direct.items()}
    changed = True
    while changed:
        changed = False
        for marker, (_, nested) in direct.items():
            before = len(resolved[marker])
            for other in nested:
                resolved[marker] |= resolved[other]
            changed = changed or len(resolved[marker]) != before
    return resolved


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
