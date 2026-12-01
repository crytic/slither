"""Detector results on Vyper programs of issues fixed by the overhaul."""

import shutil
from pathlib import Path

import pytest

from slither import Slither
from slither.detectors.abstract_detector import AbstractDetector
from slither.detectors.functions.unimplemented import UnimplementedFunctionDetection
from slither.detectors.shadowing.abstract import ShadowingAbstractDetection
from slither.detectors.variables.could_be_constant import CouldBeConstant
from slither.detectors.variables.unused_state_variables import UnusedStateVars

pytestmark = pytest.mark.skipif(shutil.which("vyper") is None, reason="needs vyper")


def _findings(slither: Slither, *detectors: type[AbstractDetector]) -> list[str]:
    for detector in detectors:
        slither.register_detector(detector)
    return [result["description"] for results in slither.run_detectors() for result in results]


def test_local_shadowing_a_state_variable_2379(slither_from_vyper_source) -> None:
    """crytic/slither#2379: a state variable written through `self.x` from a local named x was
    reported as could-be-constant"""
    source = """
x: public(uint256)

@external
def foo():
    x: uint256 = 12
    x += 1
    self.x = x
"""
    with slither_from_vyper_source(source) as slither:
        assert _findings(slither, CouldBeConstant) == []


def test_statement_after_pass_2192(slither_from_vyper_source) -> None:
    """crytic/slither#2192: the statements after `pass` were dropped, so the internal function
    was unimplemented and the state variable unused"""
    source = """
var: uint256

@internal
def bar(a: uint256):
    pass
    self.var = a

@external
def foo():
    self.bar(2)
"""
    with slither_from_vyper_source(source) as slither:
        detectors = (UnimplementedFunctionDetection, UnusedStateVars, CouldBeConstant)
        assert _findings(slither, *detectors) == []


def test_module_storage_is_namespaced(tmp_path) -> None:
    """Vyper namespaces the storage of a module (counter.count, self.count): a variable named like
    one of an initialized module's does not shadow it"""
    Path(tmp_path, "counter.vy").write_text("count: uint256\n")
    main = Path(tmp_path, "main.vy")
    main.write_text(
        """
import counter

initializes: counter

count: uint256

@external
def bump():
    self.count += 1
    counter.count += 1
"""
    )
    slither = Slither(main.as_posix())
    assert _findings(slither, ShadowingAbstractDetection) == []
