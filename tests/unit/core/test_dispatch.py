"""Every reference to a contract's function or modifier whose target depends on the contract a
body runs in has a dispatch site (slither.core.declarations.dispatch); each site resolves to the
copy's target, and the IR of each inherited copy is its declaration's once references are
replaced by their sites."""

from slither.core.declarations.dispatch import Dispatch, declaration_of
from slither.core.declarations.dispatch import _resolve as resolve_site
from slither.core.declarations.function_contract import FunctionContract
from slither.slithir.operations import HighLevelCall, InternalCall
from slither.slithir.utils.dispatch_check import check_dispatch, copy_differences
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


def _calls(function):
    return [ir for node in function.nodes for ir in node.irs if isinstance(ir, InternalCall)]


def test_dispatch_sites(slither_from_solidity_source):
    with slither_from_solidity_source(SOURCE, "0.8.19") as slither:
        unit = slither.compilation_units[0]
        assert check_dispatch(unit) == []
        leaf = unit.get_contract_from_name("Leaf")[0]
        mid = unit.get_contract_from_name("Mid")[0]
        root = unit.get_contract_from_name("Root")[0]

        f = find_function(leaf, "f")
        assert copy_differences(declaration_of(f), f) == []
        targets = {ir.function.name: ir for ir in _calls(f)}
        # virtual call and modifier: Mid's overrides
        assert targets["g"].function.contract_declarer is mid
        assert targets["g"].dispatch.kind is Dispatch.VIRTUAL
        assert targets["m"].function.contract_declarer is mid
        # private: the declaration, bound to Leaf
        assert targets["p"].dispatch.kind is Dispatch.STATIC
        assert targets["p"].function.contract is leaf
        # function value: Mid's override of clock, whose site names Root's declaration
        values = [
            (node, v)
            for node in f.nodes
            for ir in node.irs
            for v in ir.read
            if isinstance(v, FunctionContract) and v.name == "clock"
        ]
        assert values and all(v.contract_declarer is mid for _, v in values)
        assert all(n.dispatch_sites[v].target.contract_declarer is root for n, v in values)
        # this.v(): Mid's override
        self_calls = [ir for node in f.nodes for ir in node.irs if type(ir) is HighLevelCall]
        called = [ir.called_function for ir in self_calls]
        assert [c.contract_declarer for c in called if isinstance(c, FunctionContract)] == [mid]

        # Root.m and Root.g name Root's declarations, whatever the contract
        q = find_function(leaf, "q")
        assert {(ir.function.name, ir.function.contract_declarer) for ir in _calls(q)} == {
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
        (super_call,) = _calls(right_s)
        assert super_call.dispatch.kind is Dispatch.SUPER
        assert super_call.function.contract_declarer is left
        assert super_call.function.contract is diamond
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
            (super_call,) = _calls(f)
            assert super_call.function.contract_declarer is a
            assert super_call.function.is_implemented
