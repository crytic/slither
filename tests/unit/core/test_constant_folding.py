from pathlib import Path

import pytest
from Crypto.Hash import keccak

from slither import Slither
from slither.visitors.expression.constant_evaluation import Integer, NotConstant, convert, evaluate
from slither.core.expressions.expression import Expression
from slither.core.solidity_types.elementary_type import ElementaryType

TEST_DATA_DIR = Path(__file__).resolve().parent / "test_data"
CONSTANT_FOLDING_TEST_ROOT = Path(TEST_DATA_DIR, "constant_folding")


def fold(expression: Expression, to_type: str) -> object:
    """The value of expression explicitly converted to to_type"""
    value = convert(evaluate(expression), ElementaryType(to_type), explicit=True)
    return value if isinstance(value, bool) else value.value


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
    assert fold(variable_a.expression, "uint256") == 10

    variable_b = contract.get_state_variable_from_name("b")
    assert str(variable_b.type) == "int128"
    assert variable_b.expression is not None
    assert fold(variable_b.expression, "int128") == 2

    variable_c = contract.get_state_variable_from_name("c")
    assert str(variable_c.type) == "int64"
    assert variable_c.expression is not None
    assert fold(variable_c.expression, "int64") == 3

    variable_d = contract.get_state_variable_from_name("d")
    assert str(variable_d.type) == "int256"
    assert variable_d.expression is not None
    assert fold(variable_d.expression, "int256") == 1500

    variable_e = contract.get_state_variable_from_name("e")
    assert str(variable_e.type) == "uint256"
    assert variable_e.expression is not None
    assert (
        fold(variable_e.expression, "uint256")
        == 57896044618658097711785492504343953926634992332820282019728792003956564819968
    )

    variable_f = contract.get_state_variable_from_name("f")
    assert str(variable_f.type) == "uint256"
    assert variable_f.expression is not None
    assert (
        fold(variable_f.expression, "uint256")
        == 115792089237316195423570985008687907853269984665640564039457584007913129639935
    )

    variable_g = contract.get_state_variable_from_name("g")
    assert str(variable_g.type) == "int64"
    assert variable_g.expression is not None
    assert fold(variable_g.expression, "int64") == -7


def test_constant_folding_binary_expressions(solc_binary_path):
    sl = Slither(
        Path(CONSTANT_FOLDING_TEST_ROOT, "constant_folding_binop.sol").as_posix(),
        solc=solc_binary_path("0.8.0"),
    )
    contract = sl.get_contract_from_name("BinOp")[0]

    variable_a = contract.get_state_variable_from_name("a")
    assert str(variable_a.type) == "uint256"
    assert variable_a.expression is not None
    assert fold(variable_a.expression, "uint256") == 0

    variable_b = contract.get_state_variable_from_name("b")
    assert str(variable_b.type) == "uint256"
    assert variable_b.expression is not None
    assert fold(variable_b.expression, "uint256") == 3

    variable_c = contract.get_state_variable_from_name("c")
    assert str(variable_c.type) == "uint256"
    assert variable_c.expression is not None
    assert fold(variable_c.expression, "uint256") == 3

    variable_d = contract.get_state_variable_from_name("d")
    assert str(variable_d.type) == "bool"
    assert variable_d.expression is not None
    assert fold(variable_d.expression, "bool") is False

    variable_e = contract.get_state_variable_from_name("e")
    assert str(variable_e.type) == "bool"
    assert variable_e.expression is not None
    assert fold(variable_e.expression, "bool") is False

    variable_f = contract.get_state_variable_from_name("f")
    assert str(variable_f.type) == "bool"
    assert variable_f.expression is not None
    assert fold(variable_f.expression, "bool") is True

    variable_g = contract.get_state_variable_from_name("g")
    assert str(variable_g.type) == "bool"
    assert variable_g.expression is not None
    assert fold(variable_g.expression, "bool") is False

    variable_h = contract.get_state_variable_from_name("h")
    assert str(variable_h.type) == "bool"
    assert variable_h.expression is not None
    assert fold(variable_h.expression, "bool") is False

    variable_i = contract.get_state_variable_from_name("i")
    assert str(variable_i.type) == "bool"
    assert variable_i.expression is not None
    assert fold(variable_i.expression, "bool") is True

    variable_j = contract.get_state_variable_from_name("j")
    assert str(variable_j.type) == "bool"
    assert variable_j.expression is not None
    assert fold(variable_j.expression, "bool") is False

    variable_k = contract.get_state_variable_from_name("k")
    assert str(variable_k.type) == "bool"
    assert variable_k.expression is not None
    assert fold(variable_k.expression, "bool") is True

    variable_l = contract.get_state_variable_from_name("l")
    assert str(variable_l.type) == "uint256"
    assert variable_l.expression is not None
    # uint(1) - uint(2) reverts in checked arithmetic, and wraps in unchecked arithmetic
    with pytest.raises(NotConstant):
        evaluate(variable_l.expression)
    assert evaluate(variable_l.expression, checked=False) == Integer(
        2**256 - 1, ElementaryType("uint256")
    )

    IMPLEMENTATION_SLOT = contract.get_state_variable_from_name("IMPLEMENTATION_SLOT")
    assert str(IMPLEMENTATION_SLOT.type) == "bytes32"
    assert IMPLEMENTATION_SLOT.expression is not None
    implementation_slot_value = fold(IMPLEMENTATION_SLOT.expression, "bytes32")
    assert isinstance(implementation_slot_value, bytes)
    assert (
        int.from_bytes(implementation_slot_value, byteorder="big")
        == 24440054405305269366569402256811496959409073762505157381672968839269610695612
    )

    variable_m = contract.get_state_variable_from_name("m")
    assert str(variable_m.type) == "bytes2"
    assert variable_m.expression is not None
    assert fold(variable_m.expression, "bytes2") == b"ab"


NON_NUMERIC_COMPARISONS = """
contract C {
    bytes32 constant A = keccak256("a");
    bool constant T = true;
    bool constant SAME_HASH = A == A;
    bool constant SAME_BOOL = T == T;
}
"""


def test_constant_folding_non_numeric_constants(slither_from_solidity_source) -> None:
    """Constants holding a hash, and bool constants, are compared"""
    with slither_from_solidity_source(NON_NUMERIC_COMPARISONS, "0.8.28") as slither:
        contract = slither.get_contract_from_name("C")[0]
        same_hash = contract.get_state_variable_from_name("SAME_HASH")
        assert same_hash is not None and same_hash.expression is not None
        assert fold(same_hash.expression, "bool") is True
        same_bool = contract.get_state_variable_from_name("SAME_BOOL")
        assert same_bool is not None and same_bool.expression is not None
        assert fold(same_bool.expression, "bool") is True


def test_constant_folding_conversions(solc_binary_path) -> None:
    """An explicit conversion keeps the first bytes of a bytesN and the low bits of an int"""
    solc_path = solc_binary_path("0.8.0")
    path = Path(CONSTANT_FOLDING_TEST_ROOT, "constant_folding_conversions.sol").as_posix()
    contract = Slither(path, solc=solc_path).get_contract_from_name("C")[0]

    def folded(name: str) -> object:
        variable = contract.get_state_variable_from_name(name)
        assert variable is not None and variable.expression is not None
        return fold(variable.expression, str(variable.type))

    digest = keccak.new(digest_bits=256, data=b"eip1967.proxy.implementation").digest()
    slot = int.from_bytes(digest, "big") - 1
    assert folded("SELECTOR") == bytes.fromhex("a9059cbb")
    assert folded("SLOT") == slot.to_bytes(32, "big")
    assert folded("PADDED") == bytes.fromhex("ab00")
    assert folded("TRUNCATED") == 0x34
    assert folded("NEGATIVE") == -1
