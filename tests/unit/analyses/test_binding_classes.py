"""Bindings (a declaration run in a contract) share a class exactly when they reach the same
declarations through every dispatch site they may reach (slither.analyses.binding_classes)."""

from slither.analyses.binding_classes import BINDING_CLASSES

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
# the contract, here the history a derived contract passes too
STORAGE_PARAMETER = """
pragma solidity 0.8.19;

library History {
    struct Trace { uint[] values; }
    function latest(Trace storage self) internal view returns (uint) {
        return self.values.length == 0 ? 0 : self.values[self.values.length - 1];
    }
}

contract Quorum {
    using History for History.Trace;
    History.Trace internal quorumHistory;
    function _lookup(History.Trace storage history) internal view returns (uint) {
        return history.latest();
    }
    function quorum() public view returns (uint) { return _lookup(quorumHistory); }
}

contract Plain is Quorum {}

contract Super is Quorum {
    History.Trace internal superHistory;
    function superQuorum() public view returns (uint) { return _lookup(superHistory); }
}
"""


def test_unknown_slot_pointers_split_classes(slither_from_solidity_source):
    with slither_from_solidity_source(UNKNOWN_SLOT, "0.8.19") as slither:
        unit = slither.compilation_units[0]
        classes = unit.analyses.get(BINDING_CLASSES)
        small, large = (unit.get_contract_from_name(n)[0] for n in ("Small", "Large"))
        small_key = classes.key(_function(small, "_storage"))
        large_key = classes.key(_function(large, "_storage"))
        assert small_key.resolutions == large_key.resolutions
        assert small_key != large_key
        # The modified function reaches the pointer through the modifier: it splits too
        assert classes.key(_function(small, "initialize")) != classes.key(
            _function(large, "initialize")
        )


def test_storage_parameter_pointers_split_classes(slither_from_solidity_source):
    with slither_from_solidity_source(STORAGE_PARAMETER, "0.8.19") as slither:
        unit = slither.compilation_units[0]
        classes = unit.analyses.get(BINDING_CLASSES)
        quorum, plain, super_ = (
            unit.get_contract_from_name(n)[0] for n in ("Quorum", "Plain", "Super")
        )
        assert classes.key(_function(plain, "_lookup")) == classes.key(_function(quorum, "_lookup"))
        plain_key = classes.key(_function(plain, "_lookup"))
        super_key = classes.key(_function(super_, "_lookup"))
        assert plain_key.resolutions == super_key.resolutions
        assert plain_key != super_key
