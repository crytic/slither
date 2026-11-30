"""UserDefinedType(t) builds ContractType, StructureType or EnumType, which compare and hash as
UserDefinedType always did"""

import copy
from typing import assert_type

import pytest

from slither.core.declarations import Contract, Enum, Structure
from slither.core.solidity_types import (
    ContractType,
    EnumType,
    StructureType,
    Type,
    UserDefinedType,
)
from slither.exceptions import SlitherException

SOURCE = """
pragma solidity 0.8.19;

struct Top { uint a; }

contract C {
    enum E { A, B }
    struct S { uint a; address b; }
}
"""


def test_kinds(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE) as sl:
        contract = sl.get_contract_from_name("C")[0]
        structure = contract.structures[0]
        enum = contract.enums[0]
        top = sl.compilation_units[0].structures_top_level[0]
        for declaration, kind in [
            (contract, ContractType),
            (structure, StructureType),
            (top, StructureType),
            (enum, EnumType),
        ]:
            t = UserDefinedType(declaration)
            assert type(t) is kind
            assert isinstance(t, UserDefinedType)
            assert t.type is declaration
            assert kind(declaration) == t
            assert hash(kind(declaration)) == hash(t)
            assert copy.copy(t) == t
        assert str(UserDefinedType(structure)) == "C.S"
        assert UserDefinedType(structure).storage_size == (64, True)
        assert UserDefinedType(contract).storage_size == (20, False)
        assert UserDefinedType(enum).storage_size == (1, False)
        assert UserDefinedType(contract) != UserDefinedType(structure)
        with pytest.raises(SlitherException):
            ContractType(structure)


def _static_narrowing(t: Type, contract: Contract, structure: Structure, enum: Enum) -> None:
    """Checked by ty, not run"""
    assert_type(UserDefinedType(contract), ContractType)
    assert_type(UserDefinedType(structure), StructureType)
    assert_type(UserDefinedType(enum), EnumType)
    if isinstance(t, ContractType):
        assert_type(t.type, Contract)
    if isinstance(t, StructureType):
        assert_type(t.type, Structure)
    if isinstance(t, EnumType):
        assert_type(t.type, Enum)
    if isinstance(t, UserDefinedType):
        assert_type(t.type, Contract | Enum | Structure)
