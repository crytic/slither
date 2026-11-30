"""SSA, dominators and the IR text round trip on whole programs.

Set SLITHER_STRUCTURE_TARGETS to a list of built project directories (separated by the path
separator) to check every function of real projects, as `difffuzz structure` does.
"""

import os
from pathlib import Path

import pytest

from slither import Slither
from slither.core.cfg.node import Node
from slither.slithir.utils.structure_check import check_slither

DATA = Path(__file__).resolve().parents[1] / "interpreter" / "test_data"
PROGRAMS = ["taint_flows.sol", "reentrancy_gaps.sol", "storage_pointers.sol"]
TARGETS = [t for t in os.environ.get("SLITHER_STRUCTURE_TARGETS", "").split(os.pathsep) if t]


@pytest.mark.parametrize("name", PROGRAMS)
def test_programs_are_well_formed(name: str, solc_binary_path) -> None:
    slither = Slither(str(DATA / name), solc=solc_binary_path("0.8.28"))
    report = check_slither(slither)
    assert report.functions >= 5
    assert report.problems == {}


def test_check_reports_wrong_dominators(solc_binary_path, monkeypatch) -> None:
    """A CFG whose nodes dominate only themselves is reported."""
    slither = Slither(str(DATA / "taint_flows.sol"), solc=solc_binary_path("0.8.28"))
    monkeypatch.setattr(Node, "dominators", property(lambda self: {self}))
    report = check_slither(slither, ("dominators",))
    assert report.problems.get("dominators")


VOID_TERNARY = """
interface I {
    function take() external;
    function mint() external;
}
contract C {
    function f(I i, bool c) external {
        c ? i.take() : i.mint();
    }
}
"""


def test_void_ternary_is_well_formed(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(VOID_TERNARY, "0.8.28") as slither:
        assert check_slither(slither).problems == {}


# solc semanticTests array/delete/memory_bytes_delete_element.sol: the delete redefined the
# temporary bytes(s)
DELETE_THROUGH_CONVERSION = """
contract C {
    function f() external pure returns (string memory) {
        string memory s = "abcdefgh";
        delete bytes(s)[2];
        return s;
    }
}
"""


# solc semanticTests structs/copy_recursive_struct_memory_source_contains_target.sol: the store
# read the version of root before the one it defines
STORE_READING_ITS_TARGET = """
contract C {
    struct Node {
        Node[] children;
        uint256 balance;
    }
    function f() external pure returns (uint256) {
        Node memory root;
        root.children = new Node[](2);
        root.children[0] = root;
        return root.children[0].balance;
    }
}
"""


@pytest.mark.parametrize("source", [DELETE_THROUGH_CONVERSION, STORE_READING_ITS_TARGET])
def test_stores_are_well_formed(source: str, slither_from_solidity_source) -> None:
    with slither_from_solidity_source(source, "0.8.28") as slither:
        assert check_slither(slither).problems == {}


# Minimized from the real code whose IR text did not round trip
ROUND_TRIPS = {
    # solady JSONParserLib.decodeString: a Yul function was rebuilt without its parameters
    "yul-function": """
contract C {
    function f(uint256 x) external pure returns (uint256 r) {
        assembly {
            function chr(p) -> c {
                c := add(p, 1)
            }
            r := chr(x)
        }
    }
}
""",
    # The names of the arguments of errors and events were dropped
    "named-arguments": """
contract C {
    error E(uint256 a, uint256 b);
    event Ev(uint256 a, uint256 b);
    function f() external {
        emit Ev({b: 1, a: 2});
        revert E({b: 1, a: 2});
    }
}
""",
    # solady EnumerableMapLib: a storage parameter referred to its caller's placeholder too,
    # printed with the same name as its own
    "storage-parameter-of-caller": """
library L {
    struct S {
        uint256 v;
    }
    modifier m(S storage s) {
        s.v++;
        _;
    }
    function f(S storage s) internal m(s) {
        s.v += 1;
    }
}
contract C {
    L.S s;
    function g() external {
        L.f(s);
    }
}
""",
    # INIT_ARRAY and the PHI of a parameter hold internal functions
    "function-values": """
contract C {
    function a(uint256 x) internal pure returns (uint256) {
        return x;
    }
    function call(function(uint256) internal pure returns (uint256) h) internal pure returns (uint256) {
        return h(1);
    }
    function f() external pure returns (uint256) {
        function(uint256) internal pure returns (uint256)[1] memory fs = [a];
        return fs[0](2) + call(a);
    }
}
""",
    # A conditional of functions was typed with the type of its first function (selector of
    # f whatever c) or with its return types
    "function-conditional": """
contract C {
    function f() external {}
    function g() external {}
    function x() internal pure returns (uint256) {
        return 1;
    }
    function y() internal pure returns (uint256) {
        return 2;
    }
    function h(bool c) external view returns (bytes4, uint256) {
        return ((c ? this.f : this.g).selector, (c ? x : y)());
    }
}
""",
    # solady MinHeapLib.smallest: the Yul functions of two overloads had one canonical name,
    # and the contract kept only one of them
    "yul-functions-of-overloads": """
library L {
    function f(uint256 x) internal pure returns (uint256 r) {
        assembly {
            function g(a) -> b { b := add(a, 1) }
            r := g(x)
        }
    }
    function f(uint256 x, uint256 y) internal pure returns (uint256 r) {
        assembly {
            function g(a) -> b { b := add(a, 2) }
            r := g(add(x, y))
        }
    }
}
contract C {
    function t(uint256 v) external pure returns (uint256) {
        return L.f(v) + L.f(v, v);
    }
}
""",
    # OZ AccessControlDefaultAdminRules: the phi of a parameter read the caller's local of
    # the same name, printed as the parameter
    "caller-local-named-as-parameter": """
contract C {
    uint48 s;
    function g(uint48 v) external {
        uint48 x = v + 1;
        set(x);
    }
    function set(uint48 x) private {
        s = x;
    }
}
""",
    # solady LibBit and OZ Base64: Yul variables of two blocks of one assembly block share a
    # name, and were rebuilt as one
    "yul-locals-sharing-a-name": """
contract C {
    function f(uint256 n) external pure returns (uint256 r) {
        assembly {
            for { let i := 0 } lt(i, n) { i := add(i, 1) } { r := add(r, i) }
            for { let i := 0 } lt(i, n) { i := add(i, 2) } { r := add(r, i) }
        }
    }
}
""",
    # Aave (OZ Initializable): the slot of a storage pointer set in assembly from a constant
    # was unknown once rebuilt, as the text did not keep the constant's value
    "constant-slot": """
contract C {
    struct S { uint64 v; bool b; }
    bytes32 private constant SLOT = 0xf0c57e16840df040f15088dc2f81fe391c3923bec73e23a9662efc9c229c6a00;
    function get() private pure returns (S storage $) {
        assembly { $.slot := SLOT }
    }
    function f() external {
        get().b = true;
    }
}
""",
    # solc semanticTests constants/assign_type_info.sol and userDefinedValueType/constant.sol:
    # folding a constant of type(A) data or of T.unwrap raised a KeyError while printing
    "unwrapped-constant": """
type T is int224;
contract C {
    T constant public s = T.wrap(int224(1655213567109174565172617424555));
    T constant public t = s;
    int224 constant public u = T.unwrap(t);
}
""",
    "type-info-constant": """
contract A {}
contract B {
    bytes constant creationCode = type(A).creationCode;
    function f() public pure returns (bool) {
        return creationCode.length > 0;
    }
}
""",
}


@pytest.mark.parametrize("name", ROUND_TRIPS)
def test_round_trips(name: str, slither_from_solidity_source) -> None:
    with slither_from_solidity_source(ROUND_TRIPS[name], "0.8.28") as slither:
        assert check_slither(slither, ("round-trip",)).problems == {}


@pytest.mark.skipif(not TARGETS, reason="set SLITHER_STRUCTURE_TARGETS to built projects")
@pytest.mark.parametrize("target", TARGETS)
def test_projects_are_well_formed(target: str) -> None:
    report = check_slither(Slither(target, ignore_compile=True))
    assert report.functions > 0
    assert report.problems == {}


SHARED_NAMES = {
    "a.sol": """
struct S { uint256 a; }
enum E { A, B }
uint256 constant K = 1;
function fa(S memory s) pure returns (uint256) { return s.a + K + uint256(E.B); }
""",
    "b.sol": """
import {fa} from "./a.sol";
struct S { uint256 b; uint256 c; }
enum E { X }
uint256 constant K = 2;
contract C {
    function f() external pure returns (uint256) {
        S memory s = S(1, 2);
        return s.b + K + uint256(E.X);
    }
}
""",
}


def test_shared_top_level_names_round_trip(tmp_path: Path, solc_binary_path) -> None:
    """Top level declarations of different files with one name (Aave's TestVars structs)"""
    for name, source in SHARED_NAMES.items():
        (tmp_path / name).write_text(source)
    slither = Slither(str(tmp_path / "b.sol"), solc=solc_binary_path("0.8.28"))
    assert check_slither(slither, ("round-trip",)).problems == {}


def test_yul_function_nodes_are_reachable(slither_from_solidity_source) -> None:
    """The nodes of a Yul function were all marked unreachable (dead in the IR text)"""
    with slither_from_solidity_source(ROUND_TRIPS["yul-function"], "0.8.28") as slither:
        (yul,) = [f for f in slither.compilation_units[0].functions if f.name == "chr"]
        assert all(node.is_reachable for node in yul.nodes)


def test_assembly_slot_is_not_a_pointer_target(slither_from_solidity_source) -> None:
    """`$.slot := SLOT` is lowered to `$ = SLOT`, a slot number: the pointer referred to the
    constant SLOT, which has no storage"""
    with slither_from_solidity_source(ROUND_TRIPS["constant-slot"], "0.8.28") as slither:
        (get,) = [f for f in slither.compilation_units[0].functions if f.name == "get"]
        pointers = [
            ir.lvalue for node in get.nodes for ir in node.irs_ssa if getattr(ir, "lvalue", None)
        ]
        targets = {str(t) for p in pointers for t in getattr(p, "refers_to", [])}
        assert not any("SLOT" in t for t in targets), targets
