"""Access paths shared by the analyses: aliasing, precision and widening."""

from slither.analyses.access_path import (
    ANY_ELEMENT,
    CALLER,
    MAX_DEPTH,
    OTHER_CALLER,
    TOP,
    AccessPath,
    Const,
    Element,
    Field,
    Hashed,
    LocalRoot,
    Opaque,
    ParamRoot,
    RemoteRoot,
    SlotRoot,
    StateRoot,
    Sym,
    keys_may_alias,
)
from slither.core.variables.local_variable import LocalVariable
from slither.core.variables.state_variable import StateVariable


def _state(name: str) -> StateVariable:
    variable = StateVariable()
    variable.name = name
    return variable


M = _state("m")
S = _state("s")
T = _state("t")
A = _state("a")


def _path(variable: StateVariable, *steps: Field | Element) -> AccessPath:
    return AccessPath(StateRoot(variable), steps)


def _key(value: int | str) -> Element:
    return Element(Const(value) if isinstance(value, int) else Sym(value))


def test_prefix_aliases_its_children() -> None:
    assert _path(S).may_alias(_path(S, Field("a")))
    assert _path(S).is_prefix_of(_path(S, Field("a")))
    assert not _path(S, Field("a")).is_prefix_of(_path(S))
    assert not _path(S).may_alias(_path(T))


def test_caller_identities() -> None:
    assert keys_may_alias(CALLER, CALLER)
    assert not keys_may_alias(CALLER, OTHER_CALLER)
    assert keys_may_alias(CALLER, Sym("re:f.to"))


def test_paths_are_widened_at_the_maximal_depth() -> None:
    deep = _path(S).extend_all(tuple(Field(f"f{i}") for i in range(MAX_DEPTH + 2)))
    assert deep.truncated and len(deep.steps) == MAX_DEPTH
    assert not deep.is_precise
    below = _path(S).extend_all(tuple(Field(f"f{i}") for i in range(MAX_DEPTH)))
    assert deep.may_alias(below.extend(Field("other")))


LIBRARY = """
library L {
    struct S { uint256[] a; }
    function set(S storage s, uint256 i) internal { s.a[i] = 1; }
}
"""


def test_rebase_substitutes_a_parameter_root(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(LIBRARY) as slither:
        function = slither.get_contract_from_name("L")[0].functions[0]
        root = ParamRoot(function, 0)
        assert str(root) == "set.s"
        parameter = AccessPath(root, (Field("a"), ANY_ELEMENT))
        truncated = AccessPath(root, (Field("a"),), truncated=True)
        base = _path(S, _key(3))
        assert parameter.rebase(base) == _path(S, _key(3), Field("a"), ANY_ELEMENT)
        assert truncated.rebase(base).truncated
        assert not parameter.may_alias(_path(S))


def test_remote_roots_depend_on_the_instance() -> None:
    first = AccessPath(RemoteRoot(M, Const(1)))
    second = AccessPath(RemoteRoot(M, Const(2)))
    unknown = AccessPath(RemoteRoot(M, Sym("f.a")))
    assert not first.may_alias(second)
    assert first.may_alias(unknown)
    assert not first.may_alias(_path(M))
    assert not AccessPath(RemoteRoot(M, TOP)).is_precise


def test_hashed_slots_differ_from_constant_slots() -> None:
    """A keccak256 slot is any key but a constant one (collisions are negligible); a slot
    computed from it (keccak + offset) is an unknown key again, which may be anything."""
    hashed = AccessPath(SlotRoot(Hashed("site"), True))
    assert not hashed.may_alias(AccessPath(SlotRoot(Const(0), True)))
    assert not keys_may_alias(Const(2**255), Hashed("site"))
    assert keys_may_alias(Hashed("site"), Hashed("other"))
    assert keys_may_alias(Hashed("site"), Opaque("offset"))
    assert keys_may_alias(Hashed("site"), TOP)
    assert not hashed.is_precise


def test_memory_roots() -> None:
    local = LocalVariable()
    local.name = "x"
    path = AccessPath(LocalRoot(local), (Field("a"),))
    assert str(path) == "x.a"
    assert str(AccessPath(LocalRoot(local), (ANY_ELEMENT,), truncated=True)) == "x[*]..."
    assert not path.may_alias(_path(S, Field("a")))


def test_path_map_finds_exactly_the_aliasing_paths() -> None:
    """PathMap.aliasing compares a path only with the groups that may alias it, and finds
    the same paths, in the same order, as comparing it with every path."""
    from itertools import product

    from slither.analyses.access_path import ANY_ROOT, FRESH, LENGTH, PathMap

    keys = [Const(1), Const(2), CALLER, OTHER_CALLER, TOP, FRESH, Opaque("o"), Hashed("h")]
    roots = [
        StateRoot(M),
        StateRoot(S),
        SlotRoot(Const(0)),
        SlotRoot(TOP),
        SlotRoot(Const(0), transient=True),
        RemoteRoot(M, CALLER),
        RemoteRoot(M, TOP),
        ANY_ROOT,
    ]
    firsts: list[tuple] = [(), (Field("a"),), (Field("b"),), (LENGTH,)]
    firsts += [(Element(k),) for k in keys]
    paths = [AccessPath(r, s) for r, s in product(roots, firsts)]
    paths += [AccessPath(StateRoot(M), (Element(k), Field("a"))) for k in keys]
    index: PathMap[int] = PathMap()
    for position, path in enumerate(reversed(paths)):
        index[path] = position
    del index[paths[3]]
    index[paths[3]] = -1
    for query in paths:
        assert index.aliasing(query) == [p for p in index if p.may_alias(query)], query
