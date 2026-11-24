"""Implicit conversions of Solidity are explicit TypeConversion operations in SlithIR"""

from functools import cache
from pathlib import Path

import pytest

from slither import Slither
from slither.core.cfg.node import Node
from slither.core.declarations import Contract, Function
from slither.core.solidity_types import MappingType
from slither.slithir.operations import (
    Assignment,
    Binary,
    BinaryType,
    HighLevelCall,
    Index,
    InternalCall,
    NewContract,
    NewStructure,
    Operation,
    Return,
    TypeConversion,
)
from slither.slithir.utils.implicit_conversion import value_before_widening
from slither.slithir.variables import Constant

TEST_FILE = Path(__file__).resolve().parent / "test_data" / "implicit_conversions.sol"
_KEEP_RIGHT_OPERAND = (BinaryType.POWER, BinaryType.LEFT_SHIFT, BinaryType.RIGHT_SHIFT)


@cache
def _slither(solc_path: str) -> Slither:
    return Slither(TEST_FILE.as_posix(), solc=solc_path)


@pytest.fixture(name="contract")
def fixture_contract(solc_binary_path) -> Contract:
    return _slither(solc_binary_path("0.8.28")).get_contract_from_name("C")[0]


def _function(contract: Contract, name: str) -> Function:
    return next(f for f in contract.functions_declared if f.name == name)


def _type(value: object) -> str:
    return str(getattr(value, "type", None))


def _node(function: Function, expression: str) -> Node:
    [node] = [n for n in function.nodes if str(n.expression) == expression]
    return node


def _conversions(node: Node) -> list[tuple[str, str]]:
    return [(str(ir.variable), str(ir.type)) for ir in node.irs if isinstance(ir, TypeConversion)]


def _parameter_types(ir: Operation) -> list[str] | None:
    if isinstance(ir, (InternalCall, HighLevelCall)) and isinstance(ir.function, Function):
        return [str(p.type) for p in ir.function.parameters]
    if isinstance(ir, NewContract) and ir.contract_created.constructor:
        return [str(p.type) for p in ir.contract_created.constructor.parameters]
    if isinstance(ir, NewStructure):
        return [str(e.type) for e in ir.structure.elems_ordered]
    return None


def _operand_errors(ir: Operation, function: Function) -> list[str]:
    """The operands of ir whose type is not the one ir expects"""
    pairs: list[tuple[object, str]] = []
    if isinstance(ir, Assignment):
        pairs = [(ir.rvalue, _type(ir.lvalue))]
    elif isinstance(ir, Binary) and ir.type not in _KEEP_RIGHT_OPERAND:
        pairs = [(ir.variable_right, _type(ir.variable_left))]
        if not BinaryType.return_bool(ir.type):
            pairs.append((ir.variable_left, _type(ir.lvalue)))
    elif isinstance(ir, Index) and isinstance(ir.variable_left.type, MappingType):
        pairs = [(ir.variable_right, str(ir.variable_left.type.type_from))]
    elif isinstance(ir, Return):
        pairs = list(zip(ir.values, [str(r.type) for r in function.returns], strict=True))
    else:
        types = _parameter_types(ir)
        if types is not None and isinstance(
            ir, (InternalCall, HighLevelCall, NewContract, NewStructure)
        ):
            pairs = list(zip(ir.arguments, types, strict=True))
    return [f"{ir}: {value} is {_type(value)}, not {t}" for value, t in pairs if _type(value) != t]


def test_ir_is_type_correct(contract: Contract) -> None:
    errors = [
        error
        for function in contract.functions_declared
        if function.name != "inAssembly"
        for node in function.nodes
        for ir in node.irs
        for error in _operand_errors(ir, function)
    ]
    assert errors == []


def test_assignment_conversions(contract: Contract) -> None:
    function = _function(contract, "assignments")
    assert _conversions(_node(function, "a = x")) == [("x", "uint256")]
    assert _conversions(_node(function, "si = y")) == [("y", "int256")]
    assert _conversions(_node(function, "b32 = z")) == [("z", "bytes32")]
    assert _conversions(_node(function, "a += x")) == [("x", "uint256")]
    # Literal arithmetic is folded to a constant, which takes the declared type
    [folded] = _node(function, "folded = 1 + 2").irs
    assert isinstance(folded, Assignment) and isinstance(folded.rvalue, Constant)
    assert (folded.rvalue.value, str(folded.rvalue.type)) == (3, "uint8")
    assert folded.rvalue.original_value == "1 + 2"


def test_literals_take_their_target_type(contract: Contract) -> None:
    function = _function(contract, "assignments")
    [lit] = _node(function, "lit = 5").irs
    assert isinstance(lit, Assignment) and isinstance(lit.rvalue, Constant)
    assert (lit.rvalue.value, str(lit.rvalue.type)) == (5, "uint16")
    [h] = _node(function, "h = abc").irs
    assert isinstance(h, Assignment) and isinstance(h.rvalue, Constant)
    assert str(h.rvalue.type) == "bytes32"
    assert h.rvalue.bytes_value() == b"abc".ljust(32, b"\0")
    assert h.rvalue.original_value == "abc"


STRING_TO_FIXED_BYTES = """
contract D {
    mapping(bytes4 => uint256) m;
    function f() external returns (bytes4 digits, bytes4 short) {
        digits = "1234";
        short = "ab";
        m["12"] = 1;
    }
}
"""


def test_string_literal_to_fixed_bytes_keeps_its_bytes(slither_from_solidity_source) -> None:
    """A string literal of digits is text, not the number it spells"""
    with slither_from_solidity_source(STRING_TO_FIXED_BYTES, "0.8.28") as slither:
        [function] = slither.get_contract_from_name("D")[0].functions_declared
        constants = {
            str(node.expression): [v for ir in node.irs for v in ir.read if isinstance(v, Constant)]
            for node in function.nodes
        }
    [digits] = constants["digits = 1234"]
    assert (digits.value, digits.bytes_value()) == ("0x31323334", b"1234")
    [short] = constants["short = ab"]
    assert short.bytes_value() == b"ab\0\0"
    key = constants["m[12] = 1"][0]
    assert (str(key.type), key.bytes_value()) == ("bytes4", b"12\0\0")


def test_binary_common_type(contract: Contract) -> None:
    function = _function(contract, "binaries")
    assert _conversions(_node(function, "r = x + a")) == [("x", "uint256")]
    # solc converts both operands of x < 512 to uint16
    comparison = _node(function, "c = x < 512")
    assert _conversions(comparison) == [("x", "uint16")]
    [binary] = [ir for ir in comparison.irs if isinstance(ir, Binary)]
    assert str(value_before_widening(binary.variable_left, comparison)) == "x"
    # The literal takes the type of the other operand
    product = _node(function, "p = x * 3")
    assert _conversions(product) == []
    [binary] = [ir for ir in product.irs if isinstance(ir, Binary)]
    assert (_type(binary.variable_right), _type(binary.lvalue)) == ("uint8", "uint8")
    # The right operand of shifts and exponentiation keeps its type
    assert _conversions(_node(function, "r = r + (a << x) + a ** x")) == []


def test_call_argument_conversions(contract: Contract) -> None:
    function = _function(contract, "calls")
    expected = [("x", "uint256"), ("y", "int256")]
    assert _conversions(_node(function, "g(x,y)")) == expected
    assert _conversions(_node(function, "this.g(x,y)")) == expected
    assert _conversions(_node(function, "st = S(x,y)")) == expected
    assert _conversions(_node(function, "new Created(x)")) == [("x", "uint256")]


def test_storage_access_conversions(contract: Contract) -> None:
    function = _function(contract, "storageAccess")
    assert _conversions(_node(function, "m[x] = x")) == [("x", "uint256"), ("x", "uint256")]
    assert _conversions(_node(function, "mb[k] = 1")) == [("k", "bytes32")]
    assert _conversions(_node(function, "arr.push(x)")) == [("x", "uint256")]
    assert _conversions(_node(function, "arr[x] = 2")) == [("x", "uint256")]


def test_return_conversions(contract: Contract) -> None:
    assert _conversions(_function(contract, "returns8").nodes[-1]) == [("x", "uint256")]
    tuple_return = _function(contract, "returnsTuple").nodes[-1]
    assert _conversions(tuple_return) == [("x", "uint256"), ("y", "int256")]


def test_contract_upcast(contract: Contract) -> None:
    assert _conversions(_node(_function(contract, "upcast"), "b = d")) == [("d", "Base")]


def test_no_implicit_conversion_for_user_types_and_assembly(contract: Contract) -> None:
    user_types = _function(contract, "userTypes")
    # Only the explicit U.wrap
    assert [c for n in user_types.nodes for c in _conversions(n)] == [("v", "C.U")]
    assembly = _function(contract, "inAssembly")
    assert [c for n in assembly.nodes for c in _conversions(n)] == []


def test_conversions_in_ssa(contract: Contract) -> None:
    node = _node(_function(contract, "binaries"), "r = x + a")
    [conversion] = [ir for ir in node.irs_ssa if isinstance(ir, TypeConversion)]
    [binary] = [ir for ir in node.irs_ssa if isinstance(ir, Binary)]
    assert binary.variable_left is conversion.lvalue
