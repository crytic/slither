"""Slither's handling of the compilation units crytic-compile gives it."""

import logging
from pathlib import Path

import pytest
from crytic_compile import CryticCompile
from crytic_compile.compilation_unit import CompilationUnit
from crytic_compile.compiler.compiler import CompilerVersion
from crytic_compile.platform.abstract_platform import AbstractPlatform
from crytic_compile.platform.etherscan import _handle_bytecode
from crytic_compile.platform.types import Type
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


class _EtherscanBytecodePage(AbstractPlatform):
    """crytic-compile's --etherscan-only-bytecode handling of a fixed etherscan page"""

    NAME = "etherscan-bytecode-page"
    PROJECT_URL = "https://etherscan.io"
    TYPE = Type.ETHERSCAN
    PAGE = (
        b'Search Algorithm">\nSimilar Contracts</button>\n<div id="dividcode">\n'
        b"<pre class='wordwrap' style='height: 15pc;'>0x6080604052</pre>"
    )

    def compile(self, crytic_compile: CryticCompile, **_kwargs: str) -> None:
        _handle_bytecode(crytic_compile, self._target, self.PAGE)

    def clean(self, **_kwargs: str) -> None:
        pass

    @staticmethod
    def is_supported(target: str, **kwargs: str) -> bool:
        return False

    def is_dependency(self, path: str) -> bool:
        return False

    def _guessed_tests(self) -> list[str]:
        return []


def test_etherscan_bytecode_only_is_skipped(caplog: pytest.LogCaptureFixture) -> None:
    """crytic/slither#1801: --etherscan-only-bytecode gives a unit without AST, which raised a
    KeyError"""
    address = "0x7F37f78cBD74481E593F9C737776F7113d76B315"
    with caplog.at_level(logging.WARNING, logger="Slither"):
        slither = Slither(CryticCompile(_EtherscanBytecodePage(address)))

    assert slither.compilation_units == []
    assert f"Skipping compilation unit {address}" in caplog.text
