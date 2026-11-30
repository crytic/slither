"""parse(print(ir)) rebuilds the same IR for the Vyper parsing test files (needs vyper)."""

import shutil
from pathlib import Path

import pytest

from slither import Slither
from slither.slithir.text import (
    build_compilation_unit,
    compare_compilation_units,
    print_compilation_unit,
)


VYPER_DATA = Path(__file__).parents[3] / "e2e" / "vyper_parsing" / "test_data"
VYPER_FILES = sorted(VYPER_DATA.glob("*.vy")) + [VYPER_DATA / "modules" / "main.vy"]

# Vyper constructs the text format does not represent yet
UNSUPPORTED = {
    "nonreentrant.vy": "the lock modifier of @nonreentrant is not declared by its contract",
    "main.vy": "modules: events and state variables shared with included modules",
}


def _params() -> list[object]:
    return [
        pytest.param(p, marks=pytest.mark.xfail(strict=True, reason=UNSUPPORTED[p.name]))
        if p.name in UNSUPPORTED
        else p
        for p in VYPER_FILES
    ]


def _assert_round_trip(slither: Slither, name: str, ssa: bool) -> None:
    for compilation_unit in slither.compilation_units:
        text = print_compilation_unit(compilation_unit, ssa=ssa)
        rebuilt = build_compilation_unit(text, name)
        assert compare_compilation_units(compilation_unit, rebuilt, ssa=True) == []
        assert print_compilation_unit(rebuilt, ssa=ssa) == text


@pytest.mark.skipif(shutil.which("vyper") is None, reason="vyper is not installed")
@pytest.mark.parametrize("ssa", [False, True], ids=["irs", "ssa"])
@pytest.mark.parametrize("path", _params(), ids=lambda p: p.name)
def test_vyper_round_trip(path: Path, ssa: bool) -> None:
    _assert_round_trip(Slither(path.as_posix()), path.name, ssa)


TUPLES = """
# pragma version ^0.4.0
interface Pair:
    def get() -> (uint256, bool): view
    def other() -> (address, uint8): view

@external
def f(p: Pair) -> (bool, uint8):
    a: (uint256, bool) = staticcall p.get()
    b: (address, uint8) = staticcall p.other()
    c: (uint256, bool) = (a[0] + 1, not a[1])
    return c[1], b[1]
"""


@pytest.mark.skipif(shutil.which("vyper") is None, reason="vyper is not installed")
@pytest.mark.parametrize("ssa", [False, True], ids=["irs", "ssa"])
def test_tuple_values_round_trip(ssa: bool, slither_from_vyper_source) -> None:
    """Tuple-typed values are structures the module declares, one per list of element types"""
    with slither_from_vyper_source(TUPLES) as slither:
        (contract,) = [c for c in slither.contracts if c.name != "Pair"]
        tuples = {s.name: [str(e.type) for e in s.elems_ordered] for s in contract.structures}
        assert tuples == {
            "FAKE_TUPLE_0_1": ["uint256", "bool"],
            "FAKE_TUPLE_0_1$1": ["address", "uint8"],
        }
        _assert_round_trip(slither, "tuples.vy", ssa)
