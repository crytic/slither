"""Access paths shared by the analyses: aliasing, precision and widening."""

from slither.analyses.access_path import (
    ANY_ELEMENT,
    ANY_PATH,
    CALLER,
    FRESH,
    LENGTH,
    MAX_DEPTH,
    OTHER_CALLER,
    TOP,
    AccessPath,
    Const,
    Element,
    Field,
    GhostRoot,
    Hashed,
    AllocRoot,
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


def test_struct_fields_do_not_alias() -> None:
    assert not _path(S, Field("a")).may_alias(_path(S, Field("b")))
    assert _path(S, Field("a")).may_alias(_path(S, Field("a")))


def test_prefix_aliases_its_children() -> None:
    assert _path(S).may_alias(_path(S, Field("a")))
    assert _path(S).is_prefix_of(_path(S, Field("a")))
    assert not _path(S, Field("a")).is_prefix_of(_path(S))
    assert not _path(S).may_alias(_path(T))


def test_constant_and_symbolic_keys() -> None:
    assert not _path(M, _key(1)).may_alias(_path(M, _key(2)))
    assert _path(M, _key(1)).may_alias(_path(M, _key("f.to")))
    assert _path(M, _key(1)).may_alias(_path(M, ANY_ELEMENT))


def test_caller_identities() -> None:
    assert keys_may_alias(CALLER, CALLER)
    assert not keys_may_alias(CALLER, OTHER_CALLER)
    assert keys_may_alias(CALLER, Sym("re:f.to"))


def test_fresh_index_differs_from_bound_checked_indexes() -> None:
    fresh = _path(A, Element(FRESH))
    assert not fresh.may_alias(_path(A, _key("f.id")))
    assert not fresh.may_alias(_path(A, _key(0)))
    assert fresh.may_alias(_path(A, ANY_ELEMENT))
    assert fresh.may_alias(_path(A, Element(FRESH)))


def test_array_length_is_apart_from_elements_and_fields() -> None:
    length = AccessPath(StateRoot(A), (LENGTH,))
    assert not length.may_alias(_path(A, ANY_ELEMENT))
    assert not length.may_alias(_path(A, Field("length")))
    assert length.may_alias(AccessPath(StateRoot(A), (LENGTH,)))


def test_opaque_keys_may_be_anything() -> None:
    opaque = _path(M, Element(Opaque(("load", "owner"))))
    assert opaque.may_alias(_path(M, _key(1)))
    assert not opaque.is_precise
    assert opaque != _path(M, Element(Opaque(("load", "admin"))))


def test_paths_with_symbolic_keys_are_precise() -> None:
    assert _path(M, Element(CALLER)).is_precise
    assert _path(M, _key(1)).is_precise
    assert not _path(M, ANY_ELEMENT).is_precise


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


def test_raw_slots() -> None:
    assert not AccessPath(SlotRoot(Const(1))).may_alias(AccessPath(SlotRoot(Const(2))))
    assert AccessPath(SlotRoot(Const(1))).may_alias(AccessPath(SlotRoot(TOP)))
    assert not AccessPath(SlotRoot(Const(1))).may_alias(AccessPath(SlotRoot(Const(1), True)))
    assert str(AccessPath(SlotRoot(Const(7), True))) == "tslot(7)"
    assert not AccessPath(SlotRoot(TOP)).is_precise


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


def test_allocation_sites_are_weakly_updated() -> None:
    first, second = AccessPath(AllocRoot("a")), AccessPath(AllocRoot("b"))
    assert not first.may_alias(second)
    assert first.may_alias(AccessPath(AllocRoot("a", "label")))
    assert not first.is_precise


def test_unknown_storage_aliases_every_root() -> None:
    assert ANY_PATH.may_alias(_path(M, _key(1)))
    assert ANY_PATH.may_alias(AccessPath(SlotRoot(Const(1))))
    assert not ANY_PATH.is_precise
    assert not AccessPath(GhostRoot("lock")).may_alias(_path(M))


def test_memory_roots() -> None:
    local = LocalVariable()
    local.name = "x"
    path = AccessPath(LocalRoot(local), (Field("a"),))
    assert str(path) == "x.a"
    assert str(AccessPath(LocalRoot(local), (ANY_ELEMENT,), truncated=True)) == "x[*]..."
    assert not path.may_alias(_path(S, Field("a")))
