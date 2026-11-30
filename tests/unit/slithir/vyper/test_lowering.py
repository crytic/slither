"""Vyper 0.4 modules, reentrancy locks and custom errors.

The lowering of Vyper constructs is in the IR snapshot of test_data/ir/vyper_lowering.vy.
"""

import os
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from pathlib import Path

import pytest

from slither import Slither
from slither.core.declarations.contract import Contract
from slither.core.declarations.function import Function
from slither.core.declarations.function_contract import FunctionContract
from slither.slithir.operations import (
    InternalCall,
    Operation,
    SolidityCall,
)


VyperSource = Callable[[str], AbstractContextManager[Slither]]


def _function(sl: Slither, signature: str, contract_name: str | None = None) -> FunctionContract:
    contracts = [c for c in sl.contracts if not c.is_interface]
    contract = next(c for c in contracts if contract_name in (None, c.name))
    function = contract.get_function_from_signature(signature)
    assert isinstance(function, FunctionContract), signature
    return function


def _irs(function: Function) -> Iterator[Operation]:
    for node in function.nodes:
        yield from node.irs


def test_nonreentrant_pragma(slither_from_vyper_source: VyperSource) -> None:
    source = """# pragma version ^0.4.2
# pragma nonreentrancy on

counter: uint256

@external
def locked():
    self.counter += 1

@external
@reentrant
def unlocked():
    self.counter += 1

@external
@view
def reader() -> uint256:
    return self.counter

@internal
def helper():
    self.counter += 1
"""
    with slither_from_vyper_source(source) as sl:
        assert not _function(sl, "locked()").is_reentrant
        assert not _function(sl, "reader()").is_reentrant
        assert _function(sl, "unlocked()").is_reentrant
        assert not _function(sl, "helper()").modifiers


def test_nonreentrant_decorator(slither_from_vyper_source: VyperSource) -> None:
    source = """
@external
@nonreentrant
def locked():
    raw_call(msg.sender, b"")

@external
def unlocked():
    raw_call(msg.sender, b"")
"""
    with slither_from_vyper_source(source) as sl:
        locked = _function(sl, "locked()")
        assert [m.name for m in locked.modifiers] == ["nonreentrant"]
        assert not locked.is_reentrant
        assert _function(sl, "unlocked()").is_reentrant


MODULE = """
counter: uint256

@deploy
def __init__():
    self.counter = 1

@internal
def bump() -> uint256:
    self.counter += 1
    return self.counter

@external
def exported() -> uint256:
    return self.counter

@external
def not_exported() -> uint256:
    return 0
"""

MAIN = """
import lib

total: uint256
initializes: lib
exports: lib.exported

@deploy
def __init__():
    lib.__init__()

@external
def f() -> uint256:
    self.total = lib.bump()
    return self.total
"""


@pytest.fixture
def modules(tmp_path: Path) -> Slither:
    (tmp_path / "lib.vy").write_text(MODULE)
    (tmp_path / "main.vy").write_text(MAIN)
    return Slither(str(tmp_path / "main.vy"))


def test_module_inclusion(modules: Slither) -> None:
    main = next(c for c in modules.contracts if c.name == "main")
    lib = next(c for c in modules.contracts if c.name == "lib")
    assert main.inheritance == [lib]
    names = {f.canonical_name for f in main.functions}
    # Internal functions and __init__ are included, external ones only when exported
    assert {"lib.__init__()", "lib.bump()", "lib.exported()"} <= names
    assert "lib.not_exported()" not in names
    # initializes: lib allocates lib's storage where it is declared
    assert [v.canonical_name for v in main.storage_variables_ordered] == [
        "main.total",
        "lib.counter",
    ]
    # The slots are the ones the compiler reports (Vyper does not pack storage)
    layout = [
        main.compilation_unit.storage_layout_of(main, v) for v in main.storage_variables_ordered
    ]
    assert layout == [(0, 0), (1, 0)]


def test_module_internal_call(modules: Slither) -> None:
    main: Contract = next(c for c in modules.contracts if c.name == "main")
    function = main.get_function_from_signature("f()")
    assert function is not None
    (call,) = [ir for ir in _irs(function) if isinstance(ir, InternalCall)]
    # The call targets main's copy of lib.bump, which writes lib's storage
    assert isinstance(call.function, FunctionContract)
    assert call.function.contract == main
    assert call.function.contract_declarer.name == "lib"
    assert [v.canonical_name for v in call.function.state_variables_written] == ["lib.counter"]


def test_detectors_semantics(slither_from_vyper_source: VyperSource) -> None:
    from slither.detectors.shadowing.local import LocalShadowing
    from slither.detectors.variables.unused_state_variables import UnusedStateVars

    source = """
BOUND: constant(uint256) = 4
owner: address

@external
def f(owner: address, xs: DynArray[uint256, BOUND]) -> uint256:
    self.owner = owner
    return len(xs)
"""
    with slither_from_vyper_source(source) as sl:
        sl.register_detector(UnusedStateVars)
        sl.register_detector(LocalShadowing)
        results = [r for detector in sl.run_detectors() for r in detector]
        # BOUND is used as the bound of the DynArray; a local cannot shadow self.owner
        assert results == []


def test_custom_errors(tmp_path: Path) -> None:
    from slither.vyper_parsing.compilation import vyper_version

    vyper = os.environ.get("SLITHER_TEST_VYPER_05", "vyper")
    if vyper_version(vyper).minor < 5:
        pytest.skip("custom errors need Vyper >= 0.5 (set SLITHER_TEST_VYPER_05)")
    target = tmp_path / "errors.vy"
    target.write_text(
        """
error Insufficient:
    needed: uint256
    have: uint256

@external
def f(x: uint256):
    if x > 3:
        raise Insufficient(needed=x, have=3)
"""
    )
    sl = Slither(str(target), vyper=vyper)
    function = _function(sl, "f(uint256)")
    (revert,) = [ir for ir in _irs(function) if isinstance(ir, SolidityCall)]
    assert revert.function.name == "revert Insufficient(uint256,uint256)"
    assert not revert.node.sons


def test_raw_create_without_revert(slither_from_vyper_source: VyperSource) -> None:
    """raw_create(..., revert_on_failure=False) returns empty(address) instead of reverting"""
    source = """
@external
def make(code: Bytes[64]) -> (address, address):
    return raw_create(code, revert_on_failure=False), raw_create(code)
"""
    with slither_from_vyper_source(source) as sl:
        function = _function(sl, "make(bytes)")
        creates = [ir for ir in _irs(function) if isinstance(ir, SolidityCall)]
        assert [ir.revert_on_failure for ir in creates] == [False, True]
        ssa = [ir for node in function.nodes for ir in node.irs_ssa]
        assert [ir.revert_on_failure for ir in ssa if isinstance(ir, SolidityCall)] == [
            False,
            True,
        ]
