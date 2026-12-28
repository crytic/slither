from pathlib import Path

import pytest

from slither import Slither
from slither.core.declarations import Function
from slither.detectors.operations.unchecked_low_level_return_values import UncheckedLowLevel
from slither.detectors.statements.controlled_delegatecall import ControlledDelegateCall
from slither.slithir.operations import LowLevelCall, SolidityCall
from slither.slithir.variables import Constant

TEST_DATA_DIR = Path(__file__).resolve().parent / "test_data"
SOLC_VERSIONS = ["0.6.12", "0.8.20"]


@pytest.fixture(params=SOLC_VERSIONS)
def contract(request, solc_binary_path):
    solc_path = solc_binary_path(request.param)
    source = Path(TEST_DATA_DIR, "assembly_low_level_calls.sol").read_text(encoding="utf8")
    target = Path(request.getfixturevalue("tmp_path"), "assembly_low_level_calls.sol")
    target.write_text(source.replace("^0.8.0", request.param), encoding="utf8")
    slither = Slither(target.as_posix(), solc=solc_path)
    return slither.get_contract_from_name("AssemblyCalls")[0]


def _function(contract, name: str) -> Function:
    return next(f for f in contract.functions if f.name == name)


def _only_low_level_call(function: Function) -> LowLevelCall:
    calls = function.low_level_calls
    assert len(calls) == 1
    return calls[0]


def test_call_keeps_destination_and_value(contract) -> None:
    function = _function(contract, "callWithValue")
    call = _only_low_level_call(function)
    assert call.function_name == "call"
    assert call.destination.name == "to"
    assert call.call_value.name == "amount"
    assert call.call_gas is None
    assert call.can_send_eth()


def test_call_keeps_explicit_gas_and_drops_zero_value(contract) -> None:
    call = _only_low_level_call(_function(contract, "callWithGas"))
    assert isinstance(call.call_gas, Constant)
    assert call.call_gas.value == 5000
    assert call.call_value is None


def test_delegatecall_and_staticcall(contract) -> None:
    delegate = _only_low_level_call(_function(contract, "delegate"))
    assert delegate.function_name == "delegatecall"
    assert delegate.can_reenter()
    static = _only_low_level_call(_function(contract, "staticRead"))
    assert static.function_name == "staticcall"
    assert not static.can_reenter()


@pytest.mark.parametrize("name", ["precompile", "p256Verify"])
def test_precompile_call_is_not_lifted(contract, name: str) -> None:
    function = _function(contract, name)
    assert not function.low_level_calls
    names = [ir.function.name for ir in function.solidity_calls]
    assert "staticcall(uint256,uint256,uint256,uint256,uint256,uint256)" in names


def test_ignored_call_result_is_unchecked(contract) -> None:
    function = _function(contract, "ignored")
    names = [ir.function.name for ir in function.solidity_calls]
    assert "pop(uint256)" not in names
    assert UncheckedLowLevel.detect_unused_return_values(function)
    for checked in ("callWithGas", "delegate", "staticRead"):
        assert not UncheckedLowLevel.detect_unused_return_values(_function(contract, checked))


def test_controlled_delegatecall_is_detected(contract) -> None:
    slither = contract.compilation_unit.core
    slither.register_detector(ControlledDelegateCall)
    results = [r for per_detector in slither.run_detectors() for r in per_detector]
    assert any("delegate(address)" in r["description"] for r in results)


def test_no_solidity_call_left_for_lifted_builtins(contract) -> None:
    lifted = {"call", "delegatecall", "callcode"}
    for function in contract.functions:
        for ir in function.slithir_operations:
            if isinstance(ir, SolidityCall):
                assert ir.function.name.split("(")[0] not in lifted
