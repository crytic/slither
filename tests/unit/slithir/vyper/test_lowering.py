"""Vyper 0.4 modules, reentrancy locks and custom errors.

The lowering of Vyper constructs is in the IR snapshot of test_data/ir/vyper_lowering.vy.
"""

from pathlib import Path

import pytest

from slither import Slither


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
