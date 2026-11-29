"""Regression tests for bugs found while typing slithir/visitors/formatters with ty"""

from pathlib import Path

from slither.core.solidity_types.elementary_type import ElementaryType
from slither.detectors.functions.external_function import ExternalFunction
from slither.detectors.naming_convention.naming_convention import NamingConvention
from slither.formatters.functions.external_function import custom_format
from slither.formatters.naming_convention.naming_convention import (
    custom_format as naming_convention_format,
)
from slither.slithir.operations import InternalCall
from slither.slithir.variables.constant import Constant
from slither.visitors.expression.constants_folding import ConstantFolding


EXTERNAL_FUNCTION_SOURCE = """
pragma solidity 0.5.16;
contract C {
    function f(uint[] memory a) public returns (uint) {
        return a[0];
    }
}
"""


def test_external_function_formatter(slither_from_solidity_source) -> None:
    """The formatter used to pass a FileScope where a compilation unit is expected
    (AttributeError: 'FileScope' object has no attribute 'core')"""
    with slither_from_solidity_source(EXTERNAL_FUNCTION_SOURCE, solc_version="0.5.16") as sl:
        sl.register_detector(ExternalFunction)
        results = [r for detector_results in sl.run_detectors() for r in detector_results]
        assert len(results) == 1
        result = results[0]
        compilation_unit = sl.compilation_units[0]
        custom_format(compilation_unit, result)
        patches = [p for file_patches in result["patches"].values() for p in file_patches]
        assert len(patches) == 1
        assert patches[0]["old_string"] == "public"
        assert patches[0]["new_string"] == "external"


def test_constant_ordering() -> None:
    """Constant < Constant used to raise TypeError (int < Constant)"""
    one = Constant("1")
    two = Constant("2")
    assert one < two
    assert not two < one
    assert two > one
    assert Constant("a", ElementaryType("string")) < "b"


def test_unresolved_internal_call_str() -> None:
    """str() of an InternalCall whose function is not resolved yet used to raise AttributeError"""
    ir = InternalCall(("f", "C"), 0, None, "")
    assert str(ir) == "INTERNAL_CALL, C.f()"


CONSTANT_FROM_LIBRARY_SOURCE = """
pragma solidity 0.8.19;
library A { uint constant X = 2 * 3; }
contract B { uint constant Y = A.X + 1; }
"""


def test_constant_folding_binary_constant_from_other_contract(slither_from_solidity_source) -> None:
    """A constant of another contract defined by a BinaryOperation used to be stored as the
    expression itself, so folding expressions using it raised NotConstant"""
    with slither_from_solidity_source(CONSTANT_FROM_LIBRARY_SOURCE) as sl:
        contract = sl.get_contract_from_name("B")[0]
        variable = contract.get_state_variable_from_name("Y")
        assert variable is not None and variable.expression is not None
        assert ConstantFolding(variable.expression, "uint256").result().value == 7


NAMING_CONVENTION_SOURCE = """
pragma solidity 0.8.19;
library lib {
    function f() external returns (uint) { return 1; }
}
contract C {
    enum badEnum { A }
    mapping(badEnum => uint) m;
    function g() public returns (uint) { return lib.f(); }
}
"""


def _naming_convention_patches(sl, name: str) -> tuple[str, list[dict]]:
    sl.register_detector(NamingConvention)
    results = [r for detector_results in sl.run_detectors() for r in detector_results]
    results = [r for r in results if r["elements"][0]["name"] == name]
    assert len(results) == 1
    result = results[0]
    naming_convention_format(sl.compilation_units[0], result)
    assert len(result["patches"]) == 1
    return next(iter(result["patches"].items()))


def test_naming_convention_format_library_used_in_ir(slither_from_solidity_source) -> None:
    """Renaming a CapWords target used in an IR (here the LibraryCall destination) used to pass
    bytes to _convert_CapWords (TypeError: a bytes-like object is required)"""
    with slither_from_solidity_source(NAMING_CONVENTION_SOURCE) as sl:
        _, patches = _naming_convention_patches(sl, "lib")
        assert {(p["old_string"], p["new_string"]) for p in patches} == {("lib", "Lib")}
        # declaration + call site
        assert len(patches) == 2


def test_naming_convention_format_mapping_key(slither_from_solidity_source) -> None:
    """A user defined type used as mapping key was never patched (a Type was compared to the
    declaration, which is always False)"""
    with slither_from_solidity_source(NAMING_CONVENTION_SOURCE) as sl:
        filename, patches = _naming_convention_patches(sl, "badEnum")
        source = Path(filename).read_text(encoding="utf8").encode("utf8")
        patched_texts = {source[p["start"] : p["end"]] for p in patches}
        assert patched_texts == {b"badEnum"}
        starts = {p["start"] for p in patches}
        mapping_key_start = source.index(b"mapping(badEnum") + len(b"mapping(")
        assert mapping_key_start in starts
