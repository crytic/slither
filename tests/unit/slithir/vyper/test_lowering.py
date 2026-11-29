"""Lowering of Vyper 0.4 constructs to SlithIR."""

import os
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from pathlib import Path

import pytest

from slither import Slither
from slither.core.cfg.node import NodeType
from slither.core.declarations.contract import Contract
from slither.core.declarations.function import Function
from slither.core.declarations.function_contract import FunctionContract
from slither.core.solidity_types.bounded_array_type import BoundedArrayType
from slither.core.solidity_types.elementary_type import ElementaryType
from slither.slithir.operations import (
    Assignment,
    Binary,
    BinaryType,
    Condition,
    Delete,
    HighLevelCall,
    InternalCall,
    LowLevelCall,
    Operation,
    SolidityCall,
    Transfer,
    TypeConversion,
)
from slither.slithir.variables import Constant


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


def test_flag_members_are_powers_of_two(slither_from_vyper_source: VyperSource) -> None:
    source = """
flag Role:
    A
    B
    C

@external
@view
def f() -> Role:
    return Role.C
"""
    with slither_from_vyper_source(source) as sl:
        conversions = [ir for ir in _irs(_function(sl, "f()")) if isinstance(ir, TypeConversion)]
        assert [ir.variable for ir in conversions] == [Constant("4", ElementaryType("uint256"))]


def test_range_loop(slither_from_vyper_source: VyperSource) -> None:
    source = """
@external
@pure
def f(n: uint256) -> uint256:
    total: uint256 = 0
    for i: uint256 in range(2, n, bound=5):
        total += i
    return total
"""
    with slither_from_vyper_source(source) as sl:
        function = _function(sl, "f(uint256)")
        (if_loop,) = [n for n in function.nodes if n.type == NodeType.IFLOOP]
        (condition,) = [ir for ir in if_loop.irs if isinstance(ir, Binary)]
        # Half-open range, the end evaluated once before the loop
        assert condition.type == BinaryType.LESS
        assert str(condition.variable_left) == "i"
        assert str(condition.variable_right) == "i_range_end"
        # The body is the true branch
        assert if_loop.son_true is not None and if_loop.son_true.type == NodeType.EXPRESSION
        assert if_loop.son_false is not None and if_loop.son_false.type == NodeType.ENDLOOP
        init = [n for n in function.nodes if n.variable_declaration is not None]
        assert [str(n.expression) for n in init[1:3]] == ["i = 2", "i_range_end = n"]
        checks = [ir for ir in _irs(function) if isinstance(ir, SolidityCall)]
        assert len(checks) == 2  # start <= end and end - start <= bound


def test_terminators_have_no_successor(slither_from_vyper_source: VyperSource) -> None:
    source = """
@external
def f(a: uint256) -> uint256:
    if a == 0:
        raise "zero"
    if a == 1:
        return 1
    return 2
"""
    with slither_from_vyper_source(source) as sl:
        function = _function(sl, "f(uint256)")
        for node in function.nodes:
            if node.type == NodeType.RETURN or "revert" in str(node.expression):
                assert not node.sons


def test_raw_call_reverting_on_failure(slither_from_vyper_source: VyperSource) -> None:
    source = """
@external
def f(target: address) -> Bytes[32]:
    raw_call(target, b"")
    ok: bool = raw_call(target, b"", revert_on_failure=False)
    return raw_call(target, b"", max_outsize=32, value=1) if ok else b""
"""
    with slither_from_vyper_source(source) as sl:
        function = _function(sl, "f(address)")
        calls = [ir for ir in _irs(function) if isinstance(ir, LowLevelCall)]
        assert len(calls) == 3
        # The first call is followed by the check of its success
        first_node = calls[0].node
        (check_node,) = first_node.sons
        assert "require(bool)(raw_call_success" in str(check_node.expression)
        # Its value is the success flag when it does not revert on failure
        assert calls[1].lvalue is not None
        assert calls[1].lvalue.type == ElementaryType("bool")


def test_send_reverts_on_failure(slither_from_vyper_source: VyperSource) -> None:
    source = """
@external
def f(to: address):
    send(to, 1)
"""
    with slither_from_vyper_source(source) as sl:
        assert any(isinstance(ir, Transfer) for ir in _irs(_function(sl, "f(address)")))


def test_pop_returns_the_element(slither_from_vyper_source: VyperSource) -> None:
    source = """
xs: DynArray[uint256, 4]

@external
def f() -> uint256:
    return self.xs.pop()
"""
    with slither_from_vyper_source(source) as sl:
        function = _function(sl, "f()")
        state = function.contract.get_state_variable_from_name("xs")
        assert state is not None and isinstance(state.type, BoundedArrayType)
        assert state.type.max_length == 4
        assert str(state.type) == "uint256[]"
        returned = [ir for ir in _irs(function) if isinstance(ir, Assignment)]
        assert any(str(ir.rvalue).startswith("REF_") for ir in returned)


def test_short_circuit(slither_from_vyper_source: VyperSource) -> None:
    source = """
xs: DynArray[uint256, 4]

@external
@view
def f(i: uint256) -> bool:
    return i < len(self.xs) and self.xs[i] == 1

@external
@view
def g(a: bool, b: bool) -> bool:
    return a and b
"""
    with slither_from_vyper_source(source) as sl:
        # The index access is only evaluated when the bound check passed
        guarded = _function(sl, "f(uint256)")
        assert any(n.type == NodeType.IF for n in guarded.nodes)
        # Operands that cannot revert are kept as a binary operation
        plain = _function(sl, "g(bool,bool)")
        assert not any(n.type == NodeType.IF for n in plain.nodes)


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


def test_interface_default_arguments(slither_from_vyper_source: VyperSource) -> None:
    source = """
interface Pool:
    def price(i: uint256 = 0) -> uint256: view

@external
@view
def f(pool: Pool) -> uint256:
    return staticcall pool.price() + staticcall pool.price(1)
"""
    with slither_from_vyper_source(source) as sl:
        function = _function(sl, "f(address)")
        # One function per ABI signature: the selector depends on the arguments given
        called = [ir.function for ir in _irs(function) if isinstance(ir, HighLevelCall)]
        assert [f.full_name for f in called if isinstance(f, Function)] == [
            "price()",
            "price(uint256)",
        ]


def test_typed_literals(slither_from_vyper_source: VyperSource) -> None:
    source = """
@external
@view
def f(a: int8) -> (int8, bytes32):
    return a - 100, block.prevrandao
"""
    with slither_from_vyper_source(source) as sl:
        function = _function(sl, "f(int8)")
        (binary,) = [ir for ir in _irs(function) if isinstance(ir, Binary)]
        assert binary.variable_right == Constant("100", ElementaryType("int8"))
        # block.prevrandao is a bytes32 in Vyper, a uint256 in Solidity
        conversions = [ir for ir in _irs(function) if isinstance(ir, TypeConversion)]
        assert [str(ir.type) for ir in conversions] == ["bytes32"]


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


def test_conditions(slither_from_vyper_source: VyperSource) -> None:
    source = """
@external
@pure
def f(a: uint256, b: uint256) -> uint256:
    if a > 2 and b // a > 1:
        return 1
    return 0
"""
    with slither_from_vyper_source(source) as sl:
        function = _function(sl, "f(uint256,uint256)")
        conditions = [ir for ir in _irs(function) if isinstance(ir, Condition)]
        # The short-circuit condition is evaluated into a variable, then tested
        assert any(str(c.value).startswith("condition_") for c in conditions)


def test_pop_leaves_the_element_in_storage(slither_from_vyper_source: VyperSource) -> None:
    # Vyper only decreases the length: the popped element stays in its slot
    source = """
xs: DynArray[uint256, 4]

@external
def f() -> uint256:
    return self.xs.pop()
"""
    with slither_from_vyper_source(source) as sl:
        function = _function(sl, "f()")
        assert not any(isinstance(ir, Delete) for ir in _irs(function))


def test_membership_in_a_list_short_circuits(slither_from_vyper_source: VyperSource) -> None:
    # Like x != a and x != b, the elements after the deciding one are not evaluated
    source = """
@internal
def fa() -> uint256:
    return 1

@internal
def fb() -> uint256:
    raise

@external
def f(x: uint256) -> bool:
    return x not in [self.fa(), self.fb()]

@external
def g(x: uint256) -> bool:
    return x in [1, 2, 3]
"""
    with slither_from_vyper_source(source) as sl:
        guarded = _function(sl, "f(uint256)")
        assert any(n.type == NodeType.IF for n in guarded.nodes)
        calls = [n for n in guarded.nodes if any(isinstance(ir, InternalCall) for ir in n.irs)]
        assert len(calls) == 2 and calls[0] is not calls[1]
        plain = _function(sl, "g(uint256)")
        assert not any(n.type == NodeType.IF for n in plain.nodes)


def test_append_reads_the_length_before_growing(slither_from_vyper_source: VyperSource) -> None:
    source = """
xs: DynArray[uint256, 4]

@external
def f():
    self.xs.append(len(self.xs))
"""
    with slither_from_vyper_source(source) as sl:
        irs = list(_irs(_function(sl, "f()")))
        stored = irs[-1]
        assert isinstance(stored, Assignment)
        # The appended value is a copy of the length read before the length is increased
        read = next(ir for ir in irs if isinstance(ir, Assignment) and ir.lvalue == stored.rvalue)
        assert irs.index(read) < next(i for i, ir in enumerate(irs) if isinstance(ir, Binary))


def test_ternary_on_a_short_circuit_condition(slither_from_vyper_source: VyperSource) -> None:
    # The condition is itself split (its right operand can revert): the value of the whole
    # condition still decides between the two branches of the ternary
    source = """
items: DynArray[uint256, 3]
s: int128

@external
def f(c: bool, x: uint256) -> int128:
    v: int128 = (self.s // self.s) if (c and (x in self.items)) else self.s
    return v
"""
    with slither_from_vyper_source(source) as sl:
        function = _function(sl, "f(bool,uint256)")
        branching = [n for n in function.nodes if n.type == NodeType.IF]
        assert len(branching) == 3
        inner = [n for n in branching if n.fathers and n.fathers[0].type == NodeType.IF]
        assert len(inner) == 2
        assert inner[0].sons == inner[1].sons and len(inner[0].sons) == 2


def test_membership_evaluates_the_value_once(slither_from_vyper_source: VyperSource) -> None:
    source = """
n: uint256

@internal
def h() -> uint256:
    self.n += 1
    return self.n

@external
def f() -> bool:
    return self.h() in [1, 2, 3]
"""
    with slither_from_vyper_source(source) as sl:
        calls = [ir for ir in _irs(_function(sl, "f()")) if isinstance(ir, InternalCall)]
        assert len(calls) == 1
