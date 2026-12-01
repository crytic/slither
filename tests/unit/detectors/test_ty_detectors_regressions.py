"""Regression tests for detector bugs found while migrating slither/detectors to strict typing."""

import logging

import pytest

from slither.core.declarations.solidity_variables import SolidityVariableComposed
from slither.detectors.compiler_bugs import enum_conversion
from slither.detectors.compiler_bugs.enum_conversion import EnumConversion
from slither.detectors.variables.uninitialized_state_variables import (
    UninitializedStateVarsDetection,
)


SIMPLE_SOURCE = """
pragma solidity 0.8.19;
contract C {
    uint x;
    function f(uint a) external payable {
        x = a;
    }
}
"""


def test_enum_conversion_of_solidity_variable(
    slither_from_solidity_source, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Solidity variable converted to an enum (e.g. E(msg.value), solc < 0.4.5) used to be added
    as an element of the result, which raised SlitherError("Impossible to add ... to the json").
    solc < 0.4.5 is not available, so the IR match is simulated."""
    with slither_from_solidity_source(SIMPLE_SOURCE) as slither:
        compilation_unit = slither.compilation_units[0]
        contract = compilation_unit.get_contract_from_name("C")[0]
        function = contract.get_function_from_signature("f(uint256)")
        assert function is not None
        node = function.nodes[-1]
        monkeypatch.setattr(
            enum_conversion,
            "_detect_dangerous_enum_conversions",
            lambda _function: [(node, SolidityVariableComposed("msg.value"))],
        )
        detector = EnumConversion(compilation_unit, slither, logging.getLogger("test"))
        results = detector._detect()
        assert len(results) == 1
        assert "msg.value of type: uint256" in results[0].data["description"]


def test_uninitialized_state_variables_proxy_memoization(slither_from_solidity_source) -> None:
    """The memoization of the variables written in proxies never hit (the attribute name was
    mangled), so it was recomputed for every contract."""
    with slither_from_solidity_source(SIMPLE_SOURCE) as slither:
        compilation_unit = slither.compilation_units[0]
        detector = UninitializedStateVarsDetection(
            compilation_unit, slither, logging.getLogger("test")
        )
        first = detector._variable_written_in_proxy()
        assert first == []
        assert detector._variable_written_in_proxy() is first
