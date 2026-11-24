"""Regression tests for bugs found while strictly typing slither/solc_parsing (expressions, types)"""

from pathlib import Path

import pytest

from slither import Slither
from slither.solc_parsing.ast import nodes as n
from slither.solc_parsing.exceptions import ParsingError, VariableNotFound
from slither.solc_parsing.expressions.find_variable import find_variable
from slither.solc_parsing.solidity_types.type_parsing import parse_type

TOP_LEVEL_SOURCE = """
pragma solidity ^0.8.0;
uint256 constant TOP = 1;
contract C {
    function f() public pure returns (uint256) { return TOP; }
}
"""


def _solc_parser(slither: Slither):
    # pylint: disable=protected-access
    parsers = slither._parsers
    assert len(parsers) == 1
    return parsers[0]


def test_find_variable_not_found_in_top_level_context(slither_from_solidity_source) -> None:
    """find_variable must raise VariableNotFound (not AttributeError) without a contract context"""
    with slither_from_solidity_source(TOP_LEVEL_SOURCE) as slither:
        parser = _solc_parser(slither)
        # pylint: disable=protected-access
        top_level_variable_parser = parser._variables_top_level_parser[0]
        with pytest.raises(VariableNotFound, match="does_not_exist"):
            find_variable("does_not_exist", top_level_variable_parser)


def test_find_variable_without_name_uses_reference(slither_from_solidity_source) -> None:
    """A lookup without a name (user defined operators) resolves through the referenced declaration"""
    with slither_from_solidity_source(TOP_LEVEL_SOURCE) as slither:
        parser = _solc_parser(slither)
        contract = slither.get_contract_from_name("C")[0]
        # pylint: disable=protected-access
        top_level_variable_parser = parser._variables_top_level_parser[0]
        found, created = find_variable(None, top_level_variable_parser, contract.id)
        assert found == contract
        assert not created
        with pytest.raises(VariableNotFound):
            find_variable(None, top_level_variable_parser, -1)


def test_parse_type_unknown_node_in_compilation_unit_context(slither_from_solidity_source) -> None:
    """parse_type must raise ParsingError (not UnboundLocalError) for the compilation unit context"""
    with slither_from_solidity_source(TOP_LEVEL_SOURCE) as slither:
        parser = _solc_parser(slither)
        not_a_type = n.Literal(src="0:0:0", kind="number", value="1", hex_value=None)
        with pytest.raises(ParsingError, match="Type name not found"):
            parse_type(not_a_type, parser)  # ty: ignore[invalid-argument-type]
