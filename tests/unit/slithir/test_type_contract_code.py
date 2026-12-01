"""type(C).creationCode and runtimeCode: the compiler's bytecode, or unknown without it."""

from pathlib import Path

import pytest
from crytic_compile import CryticCompile

from slither import Slither
from slither.core.solidity_types import ElementaryType
from slither.slithir.operations import Assignment, Member
from slither.slithir.variables import Constant

SOURCE = """
contract D {}
contract C {
    function init() external pure returns (bytes memory) { return type(D).creationCode; }
    function runtime() external pure returns (bytes memory) { return type(D).runtimeCode; }
}
"""


def _irs(tmp_path: Path, solc_path: str, keep_bytecode: bool) -> dict[str, list]:
    path = tmp_path / "c.sol"
    path.write_text(SOURCE)
    compilation = CryticCompile(path.as_posix(), solc=solc_path, compile_force_framework="solc")
    if not keep_bytecode:
        for unit in compilation.compilation_units.values():
            for source_unit in unit.source_units.values():
                source_unit.bytecodes_init.clear()
                source_unit.bytecodes_runtime.clear()
    (contract,) = Slither(compilation).get_contract_from_name("C")
    return {f.name: [ir for node in f.nodes for ir in node.irs] for f in contract.functions}


@pytest.mark.parametrize("function", ["init", "runtime"])
def test_code_is_the_compiler_bytecode(function: str, tmp_path: Path, solc_binary_path) -> None:
    irs = _irs(tmp_path, solc_binary_path("0.8.28"), keep_bytecode=True)[function]
    (assignment,) = [ir for ir in irs if isinstance(ir, Assignment)]
    assert isinstance(assignment.rvalue, Constant)
    assert str(assignment.rvalue.value).startswith("0x60")


@pytest.mark.parametrize("function", ["init", "runtime"])
def test_code_without_bytecode_is_unknown(function: str, tmp_path: Path, solc_binary_path) -> None:
    irs = _irs(tmp_path, solc_binary_path("0.8.28"), keep_bytecode=False)[function]
    assert not any(isinstance(ir, Assignment) and isinstance(ir.rvalue, Constant) for ir in irs)
    (member,) = [ir for ir in irs if isinstance(ir, Member)]
    assert member.lvalue.type == ElementaryType("bytes")
