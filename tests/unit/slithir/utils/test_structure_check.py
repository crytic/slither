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

YUL_FUNCTION = """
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
"""


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="slither/slithir/convert.py: a conditional of two calls returning nothing reads "
    "temporaries no operation defines (v4-core CurrencySettler.take)",
)
def test_void_ternary_is_well_formed(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(VOID_TERNARY, "0.8.28") as slither:
        assert check_slither(slither, ("ssa",)).problems == {}


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="slither/slithir/text: a Yul function is rebuilt without its parameters "
    "(solady JSONParserLib.decodeString)",
)
def test_yul_function_round_trips(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(YUL_FUNCTION, "0.8.28") as slither:
        assert check_slither(slither, ("round-trip",)).problems == {}


@pytest.mark.skipif(not TARGETS, reason="set SLITHER_STRUCTURE_TARGETS to built projects")
@pytest.mark.parametrize("target", TARGETS)
def test_projects_are_well_formed(target: str) -> None:
    report = check_slither(Slither(target, ignore_compile=True))
    assert report.functions > 0
    assert report.problems == {}
