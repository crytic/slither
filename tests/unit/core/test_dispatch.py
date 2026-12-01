"""Every reference to a contract's function or modifier whose target depends on the contract a
body runs in has a dispatch site (slither.core.declarations.dispatch); in each binding of the
body, the site resolves to the binding's target."""

from slither.core.declarations.binding import CallKind, function_value
from slither.core.declarations.dispatch import Dispatch
from slither.core.declarations.dispatch import _resolve as resolve_site
from slither.core.declarations.function_contract import FunctionContract
from slither.slithir.utils.dispatch_check import check_dispatch
from tests.utils import find_function


SOURCE = """
pragma solidity 0.8.19;

library Lib {
    function run(function() internal view returns (uint) f) internal view returns (uint) {
        return f();
    }
}

contract Root {
    uint public x;
    modifier m() virtual { x = 1; _; }
    function g() internal virtual returns (uint) { return 1; }
    function p() private pure returns (uint) { return 2; }
    function clock() internal view virtual returns (uint) { return block.number; }
    function v() public virtual returns (uint) { return 3; }
    function f() public m returns (uint) {
        return g() + p() + Lib.run(clock) + this.v();
    }
    function q() public Root.m returns (uint) { return Root.g(); }
}

contract Mid is Root {
    modifier m() override { x = 2; _; }
    function g() internal override returns (uint) { return 4; }
    function clock() internal view override returns (uint) { return block.timestamp; }
    function v() public override returns (uint) { return 5; }
}

contract Leaf is Mid {}

contract Top {
    function s() public virtual returns (uint) { return 10; }
}

contract Left is Top {
    function s() public virtual override returns (uint) { return super.s() + 1; }
}

contract Right is Top {
    function s() public virtual override returns (uint) { return super.s() + 2; }
}

contract Diamond is Left, Right {
    function s() public override(Left, Right) returns (uint) { return super.s(); }
}
"""


def _calls(binding):
    """The internal calls of binding, with what each reaches in it"""
    return [(c.operation, c.target) for c in binding.calls if c.kind is CallKind.INTERNAL]


def test_dispatch_sites(slither_from_solidity_source):
    with slither_from_solidity_source(SOURCE, "0.8.19") as slither:
        unit = slither.compilation_units[0]
        assert check_dispatch(unit) == []
        leaf = unit.get_contract_from_name("Leaf")[0]
        mid = unit.get_contract_from_name("Mid")[0]
        root = unit.get_contract_from_name("Root")[0]

        f = find_function(leaf, "f")
        assert f.entry_point is f.function.entry_point
        targets = {ir.function.name: (ir, target) for ir, target in _calls(f)}
        # virtual call and modifier: Mid's overrides
        assert targets["g"][1].contract_declarer is mid
        assert targets["g"][0].dispatch.kind is Dispatch.VIRTUAL
        assert targets["m"][1].contract_declarer is mid
        # private: the declaration, bound to Leaf
        assert targets["p"][0].dispatch.kind is Dispatch.STATIC
        assert targets["p"][1].contract is leaf
        # function value: Mid's override of clock, whose site names Root's declaration
        values = [
            (node, v)
            for node in f.nodes
            for ir in node.irs
            for v in ir.read
            if isinstance(v, FunctionContract) and v.name == "clock"
        ]
        assert values
        reached = [function_value(f, n, v) for n, v in values]
        assert all(isinstance(r, FunctionContract) and r.contract_declarer is mid for r in reached)
        assert all(n.dispatch_sites[v].target.contract_declarer is root for n, v in values)
        # this.v(): Mid's override
        called = [c.target for c in f.calls if c.kind is CallKind.EXTERNAL]
        assert [c.contract_declarer for c in called if isinstance(c, FunctionContract)] == [mid]

        # Root.m and Root.g name Root's declarations, whatever the contract
        q = find_function(leaf, "q")
        assert {(t.name, t.contract_declarer) for _, t in _calls(q)} == {
            ("m", root),
            ("g", root),
        }

        # Diamond linearizes to Diamond, Right, Left, Top: super in Right reaches Left in
        # Diamond, Top in Right, bound to the contract the body runs in
        diamond = unit.get_contract_from_name("Diamond")[0]
        left = unit.get_contract_from_name("Left")[0]
        right = unit.get_contract_from_name("Right")[0]
        top = unit.get_contract_from_name("Top")[0]
        right_s = next(
            f for f in diamond.functions if f.name == "s" and f.contract_declarer is right
        )
        ((super_call, super_target),) = _calls(right_s)
        assert super_call.dispatch.kind is Dispatch.SUPER
        assert super_target.contract_declarer is left
        assert super_target.contract is diamond
        assert super_call.dispatch.target.contract_declarer is top
        in_right = resolve_site(super_call.dispatch, right)
        assert in_right.contract_declarer is top
        assert in_right.contract is right


# solc's semanticTests functionCall/inheritance/super_skip_unimplemented_in_{abstract_contract,
# interface}: super skips a declaration without a body
SUPER_SKIPS_UNIMPLEMENTED = """
pragma solidity 0.8.19;

contract A {
    function f() public virtual returns (uint) { return 42; }
}

interface I {
    function f() external returns (uint);
}

abstract contract J {
    function f() external virtual returns (uint);
}

contract C is A, I {
    function f() public override(A, I) returns (uint) { return super.f() + 1; }
}

contract D is A, J {
    function f() public override(A, J) returns (uint) { return super.f() + 1; }
}
"""


def test_super_skips_unimplemented_declarations(slither_from_solidity_source):
    with slither_from_solidity_source(SUPER_SKIPS_UNIMPLEMENTED, "0.8.19") as slither:
        unit = slither.compilation_units[0]
        a = unit.get_contract_from_name("A")[0]
        for name in ("C", "D"):
            contract = unit.get_contract_from_name(name)[0]
            f = next(
                g for g in contract.functions if g.name == "f" and g.contract_declarer is contract
            )
            ((_, target),) = _calls(f)
            assert target.contract_declarer is a
            assert target.is_implemented


# solc semantic test variables/public_state_overridding.sol, with a self call from the base
GETTER_OVERRIDES = """
pragma solidity 0.8.19;

contract Base {
    function value() external view virtual returns (uint256) { return 5; }
    function read() public view returns (uint256) { return this.value(); }
}

contract Derived is Base {
    uint256 public override value;
}
"""


def test_self_call_reaches_overriding_getter(slither_from_solidity_source):
    """this.value() in a body of Base reaches the getter of Derived's public variable when it
    runs in Derived, though the shared IR names Base.value."""
    with slither_from_solidity_source(GETTER_OVERRIDES, "0.8.19") as slither:
        unit = slither.compilation_units[0]
        base = unit.get_contract_from_name("Base")[0]
        derived = unit.get_contract_from_name("Derived")[0]

        def target(contract):
            read = find_function(contract, "read")
            (call,) = [c for c in read.calls if c.kind is CallKind.EXTERNAL]
            return call.target

        assert target(base) is find_function(base, "value")
        assert target(derived) is derived.get_state_variable_from_name("value")
