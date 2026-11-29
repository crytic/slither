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
    "calls.vy": "tuple-typed values use structures no contract declares (FAKE_TUPLE)",
    "tuple_struct.vy": "tuple-typed values use structures no contract declares (FAKE_TUPLE)",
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


@pytest.mark.skipif(shutil.which("vyper") is None, reason="vyper is not installed")
@pytest.mark.parametrize("ssa", [False, True], ids=["irs", "ssa"])
@pytest.mark.parametrize("path", _params(), ids=lambda p: p.name)
def test_vyper_round_trip(path: Path, ssa: bool) -> None:
    slither = Slither(path.as_posix())
    for compilation_unit in slither.compilation_units:
        text = print_compilation_unit(compilation_unit, ssa=ssa)
        rebuilt = build_compilation_unit(text, path.name)
        assert compare_compilation_units(compilation_unit, rebuilt, ssa=True) == []
        assert print_compilation_unit(rebuilt, ssa=ssa) == text
