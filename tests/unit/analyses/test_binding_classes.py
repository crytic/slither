"""Bindings (a declaration run in a contract) share a class exactly when they reach the same
declarations through every dispatch site they may reach (slither.analyses.binding_classes),
and the members of a class share a body unless their SSA differs."""

from slither.analyses.access_path import StateRoot
from slither.analyses.binding_classes import BINDING_CLASSES, _own_ssa_facts
from slither.analyses.reentrancy.effects import OUTER, EffectSummaries
from slither.analyses.reentrancy.state import Access, AccessKind

SOURCE = """
pragma solidity 0.8.19;

contract Base {
    uint internal x;
    function g() internal virtual { x = 1; }
    function h() internal { g(); }
    function f() public { h(); }
    function even(uint n) internal returns (bool) { return n == 0 || odd(n - 1); }
    function odd(uint n) internal returns (bool) { g(); return n != 0 && even(n - 1); }
    function loop(uint n) public returns (bool) { return even(n); }
}

contract Same is Base {}

contract Other is Base {
    uint internal y;
    function g() internal override { y = 1; }
}
"""


def _function(contract, name):
    return next(f for f in contract.functions if f.name == name)


def test_binding_classes(slither_from_solidity_source):
    with slither_from_solidity_source(SOURCE, "0.8.19") as slither:
        unit = slither.compilation_units[0]
        classes = unit.analyses.get(BINDING_CLASSES)
        base, same, other = (unit.get_contract_from_name(n)[0] for n in ("Base", "Same", "Other"))

        # Same resolutions, transitively: one class
        assert classes.key(_function(same, "f")) == classes.key(_function(base, "f"))
        assert classes.key(_function(same, "loop")) == classes.key(_function(base, "loop"))
        # f reaches g through h: Other's override splits f, h and the recursive even/odd
        for name in ("f", "h", "even", "odd", "loop"):
            assert classes.key(_function(other, name)) != classes.key(_function(base, name))
        # A class is keyed by its declaration, whatever copy is asked
        key = classes.key(_function(other, "f"))
        assert key.declaration is _function(base, "f")
        assert classes.members(key) == [_function(other, "f")]
        assert set(classes.members(classes.key(_function(base, "f")))) == {
            _function(base, "f"),
            _function(same, "f"),
        }


# OpenZeppelin's Initializable: an assembly pointer to a slot that is not a constant may refer
# to any state variable of the contract, which differs between the inheriting contracts
UNKNOWN_SLOT = """
pragma solidity 0.8.19;

abstract contract Init {
    struct S { uint64 initialized; bool initializing; }
    bytes32 private constant SLOT = keccak256("init");
    modifier initializer() {
        S storage $ = _storage();
        require(!$.initializing);
        $.initialized = 1;
        _;
    }
    function _slot() internal pure virtual returns (bytes32) { return SLOT; }
    function _storage() private pure returns (S storage $) {
        bytes32 slot = _slot();
        assembly { $.slot := slot }
    }
}

contract Small is Init {
    uint internal a;
    function initialize() public initializer { a = 1; }
}

contract Large is Small { uint internal b; }
"""

# GovernorVotesQuorumFraction: what a storage parameter refers to comes from the callers in
# the contract, here the history a derived contract passes too. The recursive call gets the
# conservative summary, which takes what the parameter refers to from the summary's entry
STORAGE_PARAMETER = """
pragma solidity 0.8.19;

contract Quorum {
    struct Trace { uint[] values; }
    Trace internal quorumHistory;
    function _lookup(Trace storage history, uint n) internal view returns (uint) {
        if (n == 0) return history.values.length;
        return _lookup(history, n - 1);
    }
    function quorum() public view returns (uint) { return _lookup(quorumHistory, 3); }
}

contract Plain is Quorum {}

contract Super is Quorum {
    Trace internal superHistory;
    function superQuorum() public view returns (uint) { return _lookup(superHistory, 3); }
}
"""


def _accessed(summaries, function, kind):
    state = summaries.entry_summary(function, {}, OUTER)
    return {
        a.path.root.variable.name
        for a in state.occurrences()
        if isinstance(a, Access) and isinstance(a.path.root, StateRoot) and a.kind is kind
    }


def _state_facts(function):
    """The state variables function's own SSA names, by place (ALIAS results aside)."""
    return {
        (place, name)
        for _, _, place, names in _own_ssa_facts(function)
        if place[0] != "alias"
        for name in names
    }


def test_unknown_slot_pointers_keep_their_own_body(slither_from_solidity_source):
    with slither_from_solidity_source(UNKNOWN_SLOT, "0.8.19") as slither:
        unit = slither.compilation_units[0]
        classes = unit.analyses.get(BINDING_CLASSES)
        small, large = (unit.get_contract_from_name(n)[0] for n in ("Small", "Large"))
        for name in ("_storage", "initialize"):
            assert classes.key(_function(small, name)) == classes.key(_function(large, name))
        # The bindings share the body's SSA: the write through $ in the modifier has an ALIAS
        # result for each state variable of both contracts, and what the modifier may write
        # is the STATE result of its invocation and an entry parameter of the body
        small_init, large_init = _function(small, "initialize"), _function(large, "initialize")
        assert classes.shares_body(small_init, large_init)
        assert _state_facts(small_init) == _state_facts(large_init)
        assert _state_facts(large_init) == {
            (("parameters", 0), "Large.b"),
            (("state", 0), "Large.b"),
        }
        summaries = EffectSummaries()
        assert _accessed(summaries, large_init, AccessKind.WRITE) == {"a", "b"}
        assert _accessed(summaries, small_init, AccessKind.WRITE) == {"a"}


def test_storage_parameter_bindings_share_a_body(slither_from_solidity_source):
    with slither_from_solidity_source(STORAGE_PARAMETER, "0.8.19") as slither:
        unit = slither.compilation_units[0]
        classes = unit.analyses.get(BINDING_CLASSES)
        contracts = [unit.get_contract_from_name(n)[0] for n in ("Quorum", "Plain", "Super")]
        lookups = [_function(c, "_lookup") for c in contracts]
        assert len({classes.key(f) for f in lookups}) == 1
        body = classes.body(lookups[0])
        assert all(classes.body(f) is body for f in lookups)
        # What history refers to comes from the callers in each contract: the summaries take
        # it from their entry, not from the body they share
        summaries = EffectSummaries()
        read = {
            c.name: _accessed(summaries, _function(c, "quorum"), AccessKind.READ) for c in contracts
        }
        assert read == {
            "Quorum": {"quorumHistory"},
            "Plain": {"quorumHistory"},
            "Super": {"quorumHistory", "superHistory"},
        }


LIBRARY_STORAGE = """
pragma solidity 0.8.19;

library Lib {
    function bump(mapping(uint => uint) storage map) internal { map[1] += 1; }
}

contract Pool {
    mapping(uint => uint) internal reserves;
    function withdraw() public virtual { Lib.bump(reserves); }
}

contract L2Pool is Pool {}
"""


def test_library_writes_through_storage_parameters(slither_from_solidity_source):
    """A library function runs on the storage its callers pass: what its nodes write through
    a storage parameter is kept, though the library declares no state variable."""
    from slither.analyses.reentrancy.pointer_accesses import _node_accesses

    with slither_from_solidity_source(LIBRARY_STORAGE, "0.8.19") as slither:
        unit = slither.compilation_units[0]
        bump = _function(unit.get_contract_from_name("Lib")[0], "bump")
        writes = {v.name for node in bump.nodes for v in _node_accesses(bump, node).writes}
        assert writes == {"reserves"}
