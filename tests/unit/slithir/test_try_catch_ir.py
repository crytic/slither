"""Data dependency through try/catch: results only flow on the success edge

The IR and SSA of try/catch are in the snapshot of test_data/ir/try_catch.sol.
"""

from functools import cache
from pathlib import Path

import pytest

from slither import Slither
from slither.analyses.data_dependency.data_dependency import is_dependent
from slither.core.cfg.node import Node, NodeType
from slither.core.declarations import Contract, Function
from slither.core.variables.local_variable import LocalVariable
from slither.slithir.operations import (
    Catch,
    Operation,
    OperationWithLValue,
    Unpack,
)
from slither.slithir.variables import LocalIRVariable, StateIRVariable


TEST_FILE = Path(__file__).resolve().parent / "test_data" / "ir" / "try_catch.sol"


@cache
def _slither(solc_path: str) -> Slither:
    return Slither(TEST_FILE.as_posix(), solc=solc_path)


@pytest.fixture(name="contract")
def fixture_contract(solc_binary_path) -> Contract:
    return _slither(solc_binary_path("0.8.28")).get_contract_from_name("T")[0]


def _function(contract: Contract, name: str) -> Function:
    return next(f for f in contract.functions_declared if f.name == name)


def _node(function: Function, node_type: NodeType) -> Node:
    [node] = [n for n in function.nodes if n.type is node_type]
    return node


def _local(function: Function, name: str) -> LocalVariable:
    variable = function.get_local_variable_from_name(name)
    assert variable is not None
    return variable


def _unpacks(irs: list[Operation]) -> list[Unpack]:
    unpacks = [ir for ir in irs if isinstance(ir, Unpack)]
    assert len(unpacks) == len(irs)
    return unpacks


def _catch(irs: list[Operation]) -> Catch:
    [ir] = irs
    assert isinstance(ir, Catch)
    return ir


def _lvalue_index(ir: Operation) -> int:
    assert isinstance(ir, OperationWithLValue)
    lvalue = ir.lvalue
    assert isinstance(lvalue, (LocalIRVariable, StateIRVariable))
    return lvalue.index


def test_data_dependency_through_success_edge(contract: Contract) -> None:
    function = _function(contract, "clauses")
    a = _local(function, "a")
    i = _local(function, "i")
    r = _local(function, "r")
    code = _local(function, "code")
    assert is_dependent(a, i, function)
    assert is_dependent(r, a, function)
    assert is_dependent(r, code, function)
    assert not is_dependent(code, i, function)
