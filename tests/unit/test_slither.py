"""Slither's handling of the compilation units crytic-compile gives it."""

import logging
from pathlib import Path

import pytest
from crytic_compile.compilation_unit import CompilationUnit
from crytic_compile.compiler.compiler import CompilerVersion
from crytic_compile.utils.naming import Filename
from crytic_compile.utils.zip import load_from_zip

from slither import Slither

ZIP = (
    Path(__file__).parent.parent
    / "e2e/solc_parsing/test_data/compile/assembly-all.sol-0.8.15-compact.zip"
)


@pytest.mark.parametrize("compiler", ["yul", "vyper"])
def test_unit_without_ast_is_skipped(compiler: str, caplog: pytest.LogCaptureFixture) -> None:
    """A Yul unit, or one labeled vyper by an older crytic-compile, is skipped, not parsed."""
    crytic_compile = load_from_zip(ZIP.as_posix())[0]
    yul_unit = CompilationUnit(crytic_compile, "yul-unit")
    yul_unit.compiler_version = CompilerVersion(
        compiler=compiler, version="0.8.15", optimized=False
    )
    source_unit = yul_unit.create_source_unit(
        Filename(absolute="/p/src/Y.yul", relative="src/Y.yul", short="src/Y.yul", used="src/Y.yul")
    )
    source_unit.add_contract_name("Y")

    with caplog.at_level(logging.WARNING, logger="Slither"):
        slither = Slither(crytic_compile)

    assert len(slither.compilation_units) == 1
    assert slither.compilation_units[0].is_solidity
    assert "Skipping compilation unit yul-unit" in caplog.text
    assert "src/Y.yul" in caplog.text
