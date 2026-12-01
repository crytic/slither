"""The source facts IR operations carry: span, text, lowering origin, Binary's common type and
compound assignment operator."""

from pathlib import Path

from crytic_compile import CryticCompile

from slither import Slither
from slither.core.declarations import Function
from slither.slithir.operations import Assignment, Binary, BinaryType, Operation, Origin

SOURCE = """
contract D {}
contract C {
    uint[] arr;
    function pushes(uint v) external { arr.push(v + 1); }
    function pops() external { arr.pop(); }
    function steps(uint x) external pure returns (uint, uint) { uint a = x++; ++x; return (a, x); }
    function negates(int y) external pure returns (int) { return -y; }
    function compounds(uint x) external pure returns (uint) { x += 2; return x; }
    function mixes(uint8 a, uint b) external pure returns (uint) { return a + b; }
    function code() external pure returns (bytes memory) { return type(D).creationCode; }
}
"""


def _functions(tmp_path: Path, solc_path: str) -> dict[str, Function]:
    path = tmp_path / "c.sol"
    path.write_text(SOURCE)
    compilation = CryticCompile(path.as_posix(), solc=solc_path, compile_force_framework="solc")
    (contract,) = Slither(compilation).get_contract_from_name("C")
    return {f.name: f for f in contract.functions}


def _irs(function: Function) -> list[Operation]:
    return [ir for node in function.nodes for ir in node.irs]


def test_operation_source(tmp_path: Path, solc_binary_path) -> None:
    functions = _functions(tmp_path, solc_binary_path("0.8.28"))

    pushed = _irs(functions["pushes"])
    addition = next(ir for ir in pushed if isinstance(ir, Binary) and ir.origin is None)
    assert addition.source is not None
    assert addition.source.content == "v + 1"
    assert addition.source_text == "v + 1"
    assert [ir.origin for ir in pushed if ir.origin is not None] == [Origin.PUSH] * 6

    popped = [ir for ir in _irs(functions["pops"]) if ir.origin is Origin.POP]
    assert any(isinstance(ir, Binary) and ir.type is BinaryType.SUBTRACTION for ir in popped)

    steps = [ir.origin for ir in _irs(functions["steps"]) if ir.origin is not None]
    assert steps == [Origin.INCDEC_POST, Origin.INCDEC_POST, Origin.INCDEC_PRE]

    negated = [ir for ir in _irs(functions["negates"]) if isinstance(ir, Binary)]
    assert [ir.origin for ir in negated] == [Origin.UNARY_MINUS]

    (compound,) = [ir for ir in _irs(functions["compounds"]) if isinstance(ir, Binary)]
    assert compound.assignment_operator == "+="

    (mixed,) = [ir for ir in _irs(functions["mixes"]) if isinstance(ir, Binary)]
    assert str(mixed.common_type) == "uint256"
    assert mixed.assignment_operator is None

    (code,) = [ir for ir in _irs(functions["code"]) if isinstance(ir, Assignment)]
    assert code.origin is Origin.CONTRACT_CODE
