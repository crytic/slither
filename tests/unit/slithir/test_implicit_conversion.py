"""Implicit conversions of Solidity are explicit TypeConversion operations in SlithIR

The conversions themselves are in the IR snapshot of test_data/ir/implicit_conversions.sol.
"""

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


TEST_FILE = Path(__file__).resolve().parent / "test_data" / "ir" / "implicit_conversions.sol"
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
    if isinstance(ir, InternalCall) and isinstance(ir.function, Function):
        return [str(p.type) for p in ir.function.parameters]
    if isinstance(ir, HighLevelCall) and ir.called_function is not None:
        return [str(p.type) for p in ir.called_function.parameters]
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


def test_value_before_widening(contract: Contract) -> None:
    """solc converts both operands of x < 512 to uint16: x is the value before the conversion"""
    comparison = _node(_function(contract, "binaries"), "c = x < 512")
    [binary] = [ir for ir in comparison.irs if isinstance(ir, Binary)]
    assert str(value_before_widening(binary.variable_left, comparison)) == "x"
