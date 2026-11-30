from pathlib import Path

import pytest
from Crypto.Hash import keccak

from slither import Slither
from slither.visitors.expression.constants_folding import ConstantFolding, NotConstant

TEST_DATA_DIR = Path(__file__).resolve().parent / "test_data"
CONSTANT_FOLDING_TEST_ROOT = Path(TEST_DATA_DIR, "constant_folding")


def test_constant_folding_unary(solc_binary_path):
    solc_path = solc_binary_path("0.8.0")
    file = Path(CONSTANT_FOLDING_TEST_ROOT, "constant_folding_unary.sol").as_posix()
    Slither(file, solc=solc_path)


def test_constant_folding_rational(solc_binary_path):
    solc_path = solc_binary_path("0.8.0")
    s = Slither(
        Path(CONSTANT_FOLDING_TEST_ROOT, "constant_folding_rational.sol").as_posix(), solc=solc_path
    )
    contract = s.get_contract_from_name("C")[0]

    variable_a = contract.get_state_variable_from_name("a")
    assert str(variable_a.type) == "uint256"
    assert variable_a.expression is not None
    assert ConstantFolding(variable_a.expression, "uint256").result().value == 10

    variable_b = contract.get_state_variable_from_name("b")
    assert str(variable_b.type) == "int128"
    assert variable_b.expression is not None
    assert ConstantFolding(variable_b.expression, "int128").result().value == 2

    variable_c = contract.get_state_variable_from_name("c")
    assert str(variable_c.type) == "int64"
    assert variable_c.expression is not None
    assert ConstantFolding(variable_c.expression, "int64").result().value == 3

    variable_d = contract.get_state_variable_from_name("d")
    assert str(variable_d.type) == "int256"
    assert variable_d.expression is not None
    assert ConstantFolding(variable_d.expression, "int256").result().value == 1500

    variable_e = contract.get_state_variable_from_name("e")
    assert str(variable_e.type) == "uint256"
    assert variable_e.expression is not None
    assert (
        ConstantFolding(variable_e.expression, "uint256").result().value
        == 57896044618658097711785492504343953926634992332820282019728792003956564819968
    )

    variable_f = contract.get_state_variable_from_name("f")
    assert str(variable_f.type) == "uint256"
    assert variable_f.expression is not None
    assert (
        ConstantFolding(variable_f.expression, "uint256").result().value
        == 115792089237316195423570985008687907853269984665640564039457584007913129639935
    )

    variable_g = contract.get_state_variable_from_name("g")
    assert str(variable_g.type) == "int64"
    assert variable_g.expression is not None
    assert ConstantFolding(variable_g.expression, "int64").result().value == -7


def test_constant_folding_binary_expressions(solc_binary_path):
    sl = Slither(
        Path(CONSTANT_FOLDING_TEST_ROOT, "constant_folding_binop.sol").as_posix(),
        solc=solc_binary_path("0.8.0"),
    )
    contract = sl.get_contract_from_name("BinOp")[0]

    variable_a = contract.get_state_variable_from_name("a")
    assert str(variable_a.type) == "uint256"
    assert variable_a.expression is not None
    assert ConstantFolding(variable_a.expression, "uint256").result().value == 0

    variable_b = contract.get_state_variable_from_name("b")
    assert str(variable_b.type) == "uint256"
    assert variable_b.expression is not None
    assert ConstantFolding(variable_b.expression, "uint256").result().value == 3

    variable_c = contract.get_state_variable_from_name("c")
    assert str(variable_c.type) == "uint256"
    assert variable_c.expression is not None
    assert ConstantFolding(variable_c.expression, "uint256").result().value == 3

    variable_d = contract.get_state_variable_from_name("d")
    assert str(variable_d.type) == "bool"
    assert variable_d.expression is not None
    assert ConstantFolding(variable_d.expression, "bool").result().value is False

    variable_e = contract.get_state_variable_from_name("e")
    assert str(variable_e.type) == "bool"
    assert variable_e.expression is not None
    assert ConstantFolding(variable_e.expression, "bool").result().value is False

    variable_f = contract.get_state_variable_from_name("f")
    assert str(variable_f.type) == "bool"
    assert variable_f.expression is not None
    assert ConstantFolding(variable_f.expression, "bool").result().value is True

    variable_g = contract.get_state_variable_from_name("g")
    assert str(variable_g.type) == "bool"
    assert variable_g.expression is not None
    assert ConstantFolding(variable_g.expression, "bool").result().value is False

    variable_h = contract.get_state_variable_from_name("h")
    assert str(variable_h.type) == "bool"
    assert variable_h.expression is not None
    assert ConstantFolding(variable_h.expression, "bool").result().value is False

    variable_i = contract.get_state_variable_from_name("i")
    assert str(variable_i.type) == "bool"
    assert variable_i.expression is not None
    assert ConstantFolding(variable_i.expression, "bool").result().value is True

    variable_j = contract.get_state_variable_from_name("j")
    assert str(variable_j.type) == "bool"
    assert variable_j.expression is not None
    assert ConstantFolding(variable_j.expression, "bool").result().value is False

    variable_k = contract.get_state_variable_from_name("k")
    assert str(variable_k.type) == "bool"
    assert variable_k.expression is not None
    assert ConstantFolding(variable_k.expression, "bool").result().value is True

    variable_l = contract.get_state_variable_from_name("l")
    assert str(variable_l.type) == "uint256"
    assert variable_l.expression is not None
    assert (
        ConstantFolding(variable_l.expression, "uint256").result().value
        == 115792089237316195423570985008687907853269984665640564039457584007913129639935
    )

    IMPLEMENTATION_SLOT = contract.get_state_variable_from_name("IMPLEMENTATION_SLOT")
    assert str(IMPLEMENTATION_SLOT.type) == "bytes32"
    assert IMPLEMENTATION_SLOT.expression is not None
    implementation_slot_value = (
        ConstantFolding(IMPLEMENTATION_SLOT.expression, "bytes32").result().value
    )
    assert isinstance(implementation_slot_value, bytes)
    assert (
        int.from_bytes(implementation_slot_value, byteorder="big")
        == 24440054405305269366569402256811496959409073762505157381672968839269610695612
    )

    variable_m = contract.get_state_variable_from_name("m")
    assert str(variable_m.type) == "bytes2"
    assert variable_m.expression is not None
    assert ConstantFolding(variable_m.expression, "bytes2").result().value == "ab"


NON_NUMERIC_COMPARISONS = """
contract C {
    bytes32 constant A = keccak256("a");
    bool constant T = true;
    bool constant SAME_HASH = A == A;
    bool constant SAME_BOOL = T == T;
}
"""


def test_constant_folding_non_numeric_constants(slither_from_solidity_source) -> None:
    """A constant holding a hash is folded; comparing bool constants is not (NotConstant)"""
    with slither_from_solidity_source(NON_NUMERIC_COMPARISONS, "0.8.28") as slither:
        contract = slither.get_contract_from_name("C")[0]
        same_hash = contract.get_state_variable_from_name("SAME_HASH")
        assert same_hash is not None and same_hash.expression is not None
        assert ConstantFolding(same_hash.expression, "bool").result().value is True
        same_bool = contract.get_state_variable_from_name("SAME_BOOL")
        assert same_bool is not None and same_bool.expression is not None
        with pytest.raises(NotConstant):
            ConstantFolding(same_bool.expression, "bool").result()


def test_constant_folding_conversions(solc_binary_path) -> None:
    """An explicit conversion keeps the first bytes of a bytesN and the low bits of an int"""
    solc_path = solc_binary_path("0.8.0")
    path = Path(CONSTANT_FOLDING_TEST_ROOT, "constant_folding_conversions.sol").as_posix()
    contract = Slither(path, solc=solc_path).get_contract_from_name("C")[0]

    def folded(name: str) -> object:
        variable = contract.get_state_variable_from_name(name)
        assert variable is not None and variable.expression is not None
        return ConstantFolding(variable.expression, str(variable.type)).result().value

    digest = keccak.new(digest_bits=256, data=b"eip1967.proxy.implementation").digest()
    slot = int.from_bytes(digest, "big") - 1
    assert folded("SELECTOR") == bytes.fromhex("a9059cbb")
    assert folded("SLOT") == slot.to_bytes(32, "big")
    assert folded("PADDED") == bytes.fromhex("ab00")
    assert folded("TRUNCATED") == 0x34
    assert folded("NEGATIVE") == -1
