"""
Regression tests for bugs found while enabling strict ty type checking on slither/core
"""

import sys
from pathlib import Path

import pytest
from crytic_compile.utils.naming import Filename

from slither.core.declarations import Contract, Import
from slither.core.declarations.solidity_import_placeholder import SolidityImportPlaceHolder
from slither.core.declarations.solidity_variables import SolidityVariable
from slither.core.scope.scope import FileScope
from slither.core.variables.variable import Variable

CALLER_CALLEE = """
pragma solidity ^0.8.0;
contract C {
    uint a;
    function g() internal { a = 1; a = 2; }
    function f() public { g(); }
}
"""

LIBRARY_CALL = """
pragma solidity ^0.8.0;
library L { function inc(uint x) external pure returns (uint) { return x + 1; } }
contract C {
    uint a;
    function f() public { a = L.inc(a); }
}
"""


def test_recursive_getters_do_not_mutate_cached_lists(slither_from_solidity_source):
    """all_slithir_operations()/all_expressions() used to extend the cached
    slithir_operations/expressions lists of the function in place"""
    with slither_from_solidity_source(CALLER_CALLEE) as sl:
        f = sl.get_contract_from_name("C")[0].get_function_from_signature("f()")
        assert f is not None
        operations = list(f.slithir_operations)
        expressions = list(f.expressions)
        nodes = list(f.nodes)

        assert len(f.all_slithir_operations()) > len(operations)
        assert len(f.all_expressions()) > len(expressions)
        f.all_nodes()

        assert f.slithir_operations == operations
        assert f.expressions == expressions
        assert f.nodes == nodes


def test_variables_read_contains_only_variables(slither_from_solidity_source):
    """The library contract (destination of a library call) used to be reported
    in Node.variables_read / Function.variables_read"""
    with slither_from_solidity_source(LIBRARY_CALL) as sl:
        f = sl.get_contract_from_name("C")[0].get_function_from_signature("f()")
        assert f is not None
        assert all(isinstance(v, (Variable, SolidityVariable)) for v in f.variables_read)
        assert not any(isinstance(v, Contract) for v in f.variables_read)
        for node in f.nodes:
            assert not any(isinstance(v, Contract) for v in node.variables_read)
        assert [str(v) for v in f.state_variables_read] == ["a"]


def test_import_placeholder_equality_compares_both_imports():
    """SolidityImportPlaceHolder.__eq__ compared the import filename with itself,
    so placeholders of different imports were equal"""
    scope = FileScope(Filename("main.sol", "main.sol", "main.sol", "main.sol"))
    import_a = Import(Path("a.sol"), scope)
    import_a.alias = "A"
    import_b = Import(Path("b.sol"), scope)
    import_b.alias = "B"
    import_a2 = Import(Path("a.sol"), scope)
    import_a2.alias = "A2"

    placeholder_a = SolidityImportPlaceHolder(import_a)
    assert placeholder_a != SolidityImportPlaceHolder(import_b)
    assert placeholder_a == SolidityImportPlaceHolder(import_a2)
    assert placeholder_a != "a.sol"


def test_no_compilation_export_without_json_output(monkeypatch, solc_binary_path, tmp_path):
    """main_impl tested the function output_to_sarif instead of outputting_sarif,
    so the JSON results (compilation export, ...) were always computed"""
    import slither.__main__ as slither_main

    def _fail(*_args, **_kwargs):
        raise AssertionError("generate_standard_export must not be called without --json")

    monkeypatch.setattr(slither_main, "generate_standard_export", _fail)

    target = tmp_path / "c.sol"
    target.write_text(CALLER_CALLEE, encoding="utf8")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "slither",
            str(target),
            "--solc",
            solc_binary_path("0.8.19"),
            "--detect",
            "naming-convention",
        ],
    )
    detectors, printers = slither_main.get_detectors_and_printers()
    # generate_standard_export raising AssertionError would make the test fail
    with pytest.raises(SystemExit):
        slither_main.main_impl(all_detector_classes=detectors, all_printer_classes=printers)
