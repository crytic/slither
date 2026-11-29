"""SlithIR and SSA of the programs of test_data/ir, as snapshots of the SlithIR text format.

A Solidity program's first line can choose the compiler: "// solc 0.7.6" (0.8.19 by default),
"// solc 0.7.6 legacy" for the legacy AST. Every function must have well-formed SSA, and the
text must load back to the same IR.
"""

from pathlib import Path

import pytest

from slither import Slither
from slither.slithir.text import (
    build_compilation_unit,
    compare_compilation_units,
    print_compilation_unit,
)
from slither.slithir.utils.ssa_verifier import verify_function_ssa


CASES = Path(__file__).parent / "test_data" / "ir"
DEFAULT_SOLC = "0.8.19"
PROGRAMS = sorted(p for p in CASES.iterdir() if p.suffix in (".sol", ".vy"))


def compile_program(path: Path, solc_binary_path) -> Slither:
    if path.suffix == ".vy":
        return Slither(str(path))
    header = path.read_text().splitlines()[0].split()
    version, legacy = DEFAULT_SOLC, False
    if header[:2] == ["//", "solc"]:
        version, legacy = header[2], header[3:] == ["legacy"]
    return Slither(str(path), solc=solc_binary_path(version), solc_force_legacy_json=legacy)


@pytest.mark.parametrize("path", PROGRAMS, ids=lambda path: path.name)
def test_ir_snapshot(path: Path, solc_binary_path, snapshot) -> None:
    texts = []
    for unit in compile_program(path, solc_binary_path).compilation_units:
        for function in unit.functions_and_modifiers:
            assert verify_function_ssa(function) == [], function.canonical_name
        text = print_compilation_unit(unit, ssa=True)
        assert compare_compilation_units(unit, build_compilation_unit(text), ssa=True) == []
        texts.append(text)
    assert snapshot() == "\n".join(texts)
