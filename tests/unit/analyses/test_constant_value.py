"""Constant values of state-variable initializers (slither.analyses.constant_value)"""

from pathlib import Path

from crytic_compile import CryticCompile

from slither import Slither
from slither.analyses.constant_value import (
    converted_literal_initializer,
    fold_initializer,
    folded_constant,
    literal_initializer,
)
from slither.core.variables.state_variable import StateVariable

SOURCE = """
interface I { function f() external; }
contract C {
    bytes32 constant SLOT = bytes32(uint256(keccak256("eip1967.proxy.implementation")) - 1);
    uint constant ONE = 1 ether;
    uint constant TWO = ONE + ONE;
    I constant TARGET = I(0x4200000000000000000000000000000000000007);
    bool constant FLAG = true;
    uint notConstant = 3;
}
"""


def _variables(tmp_path: Path, solc_path: str) -> dict[str, StateVariable]:
    path = tmp_path / "c.sol"
    path.write_text(SOURCE)
    compilation = CryticCompile(path.as_posix(), solc=solc_path, compile_force_framework="solc")
    (contract,) = Slither(compilation).get_contract_from_name("C")
    return {v.name: v for v in contract.state_variables if v.name is not None}


def test_constant_values(tmp_path: Path, solc_binary_path) -> None:
    variables = _variables(tmp_path, solc_binary_path("0.8.28"))
    eip1967 = 0x360894A13BA1A3210667C828492DB98DCA3E2076CC3735A920A3CA505D382BBC

    slot = fold_initializer(variables["SLOT"], "bytes32")
    assert slot is not None
    assert folded_constant(variables["SLOT"]) == eip1967
    assert folded_constant(variables["TWO"]) == 2 * 10**18
    # Only constants fold
    assert folded_constant(variables["notConstant"]) is None

    one = literal_initializer(variables["ONE"])
    assert one is not None
    assert (one.value, one.converted_value) == ("1", 10**18)
    assert literal_initializer(variables["TWO"]) is None
    flag = literal_initializer(variables["FLAG"])
    assert flag is not None and flag.value == "true"

    target = converted_literal_initializer(variables["TARGET"])
    assert target is not None
    assert target.value == "0x4200000000000000000000000000000000000007"
    assert converted_literal_initializer(variables["SLOT"]) is None


def test_initializer_views(tmp_path: Path, solc_binary_path) -> None:
    variables = _variables(tmp_path, solc_binary_path("0.8.28"))
    assert variables["notConstant"].initializer_is_literal
    assert not variables["TWO"].initializer_is_literal
    source = variables["notConstant"].initializer_source
    assert source is not None and source.content == "3"
    assert variables["notConstant"].initializer_irs
