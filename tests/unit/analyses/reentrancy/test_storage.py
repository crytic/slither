"""Aliasing of symbolic storage paths."""

from slither.analyses.reentrancy.storage import (
    FRESH_INDEX,
    OTHER_SENDER,
    SENDER,
    TOP,
    Const,
    Field,
    Key,
    Root,
    RootKind,
    StoragePath,
    Stored,
    Sym,
    paths_may_alias,
    values_may_alias,
)


def _path(name: str, *accessors: Field | Key) -> StoragePath:
    return StoragePath(Root(RootKind.VARIABLE, name), accessors)


def test_struct_fields_do_not_alias() -> None:
    assert not paths_may_alias(_path("C.s", Field("a")), _path("C.s", Field("b")))
    assert paths_may_alias(_path("C.s", Field("a")), _path("C.s", Field("a")))


def test_prefix_aliases_its_children() -> None:
    assert paths_may_alias(_path("C.s"), _path("C.s", Field("a")))
    assert not paths_may_alias(_path("C.s"), _path("C.t"))


def test_constant_keys() -> None:
    assert not paths_may_alias(_path("C.m", Key(Const(1))), _path("C.m", Key(Const(2))))
    assert paths_may_alias(_path("C.m", Key(Const(1))), _path("C.m", Key(Sym("f.to"))))
    assert paths_may_alias(_path("C.m", Key(Const(1))), _path("C.m", Key(TOP)))


def test_caller_identities() -> None:
    assert values_may_alias(Sym(SENDER), Sym(SENDER))
    assert not values_may_alias(Sym(SENDER), Sym(OTHER_SENDER))
    assert values_may_alias(Sym(SENDER), Sym("re:f.to"))


def test_fresh_index_differs_from_bound_checked_indexes() -> None:
    fresh = _path("C.a", Key(Sym(FRESH_INDEX)))
    assert not paths_may_alias(fresh, _path("C.a", Key(Sym("f.id"))))
    assert not paths_may_alias(fresh, _path("C.a", Key(Const(0))))
    assert paths_may_alias(fresh, _path("C.a", Key(TOP)))


def test_array_length_is_apart_from_elements() -> None:
    assert not paths_may_alias(_path("C.a", Field("length")), _path("C.a", Key(TOP)))


def test_exact_paths() -> None:
    assert _path("C.m", Key(Sym(SENDER))).is_exact
    assert not _path("C.m", Key(TOP)).is_exact
    assert not _path("C.m", Key(Stored(_path("C.k"), frozenset()))).is_exact


def test_remote_roots_depend_on_the_instance() -> None:
    first = StoragePath(Root(RootKind.REMOTE, "Counter.counter", Const(1)))
    second = StoragePath(Root(RootKind.REMOTE, "Counter.counter", Const(2)))
    unknown = StoragePath(Root(RootKind.REMOTE, "Counter.counter", Sym("f.a")))
    assert not paths_may_alias(first, second)
    assert paths_may_alias(first, unknown)
    assert not paths_may_alias(first, _path("Counter.counter"))
