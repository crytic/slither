"""The error operand of `require(bool,error)` is an error value, not a revert"""

from slither.core.declarations.solidity_variables import (
    SolidityCustomError,
    SolidityCustomRevert,
    SolidityFunction,
)
from slither.slithir.operations import SolidityCall
from slither.slithir.text import (
    build_compilation_unit,
    compare_compilation_units,
    print_compilation_unit,
)


SOURCE = """
contract C {
    error TooSmall(uint256 value);
    uint256 total;
    function add(uint256 value) external {
        require(value > 3, TooSmall(value));
        total += value;
    }
    function fail(uint256 value) external pure {
        revert TooSmall(value);
    }
}
"""


def _builtins(unit, signature: str) -> list[SolidityFunction]:
    contract = next(c for c in unit.contracts if c.name == "C")
    function = contract.get_function_from_signature(signature)
    return [ir.function for ir in function.slithir_operations if isinstance(ir, SolidityCall)]


def test_require_error_operand_does_not_revert(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE, "0.8.28") as slither:
        unit = slither.compilation_units[0]
        add = _builtins(unit, "add(uint256)")
        assert [type(f) for f in add] == [SolidityCustomError, type(add[1])]
        assert add[1].name == "require(bool,error)"
        assert [type(f) for f in _builtins(unit, "fail(uint256)")] == [SolidityCustomRevert]

        text = print_compilation_unit(unit)
        assert "slithir.error_value @C.TooSmall(uint256)(%value)" in text
        rebuilt = build_compilation_unit(text)
        assert compare_compilation_units(unit, rebuilt, ssa=True) == []
        assert [type(f) for f in _builtins(rebuilt, "add(uint256)")][0] is SolidityCustomError
