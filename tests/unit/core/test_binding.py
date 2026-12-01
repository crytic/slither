"""The calls of a binding (slither.core.declarations.binding): each call's kind, target and
target contract, and the binding's declaration"""

import pytest

from slither.core.declarations.binding import CallKind, call_of, function_value
from slither.core.declarations.function import Function
from slither.core.declarations.function_contract import FunctionContract
from slither.core.declarations.solidity_variables import SolidityFunction
from slither.core.variables.state_variable import StateVariable
from slither.slithir.operations import InternalCall, LibraryCall

SOURCE = """
pragma solidity 0.8.28;
library L {
    function twice(uint x) public pure returns (uint) { return 2 * x; }
    function inc(uint x) internal pure returns (uint) { return x + 1; }
}
interface I { function get() external returns (uint); }
contract Base {
    uint public total;
    function hook() internal virtual returns (uint) { return 1; }
    function id(uint x) internal pure returns (uint) { return x; }
    function run(I i, address a) public {
        function (uint) internal pure returns (uint) fn = id;
        total += hook();
        total += i.get();
        total += this.total();
        total += L.twice(total);
        total += L.inc(total);
        total += fn(total);
        (bool ok, ) = a.call("");
        (ok, ) = a.delegatecall("");
        require(ok);
    }
}
contract Derived is Base {
    function hook() internal override returns (uint) { return 2; }
}
"""


def _run(sl, contract: str) -> Function:
    c = sl.get_contract_from_name(contract)[0]
    run = c.get_function_from_signature("run(address,address)")
    assert run is not None
    return run


def test_kinds_and_targets(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE, "0.8.28") as sl:
        run = _run(sl, "Derived")
        derived = sl.get_contract_from_name("Derived")[0]
        calls = {call.kind: call for call in run.calls if call.kind is not CallKind.BUILTIN}
        assert set(calls) == set(CallKind) - {CallKind.BUILTIN}
        # The virtual call reaches the override of the contract the body runs in
        internal = calls[CallKind.INTERNAL]
        assert internal.target is derived.get_function_from_signature("hook()")
        assert internal.target_contract is derived
        assert calls[CallKind.LIBRARY].target_contract.name == "L"
        assert calls[CallKind.DELEGATE].target is None
        assert calls[CallKind.LOW_LEVEL].target is None
        assert calls[CallKind.DYNAMIC].target is None
        builtins = [call.target for call in run.calls if call.kind is CallKind.BUILTIN]
        assert all(isinstance(target, SolidityFunction) for target in builtins)
        assert SolidityFunction("require(bool)") in builtins
        for call in run.calls:
            assert call.caller is run
            assert call in run.calls_at(call.node)


def test_external_targets(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE, "0.8.28") as sl:
        run = _run(sl, "Derived")
        derived = sl.get_contract_from_name("Derived")[0]
        external = [call for call in run.calls if call.kind is CallKind.EXTERNAL]
        by_contract = {call.target_contract.name: call.target for call in external}
        assert set(by_contract) == {"I", "Derived"}
        assert isinstance(by_contract["I"], Function) and by_contract["I"].name == "get"
        # `this.total()` calls the getter of the contract the body runs in
        getter = by_contract["Derived"]
        assert isinstance(getter, StateVariable) and getter.name == "total"
        assert [call.target_contract for call in external if call.target is getter] == [derived]


def test_library_calls(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE, "0.8.28") as sl:
        run = _run(sl, "Base")
        library = sl.get_contract_from_name("L")[0]
        targets = {
            call.target.name: call
            for call in run.calls
            if isinstance(call.target, Function) and call.target_contract is library
        }
        assert targets["twice"].kind is CallKind.LIBRARY
        assert isinstance(targets["twice"].operation, LibraryCall)
        assert targets["inc"].is_high_level is isinstance(targets["inc"].operation, LibraryCall)


def test_views_over_calls(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE, "0.8.28") as sl:
        run = _run(sl, "Derived")
        internal = [call.operation for call in run.calls if call.kind is CallKind.INTERNAL]
        assert run.internal_calls == internal
        assert all(isinstance(ir, InternalCall) for ir in internal)
        library = [call.operation for call in run.calls if call.kind is CallKind.LIBRARY]
        assert run.library_calls == library
        # The same Call objects, then those of the functions reached
        all_calls = run.all_calls()
        assert all_calls[: len(run.calls)] == run.calls


def test_declaration(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE, "0.8.28") as sl:
        inherited = _run(sl, "Derived")
        declared = _run(sl, "Base")
        assert inherited is not declared
        assert inherited.function is declared
        assert declared.function is declared
        assert isinstance(inherited, FunctionContract)
        assert inherited.contract.name == "Derived"


def test_deprecated_forms_warn(slither_from_solidity_source) -> None:
    with slither_from_solidity_source(SOURCE, "0.8.28") as sl:
        run = _run(sl, "Derived")
        derived = sl.get_contract_from_name("Derived")[0]
        with pytest.deprecated_call():
            pairs = run.high_level_calls
        expected = [(c.target_contract, c.operation) for c in run.calls if c.is_high_level]
        assert sorted(pairs, key=str) == sorted(expected, key=str)
        with pytest.deprecated_call():
            run.all_high_level_calls()
        with pytest.deprecated_call():
            derived.all_high_level_calls
        node = next(call.node for call in run.calls if call.is_high_level)
        with pytest.deprecated_call():
            node.high_level_calls


def test_targets_of_a_shared_body(slither_from_solidity_source) -> None:
    """The calls of the declaration's IR, made by a binding in another contract, reach what
    they reach in that contract: the targets come from the dispatch sites, not the IR."""
    with slither_from_solidity_source(SOURCE, "0.8.28") as sl:
        base_run, derived_run = _run(sl, "Base"), _run(sl, "Derived")
        derived = sl.get_contract_from_name("Derived")[0]
        operations = [ir for node in base_run.nodes for ir in node.irs]
        calls = [call for ir in operations if (call := call_of(derived_run, ir)) is not None]
        internal = next(c for c in calls if c.kind is CallKind.INTERNAL)
        assert internal.target is derived.get_function_from_signature("hook()")
        assert internal.target_contract is derived


def test_function_values_of_a_shared_body(slither_from_solidity_source) -> None:
    """A function value of the declaration's body reaches, in a binding of another contract,
    the function of that contract."""
    with slither_from_solidity_source(SOURCE, "0.8.28") as sl:
        base_run, derived_run = _run(sl, "Base"), _run(sl, "Derived")
        derived = sl.get_contract_from_name("Derived")[0]
        node, value = next(
            (node, value) for node in base_run.nodes for value in node.dispatch_sites
        )
        assert isinstance(value, FunctionContract) and value.contract.name == "Base"
        reached = function_value(derived_run, node, value)
        assert reached is derived.get_function_from_signature("id(uint256)")
        assert function_value(base_run, node, value) is value
