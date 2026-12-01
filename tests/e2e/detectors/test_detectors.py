import os
from pathlib import Path
import sys

import pytest
from crytic_compile import CryticCompile, save_to_zip
from crytic_compile.utils.zip import load_from_zip

from solc_select import solc_select

from slither import Slither
from slither.detectors.abstract_detector import AbstractDetector
from slither.detectors import all_detectors
from slither.detectors.examples.backdoor import Backdoor


class Test:
    def __init__(
        self,
        detector: type[AbstractDetector],
        test_file: str,
        solc_ver: str,
        additional_files: list[str] | None = None,
        options: dict[str, bool] | None = None,
    ):
        """


        :param detector:
        :param test_file:
        :param solc_ver:
        :param additional_files: If the test changes additional files, list them here to allow the
        test to update the source mapping
        :param options: Slither options to run the detector with
        """
        self.detector = detector
        self.test_file = test_file
        self.solc_ver = solc_ver
        if additional_files is None:
            self.additional_files = []
        else:
            self.additional_files = additional_files
        self.options = options or {}


def set_solc(test_item: Test):
    # hacky hack hack to pick the solc version we want
    env = dict(os.environ)

    if not solc_select.artifact_path(test_item.solc_ver).exists():
        print("Installing solc version", test_item.solc_ver)
        solc_select.install_artifacts([test_item.solc_ver])
    env["SOLC_VERSION"] = test_item.solc_ver
    os.environ.clear()
    os.environ.update(env)


def id_test(test_item: Test):
    test_id = f"{test_item.detector.__name__}-{test_item.solc_ver}-{test_item.test_file}"
    return "-".join([test_id, *sorted(test_item.options)])


# Reentrancy: state-changing calls to fixed addresses can call back (the tests of the rules
# that a trusted callee would hide)
UNTRUSTED_FIXED = {"reentrancy_untrusted_fixed_callees": True}

ALL_TESTS = [
    Test(
        all_detectors.UninitializedFunctionPtrsConstructor,
        "uninitialized_function_ptr_constructor.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.UninitializedFunctionPtrsConstructor,
        "uninitialized_function_ptr_constructor.sol",
        "0.5.7",
    ),
    Test(
        all_detectors.UninitializedFunctionPtrsConstructor,
        "uninitialized_function_ptr_constructor.sol",
        "0.5.8",
    ),
    Test(
        all_detectors.UninitializedFunctionPtrsConstructor,
        "uninitialized_function_ptr_constructor.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.ReentrancyBenign,
        "reentrancy-benign.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.ReentrancyBenign,
        "reentrancy-benign.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.ReentrancyBenign,
        "reentrancy-benign.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.ReentrancyBenign,
        "reentrancy-benign.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.ReentrancyBenign,
        "storage_pointer_library.sol",
        "0.8.2",
    ),
    Test(
        all_detectors.ReentrancyReadBeforeWritten,
        "reentrancy-write.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.ReentrancyReadBeforeWritten,
        "reentrancy-write.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.ReentrancyReadBeforeWritten,
        "reentrancy-write.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.ReentrancyReadBeforeWritten,
        "reentrancy-write.sol",
        "0.7.6",
    ),
    Test(all_detectors.ReentrancyReadBeforeWritten, "DAO.sol", "0.4.25"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "DAO.sol", "0.4.25", options=UNTRUSTED_FIXED),
    Test(
        all_detectors.ReentrancyReadBeforeWritten,
        "comment.sol",
        "0.8.2",
    ),
    Test(
        all_detectors.ReentrancyReadBeforeWritten,
        "reentrancy_try_catch.sol",
        "0.8.15",
    ),
    Test(
        all_detectors.ReentrancyReadBeforeWritten,
        "storage_pointer_library.sol",
        "0.8.2",
        options=UNTRUSTED_FIXED,
    ),
    Test(
        all_detectors.ReentrancyReadBeforeWritten,
        "reentrancy_internal_call.sol",
        "0.8.10",
    ),
    Test(
        all_detectors.ReadOnlyReentrancy,
        "read_only_reentrancy.sol",
        "0.8.10",
    ),
    Test(
        all_detectors.TransactionOrderDependence,
        "transaction_order_dependence.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.ReentrancyNoGas,
        "reentrancy_unlimited_gas.sol",
        "0.8.10",
    ),
    Test(
        all_detectors.ReentrancyReadBeforeWritten,
        "no-reentrancy-staticcall.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.ReentrancyReadBeforeWritten,
        "no-reentrancy-staticcall.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.ReentrancyReadBeforeWritten,
        "no-reentrancy-staticcall.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.BooleanEquality,
        "boolean-constant-equality.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.BooleanEquality,
        "boolean-constant-equality.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.BooleanEquality,
        "boolean-constant-equality.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.BooleanEquality,
        "boolean-constant-equality.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.BooleanConstantMisuse,
        "boolean-constant-misuse.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.BooleanConstantMisuse,
        "boolean-constant-misuse.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.BooleanConstantMisuse,
        "boolean-constant-misuse.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.BooleanConstantMisuse,
        "boolean-constant-misuse.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.UncheckedLowLevel,
        "unchecked_lowlevel.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.UncheckedLowLevel,
        "unchecked_lowlevel.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.UncheckedLowLevel,
        "unchecked_lowlevel.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.UncheckedLowLevel,
        "unchecked_lowlevel.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.UncheckedLowLevel,
        "unread_success.sol",
        "0.8.28",
    ),
    Test(
        all_detectors.UnindexedERC20EventParameters,
        "erc20_indexed.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.UnindexedERC20EventParameters,
        "erc20_indexed.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.UnindexedERC20EventParameters,
        "erc20_indexed.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.UnindexedERC20EventParameters,
        "erc20_indexed.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.IncorrectERC20InterfaceDetection,
        "incorrect_erc20_interface.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.IncorrectERC20InterfaceDetection,
        "incorrect_erc20_interface.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.IncorrectERC20InterfaceDetection,
        "incorrect_erc20_interface.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.IncorrectERC20InterfaceDetection,
        "incorrect_erc20_interface.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.IncorrectERC721InterfaceDetection,
        "incorrect_erc721_interface.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.IncorrectERC721InterfaceDetection,
        "incorrect_erc721_interface.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.IncorrectERC721InterfaceDetection,
        "incorrect_erc721_interface.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.IncorrectERC721InterfaceDetection,
        "incorrect_erc721_interface.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.IncorrectERC721InterfaceDetection,
        "erc721_partial.sol",
        "0.8.28",
    ),
    Test(
        all_detectors.UninitializedStateVarsDetection,
        "uninitialized.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.UninitializedStateVarsDetection,
        "uninitialized.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.UninitializedStateVarsDetection,
        "uninitialized.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.UninitializedStateVarsDetection,
        "uninitialized.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.UninitializedStateVarsDetection,
        "storage_pointer_library.sol",
        "0.8.0",
    ),
    Test(Backdoor, "backdoor.sol", "0.4.25"),
    Test(Backdoor, "backdoor.sol", "0.5.16"),
    Test(Backdoor, "backdoor.sol", "0.6.11"),
    Test(Backdoor, "backdoor.sol", "0.7.6"),
    Test(all_detectors.Suicidal, "suicidal.sol", "0.4.25"),
    Test(all_detectors.Suicidal, "suicidal.sol", "0.5.16"),
    Test(all_detectors.Suicidal, "suicidal.sol", "0.6.11"),
    Test(all_detectors.Suicidal, "suicidal.sol", "0.7.6"),
    Test(all_detectors.Suicidal, "suicidal_access_control.sol", "0.8.28"),
    Test(
        all_detectors.ConstantPragma,
        "pragma.0.4.25.sol",
        "0.4.25",
        ["pragma.0.4.24.sol"],
    ),
    Test(
        all_detectors.ConstantPragma,
        "pragma.0.5.16.sol",
        "0.5.16",
        ["pragma.0.5.15.sol"],
    ),
    Test(
        all_detectors.ConstantPragma,
        "pragma.0.6.11.sol",
        "0.6.11",
        ["pragma.0.6.10.sol"],
    ),
    Test(
        all_detectors.ConstantPragma,
        "pragma.0.7.6.sol",
        "0.7.6",
        ["pragma.0.7.5.sol"],
    ),
    Test(all_detectors.IncorrectSolc, "static.sol", "0.4.25"),
    Test(all_detectors.IncorrectSolc, "static.sol", "0.5.14"),
    Test(all_detectors.IncorrectSolc, "static.sol", "0.5.16"),
    Test(all_detectors.IncorrectSolc, "dynamic_1.sol", "0.5.16"),
    Test(all_detectors.IncorrectSolc, "dynamic_2.sol", "0.5.16"),
    Test(all_detectors.IncorrectSolc, "static.sol", "0.6.10"),
    Test(all_detectors.IncorrectSolc, "static.sol", "0.6.11"),
    Test(all_detectors.IncorrectSolc, "dynamic_1.sol", "0.6.11"),
    Test(all_detectors.IncorrectSolc, "dynamic_2.sol", "0.6.11"),
    Test(all_detectors.IncorrectSolc, "static.sol", "0.7.4"),
    Test(all_detectors.IncorrectSolc, "static.sol", "0.7.6"),
    Test(all_detectors.IncorrectSolc, "dynamic_1.sol", "0.7.6"),
    Test(all_detectors.IncorrectSolc, "dynamic_2.sol", "0.7.6"),
    Test(
        all_detectors.ReentrancyEth,
        "reentrancy.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.ReentrancyEth,
        "reentrancy_indirect.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.ReentrancyEth,
        "reentrancy.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.ReentrancyEth,
        "reentrancy_indirect.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.ReentrancyEth,
        "reentrancy.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.ReentrancyEth,
        "reentrancy_indirect.sol",
        "0.6.11",
    ),
    Test(all_detectors.ReentrancyEth, "reentrancy.sol", "0.7.6"),
    Test(
        all_detectors.ReentrancyEth,
        "reentrancy_indirect.sol",
        "0.7.6",
    ),
    Test(all_detectors.ReentrancyEth, "DAO.sol", "0.4.25"),
    Test(all_detectors.ReentrancyEth, "DAO.sol", "0.4.25", options=UNTRUSTED_FIXED),
    # Test the nonReentrant filtering
    Test(all_detectors.ReentrancyEth, "reentrancy_with_non_reentrant.sol", "0.8.10"),
    # Test parse_ignore_comments
    Test(all_detectors.ReentrancyEth, "reentrancy_filtered_comments.sol", "0.8.10"),
    Test(
        all_detectors.UninitializedStorageVars,
        "uninitialized_storage_pointer.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.UninitializedStorageVars,
        "uninitialized_storage_pointer.sol",
        "0.8.19",
    ),
    Test(all_detectors.TxOrigin, "tx_origin.sol", "0.4.25"),
    Test(all_detectors.TxOrigin, "tx_origin.sol", "0.5.16"),
    Test(all_detectors.TxOrigin, "tx_origin.sol", "0.6.11"),
    Test(all_detectors.TxOrigin, "tx_origin.sol", "0.7.6"),
    Test(
        all_detectors.UnusedStateVars,
        "unused_state.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.UnusedStateVars,
        "unused_state.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.UnusedStateVars,
        "unused_state.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.UnusedStateVars,
        "unused_state.sol",
        "0.7.6",
    ),
    Test(all_detectors.LockedEther, "locked_ether.sol", "0.4.25"),
    Test(all_detectors.LockedEther, "locked_ether.sol", "0.5.16"),
    Test(all_detectors.LockedEther, "locked_ether.sol", "0.6.11"),
    Test(all_detectors.LockedEther, "locked_ether.sol", "0.7.6"),
    Test(all_detectors.LockedEther, "locked_ether_assembly.sol", "0.8.28"),
    Test(
        all_detectors.ArbitrarySendEth,
        "arbitrary_send_eth.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.ArbitrarySendEth,
        "arbitrary_send_eth.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.ArbitrarySendEth,
        "arbitrary_send_eth.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.ArbitrarySendEth,
        "arbitrary_send_eth.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.ArbitrarySendEth,
        "arbitrary_send_eth_sender_argument.sol",
        "0.8.28",
    ),
    Test(all_detectors.ArbitrarySendEth, "arbitrary_send_eth_flow.sol", "0.8.28"),
    Test(
        all_detectors.Assembly,
        "inline_assembly_contract.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.Assembly,
        "inline_assembly_library.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.Assembly,
        "inline_assembly_contract.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.Assembly,
        "inline_assembly_library.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.Assembly,
        "inline_assembly_contract.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.Assembly,
        "inline_assembly_library.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.Assembly,
        "inline_assembly_contract.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.Assembly,
        "inline_assembly_library.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.Assembly,
        "yul_functions.sol",
        "0.8.28",
    ),
    Test(
        all_detectors.LowLevelCalls,
        "low_level_calls.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.LowLevelCalls,
        "low_level_calls.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.LowLevelCalls,
        "low_level_calls.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.LowLevelCalls,
        "low_level_calls.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.CouldBeConstant,
        "const_state_variables.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.CouldBeConstant,
        "const_state_variables.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.CouldBeConstant,
        "const_state_variables.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.CouldBeConstant,
        "const_state_variables.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.CouldBeConstant,
        "const_state_variables.sol",
        "0.8.0",
    ),
    Test(
        all_detectors.CouldBeConstant,
        "unused_yul.sol",
        "0.8.0",
    ),
    Test(
        all_detectors.CouldBeConstant,
        "storage_pointer_library.sol",
        "0.8.0",
    ),
    Test(
        all_detectors.CouldBeImmutable,
        "immut_state_variables.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.CouldBeImmutable,
        "immut_state_variables.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.CouldBeImmutable,
        "immut_state_variables.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.CouldBeImmutable,
        "immut_state_variables.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.CouldBeImmutable,
        "immut_state_variables.sol",
        "0.8.0",
    ),
    Test(
        all_detectors.ExternalFunction,
        "external_function.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.ExternalFunction,
        "external_function_2.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.ExternalFunction,
        "external_function_3.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.ExternalFunction,
        "external_function_abstract.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.ExternalFunction,
        "external_function_abstract.sol",
        "0.6.8",
    ),
    Test(
        all_detectors.ExternalFunction,
        "external_function.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.ExternalFunction,
        "external_function_2.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.ExternalFunction,
        "external_function_3.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.ExternalFunction,
        "external_function.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.ExternalFunction,
        "external_function_2.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.ExternalFunction,
        "external_function_3.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.ExternalFunction,
        "external_function.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.ExternalFunction,
        "external_function_2.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.ExternalFunction,
        "external_function_3.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.NamingConvention,
        "naming_convention.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.NamingConvention,
        "naming_convention.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.NamingConvention,
        "naming_convention.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.NamingConvention,
        "naming_convention.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.NamingConvention,
        "no_warning_for_public_constants.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.NamingConvention,
        "no_warning_for_public_constants.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.NamingConvention,
        "no_warning_for_public_constants.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.NamingConvention,
        "no_warning_for_public_constants.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.NamingConvention,
        "naming_convention_yul_local.sol",
        "0.8.20",
    ),
    Test(
        all_detectors.ControlledDelegateCall,
        "controlled_delegatecall.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.ControlledDelegateCall,
        "controlled_delegatecall.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.ControlledDelegateCall,
        "controlled_delegatecall.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.ControlledDelegateCall,
        "controlled_delegatecall.sol",
        "0.7.6",
    ),
    Test(all_detectors.ControlledDelegateCall, "controlled_delegatecall_flow.sol", "0.8.28"),
    Test(
        all_detectors.UninitializedLocalVars,
        "uninitialized_local_variable.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.UninitializedLocalVars,
        "uninitialized_local_variable.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.UninitializedLocalVars,
        "uninitialized_local_variable.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.UninitializedLocalVars,
        "uninitialized_local_variable.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.UninitializedLocalVars,
        "uninitialized_local_variable_fields.sol",
        "0.8.0",
    ),
    Test(all_detectors.ConstantFunctionsAsm, "constant.sol", "0.4.25"),
    Test(
        all_detectors.ConstantFunctionsState,
        "constant.sol",
        "0.4.25",
    ),
    Test(all_detectors.ConstantFunctionsAsm, "constant.sol", "0.5.16"),
    Test(
        all_detectors.ConstantFunctionsState,
        "constant.sol",
        "0.5.16",
    ),
    Test(all_detectors.ConstantFunctionsAsm, "constant.sol", "0.6.11"),
    Test(
        all_detectors.ConstantFunctionsState,
        "constant.sol",
        "0.6.11",
    ),
    Test(all_detectors.ConstantFunctionsAsm, "constant.sol", "0.7.6"),
    Test(all_detectors.ConstantFunctionsState, "constant.sol", "0.7.6"),
    Test(
        all_detectors.UnusedReturnValues,
        "unused_return.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.UnusedReturnValues,
        "unused_return.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.UnusedReturnValues,
        "unused_return.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.UnusedReturnValues,
        "unused_return.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.UnusedReturnValues,
        "unused_return_try_catch.sol",
        "0.8.15",
    ),
    Test(
        all_detectors.UnusedReturnValues,
        "unused_return_destructuring.sol",
        "0.8.15",
    ),
    Test(
        all_detectors.UncheckedTransfer,
        "unused_return_transfers.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.ShadowingAbstractDetection,
        "shadowing_abstract.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.ShadowingAbstractDetection,
        "shadowing_abstract.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.ShadowingAbstractDetection,
        "shadowing_state_variable.sol",
        "0.7.5",
    ),
    Test(
        all_detectors.ShadowingAbstractDetection,
        "public_gap_variable.sol",
        "0.7.5",
    ),
    Test(
        all_detectors.StateShadowing,
        "shadowing_state_variable.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.StateShadowing,
        "shadowing_state_variable.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.StateShadowing,
        "shadowing_state_variable.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.StateShadowing,
        "shadowing_state_variable.sol",
        "0.7.5",
    ),
    Test(
        all_detectors.StateShadowing,
        "public_gap_variable.sol",
        "0.7.5",
    ),
    Test(
        all_detectors.StateShadowing,
        "shadowing_state_variable.sol",
        "0.7.6",
    ),
    Test(all_detectors.Timestamp, "timestamp.sol", "0.4.25"),
    Test(all_detectors.Timestamp, "timestamp.sol", "0.5.16"),
    Test(all_detectors.Timestamp, "timestamp.sol", "0.6.11"),
    Test(all_detectors.Timestamp, "timestamp.sol", "0.7.6"),
    Test(all_detectors.Timestamp, "timestamp_flow.sol", "0.8.28"),
    Test(all_detectors.MultipleCallsInLoop, "call_path.sol", "0.8.20"),
    Test(
        all_detectors.MultipleCallsInLoop,
        "multiple_calls_in_loop.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.MultipleCallsInLoop,
        "multiple_calls_in_loop.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.MultipleCallsInLoop,
        "multiple_calls_in_loop.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.MultipleCallsInLoop,
        "multiple_calls_in_loop.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.MultipleCallsInLoop,
        "call_before_and_in_loop.sol",
        "0.8.28",
    ),
    Test(
        all_detectors.BuiltinSymbolShadowing,
        "shadowing_builtin_symbols.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.BuiltinSymbolShadowing,
        "shadowing_builtin_symbols.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.LocalShadowing,
        "shadowing_local_variable.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.LocalShadowing,
        "shadowing_local_variable.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.LocalShadowing,
        "shadowing_local_variable.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.LocalShadowing,
        "shadowing_local_variable.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.RightToLeftOverride,
        "right_to_left_override.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.RightToLeftOverride,
        "right_to_left_override.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.RightToLeftOverride,
        "right_to_left_override.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.RightToLeftOverride,
        "unicode_direction_override.sol",
        "0.8.0",
    ),
    Test(
        all_detectors.RightToLeftOverride,
        "trojan_source.sol",
        "0.8.28",
    ),
    Test(all_detectors.VoidConstructor, "void-cst.sol", "0.4.25"),
    Test(all_detectors.VoidConstructor, "void-cst.sol", "0.5.16"),
    Test(all_detectors.VoidConstructor, "void-cst.sol", "0.6.11"),
    Test(all_detectors.VoidConstructor, "void-cst.sol", "0.7.6"),
    Test(
        all_detectors.UncheckedSend,
        "unchecked_send.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.UncheckedSend,
        "unchecked_send.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.UncheckedSend,
        "unchecked_send.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.UncheckedSend,
        "unchecked_send.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.ReentrancyEvent,
        "reentrancy-events.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.ReentrancyEvent,
        "reentrancy-events.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.ReentrancyEvent,
        "reentrancy-events.sol",
        "0.7.6",
    ),
    Test(all_detectors.ReentrancyEvent, "cross_function_events.sol", "0.8.28"),
    Test(
        all_detectors.ReentrancyBalance,
        "reentrancy_balance.sol",
        "0.8.10",
    ),
    Test(
        all_detectors.IncorrectStrictEquality,
        "incorrect_equality.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.IncorrectStrictEquality,
        "incorrect_equality.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.IncorrectStrictEquality,
        "incorrect_equality.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.IncorrectStrictEquality,
        "incorrect_equality.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.TooManyDigits,
        "too_many_digits.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.TooManyDigits,
        "too_many_digits.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.TooManyDigits,
        "too_many_digits.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.TooManyDigits,
        "too_many_digits.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.UnprotectedUpgradeable,
        "Buggy.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.UnprotectedUpgradeable,
        "Fixed.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.UnprotectedUpgradeable,
        "whitelisted.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.UnprotectedUpgradeable,
        "Reinitializer.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.UnprotectedUpgradeable,
        "AnyInitializer.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.UnprotectedUpgradeable,
        "BuggyCallcode.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.UnprotectedUpgradeable,
        "Buggy.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.UnprotectedUpgradeable,
        "Fixed.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.UnprotectedUpgradeable,
        "whitelisted.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.UnprotectedUpgradeable,
        "Reinitializer.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.UnprotectedUpgradeable,
        "AnyInitializer.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.UnprotectedUpgradeable,
        "UUPSOnlyProxy.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.UnprotectedUpgradeable,
        "Buggy.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.UnprotectedUpgradeable,
        "Fixed.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.UnprotectedUpgradeable,
        "whitelisted.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.UnprotectedUpgradeable,
        "Reinitializer.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.UnprotectedUpgradeable,
        "AnyInitializer.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.UnprotectedUpgradeable,
        "Buggy.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.UnprotectedUpgradeable,
        "Fixed.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.UnprotectedUpgradeable,
        "Reinitializer.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.UnprotectedUpgradeable,
        "AnyInitializer.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.UnprotectedUpgradeable,
        "whitelisted.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.UnprotectedUpgradeable,
        "Buggy.sol",
        "0.8.15",
    ),
    Test(
        all_detectors.UnprotectedUpgradeable,
        "Fixed.sol",
        "0.8.15",
    ),
    Test(
        all_detectors.UnprotectedUpgradeable,
        "whitelisted.sol",
        "0.8.15",
    ),
    Test(
        all_detectors.UnprotectedUpgradeable,
        "Reinitializer.sol",
        "0.8.15",
    ),
    Test(
        all_detectors.UnprotectedUpgradeable,
        "AnyInitializer.sol",
        "0.8.15",
    ),
    Test(
        all_detectors.ABIEncoderV2Array,
        "storage_ABIEncoderV2_array.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.ABIEncoderV2Array,
        "storage_ABIEncoderV2_array.sol",
        "0.5.10",
    ),
    Test(
        all_detectors.ABIEncoderV2Array,
        "storage_ABIEncoderV2_array.sol",
        "0.5.9",
    ),
    Test(
        all_detectors.ArrayByReference,
        "array_by_reference.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.ArrayByReference,
        "array_by_reference.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.ArrayByReference,
        "array_by_reference.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.ArrayByReference,
        "array_by_reference.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.AssertStateChange,
        "assert_state_change.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.AssertStateChange,
        "assert_state_change.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.AssertStateChange,
        "assert_state_change.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.AssertStateChange,
        "assert_state_change.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.ArrayLengthAssignment,
        "array_length_assignment.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.ArrayLengthAssignment,
        "array_length_assignment.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.CostlyOperationsInLoop,
        "multiple_costly_operations_in_loop.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.CostlyOperationsInLoop,
        "multiple_costly_operations_in_loop.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.CostlyOperationsInLoop,
        "multiple_costly_operations_in_loop.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.CostlyOperationsInLoop,
        "multiple_costly_operations_in_loop.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.CostlyOperationsInLoop,
        "loop_in_helper.sol",
        "0.8.28",
    ),
    Test(
        all_detectors.FunctionInitializedState,
        "function_init_state_variables.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.FunctionInitializedState,
        "function_init_state_variables.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.FunctionInitializedState,
        "function_init_state_variables.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.FunctionInitializedState,
        "function_init_state_variables.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.MappingDeletionDetection,
        "MappingDeletion.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.MappingDeletionDetection,
        "MappingDeletion.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.MappingDeletionDetection,
        "MappingDeletion.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.MappingDeletionDetection,
        "MappingDeletion.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.PublicMappingNested,
        "public_mappings_nested.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.RedundantStatements,
        "redundant_statements.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.RedundantStatements,
        "redundant_statements.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.RedundantStatements,
        "redundant_statements.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.RedundantStatements,
        "redundant_statements.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.ReusedBaseConstructor,
        "reused_base_constructor.sol",
        "0.4.21",
    ),
    Test(
        all_detectors.ReusedBaseConstructor,
        "reused_base_constructor.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.StorageSignedIntegerArray,
        "storage_signed_integer_array.sol",
        "0.5.9",
    ),
    Test(
        all_detectors.StorageSignedIntegerArray,
        "storage_signed_integer_array.sol",
        "0.5.10",
    ),
    Test(
        all_detectors.StorageSignedIntegerArray,
        "storage_signed_integer_array.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.UnimplementedFunctionDetection,
        "unimplemented.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.UnimplementedFunctionDetection,
        "unimplemented.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.UnimplementedFunctionDetection,
        "unimplemented.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.UnimplementedFunctionDetection,
        "unimplemented.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.UnimplementedFunctionDetection,
        "unimplemented_interfaces.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.UnimplementedFunctionDetection,
        "unimplemented_interfaces.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.UnimplementedFunctionDetection,
        "unimplemented_interfaces.sol",
        "0.7.6",
    ),
    Test(all_detectors.BadPRNG, "bad_prng.sol", "0.4.25"),
    Test(all_detectors.BadPRNG, "bad_prng.sol", "0.5.16"),
    Test(all_detectors.BadPRNG, "bad_prng.sol", "0.6.11"),
    Test(all_detectors.BadPRNG, "bad_prng.sol", "0.7.6"),
    Test(
        all_detectors.MissingEventsAccessControl,
        "missing_events_access_control.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.MissingEventsAccessControl,
        "missing_events_access_control.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.MissingEventsAccessControl,
        "missing_events_access_control.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.MissingEventsAccessControl,
        "missing_events_access_control.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.MissingEventsArithmetic,
        "missing_events_arithmetic.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.MissingEventsArithmetic,
        "missing_events_arithmetic.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.MissingEventsArithmetic,
        "missing_events_arithmetic.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.MissingEventsArithmetic,
        "missing_events_arithmetic.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.ModifierDefaultDetection,
        "modifier_default.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.ModifierDefaultDetection,
        "modifier_default.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.ModifierDefaultDetection,
        "modifier_default.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.ModifierDefaultDetection,
        "modifier_default.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.ModifierDefaultDetection,
        "modifier_revert_variants.sol",
        "0.8.20",
    ),
    Test(
        all_detectors.IncorrectUnaryExpressionDetection,
        "invalid_unary_expression.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.MissingZeroAddressValidation,
        "missing_zero_address_validation.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.MissingZeroAddressValidation,
        "missing_zero_address_validation.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.MissingZeroAddressValidation,
        "missing_zero_address_validation.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.MissingZeroAddressValidation,
        "missing_zero_address_validation.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.MissingZeroAddressValidation,
        "missing_zero_address_validation.sol",
        "0.8.0",
    ),
    Test(
        all_detectors.MissingZeroAddressValidation,
        "base_constructor.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.MissingZeroAddressValidation,
        "zero_check_sinks.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.MissingZeroAddressValidation,
        "zero_check_sinks.sol",
        "0.8.0",
    ),
    Test(
        all_detectors.PredeclarationUsageLocal,
        "predeclaration_usage_local.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.DeadCode,
        "dead-code.sol",
        "0.8.0",
    ),
    Test(
        all_detectors.DeadCode,
        "dead-code-library.sol",
        "0.8.0",
    ),
    Test(
        all_detectors.DeadCode,
        "function_values.sol",
        "0.8.0",
    ),
    Test(
        all_detectors.WriteAfterWrite,
        "write-after-write.sol",
        "0.8.0",
    ),
    Test(
        all_detectors.ShiftParameterMixup,
        "shift_parameter_mixup.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.ShiftParameterMixup,
        "shift_parameter_mixup.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.ShiftParameterMixup,
        "shift_parameter_mixup.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.ShiftParameterMixup,
        "shift_parameter_mixup.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.ShiftParameterMixup,
        "shift_yul_operands.sol",
        "0.8.28",
    ),
    Test(
        all_detectors.MissingInheritance,
        "unimplemented_interface.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.MissingInheritance,
        "unimplemented_interface.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.MissingInheritance,
        "unimplemented_interface.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.MissingInheritance,
        "unimplemented_interface.sol",
        "0.7.6",
    ),
    # Does not work on the CI. Most likely because of solc 0.4.2?
    # Test(
    #     all_detectors.EnumConversion,
    #     "enum_conversion.sol",
    #     "0.4.2",
    # ),
    Test(
        all_detectors.MultipleConstructorSchemes,
        "multiple_constructor_schemes.sol",
        "0.4.22",
    ),
    Test(
        all_detectors.DeprecatedStandards,
        "deprecated_calls.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.DivideBeforeMultiply,
        "divide_before_multiply.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.DivideBeforeMultiply,
        "divide_before_multiply.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.DivideBeforeMultiply,
        "divide_before_multiply.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.DivideBeforeMultiply,
        "divide_before_multiply.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.DivideBeforeMultiply,
        "divide_before_multiply_reassignment.sol",
        "0.8.20",
    ),
    Test(
        all_detectors.TypeBasedTautology,
        "type_based_tautology.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.TypeBasedTautology,
        "type_based_tautology.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.TypeBasedTautology,
        "type_based_tautology.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.TypeBasedTautology,
        "type_based_tautology.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.MsgValueInLoop,
        "msg_value_loop.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.MsgValueInLoop,
        "msg_value_loop.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.MsgValueInLoop,
        "msg_value_loop.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.MsgValueInLoop,
        "msg_value_loop.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.MsgValueInLoop,
        "msg_value_loop.sol",
        "0.8.0",
    ),
    Test(
        all_detectors.MsgValueInNonPayable,
        "msg_value_in_nonpayable.sol",
        "0.8.0",
    ),
    Test(
        all_detectors.DelegatecallInLoop,
        "delegatecall_loop.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.DelegatecallInLoop,
        "delegatecall_loop.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.DelegatecallInLoop,
        "delegatecall_loop.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.DelegatecallInLoop,
        "delegatecall_loop.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.DelegatecallInLoop,
        "delegatecall_loop.sol",
        "0.8.0",
    ),
    Test(
        all_detectors.ProtectedVariables,
        "comment.sol",
        "0.8.2",
    ),
    Test(
        all_detectors.ArbitrarySendErc20NoPermit,
        "arbitrary_send_erc20.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.ArbitrarySendErc20NoPermit,
        "arbitrary_send_erc20.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.ArbitrarySendErc20NoPermit,
        "arbitrary_send_erc20.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.ArbitrarySendErc20NoPermit,
        "arbitrary_send_erc20.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.ArbitrarySendErc20NoPermit,
        "arbitrary_send_erc20.sol",
        "0.8.0",
    ),
    Test(
        all_detectors.ArbitrarySendErc20NoPermit,
        "arbitrary_send_erc20_inheritance.sol",
        "0.8.0",
    ),
    Test(
        all_detectors.ArbitrarySendErc20Permit,
        "arbitrary_send_erc20_permit.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.ArbitrarySendErc20Permit,
        "arbitrary_send_erc20_permit.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.ArbitrarySendErc20Permit,
        "arbitrary_send_erc20_permit.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.ArbitrarySendErc20Permit,
        "arbitrary_send_erc20_permit.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.ArbitrarySendErc20Permit,
        "arbitrary_send_erc20_permit.sol",
        "0.8.0",
    ),
    Test(
        all_detectors.DomainSeparatorCollision,
        "permit_domain_collision.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.DomainSeparatorCollision,
        "permit_domain_collision.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.DomainSeparatorCollision,
        "permit_domain_collision.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.DomainSeparatorCollision,
        "permit_domain_collision.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.DomainSeparatorCollision,
        "permit_domain_collision.sol",
        "0.8.0",
    ),
    Test(
        all_detectors.DomainSeparatorCollision,
        "permit_domain_wrong_return_type.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.DomainSeparatorCollision,
        "permit_domain_wrong_return_type.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.DomainSeparatorCollision,
        "permit_domain_wrong_return_type.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.DomainSeparatorCollision,
        "permit_domain_wrong_return_type.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.DomainSeparatorCollision,
        "permit_domain_wrong_return_type.sol",
        "0.8.0",
    ),
    Test(
        all_detectors.DomainSeparatorCollision,
        "permit_domain_state_var_collision.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.DomainSeparatorCollision,
        "permit_domain_state_var_collision.sol",
        "0.5.16",
    ),
    Test(
        all_detectors.DomainSeparatorCollision,
        "permit_domain_state_var_collision.sol",
        "0.6.11",
    ),
    Test(
        all_detectors.DomainSeparatorCollision,
        "permit_domain_state_var_collision.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.DomainSeparatorCollision,
        "permit_domain_state_var_collision.sol",
        "0.8.0",
    ),
    Test(
        all_detectors.VarReadUsingThis,
        "var_read_using_this.sol",
        "0.4.25",
    ),
    Test(
        all_detectors.VarReadUsingThis,
        "var_read_using_this.sol",
        "0.5.16",
    ),
    Test(all_detectors.VarReadUsingThis, "var_read_using_this.sol", "0.6.11"),
    Test(
        all_detectors.VarReadUsingThis,
        "var_read_using_this.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.VarReadUsingThis,
        "var_read_using_this.sol",
        "0.8.15",
    ),
    Test(
        all_detectors.CyclomaticComplexity,
        "HighCyclomaticComplexity.sol",
        "0.8.16",
    ),
    Test(
        all_detectors.CyclomaticComplexity,
        "LowCyclomaticComplexity.sol",
        "0.8.16",
    ),
    Test(
        all_detectors.CacheArrayLength,
        "CacheArrayLength.sol",
        "0.8.17",
    ),
    Test(
        all_detectors.CacheArrayLength,
        "storage_alias.sol",
        "0.8.17",
    ),
    Test(
        all_detectors.IncorrectUsingFor,
        "IncorrectUsingForTopLevel.sol",
        "0.8.17",
    ),
    Test(
        all_detectors.EncodePackedCollision,
        "encode_packed_collision.sol",
        "0.7.6",
    ),
    Test(all_detectors.EcrecoverMalleable, "malleable.sol", "0.8.20"),
    Test(all_detectors.EcrecoverMalleable, "malleable.sol", "0.4.25"),
    Test(
        all_detectors.Ecrecover,
        "ecrecover.sol",
        "0.8.0",
    ),
    Test(
        all_detectors.Ecrecover,
        "ecrecover_interprocedural.sol",
        "0.8.0",
    ),
    Test(
        all_detectors.IncorrectReturn,
        "incorrect_return.sol",
        "0.8.10",
    ),
    Test(
        all_detectors.ReturnInsteadOfLeave,
        "incorrect_return.sol",
        "0.8.10",
    ),
    Test(
        all_detectors.IncorrectOperatorExponentiation,
        "incorrect_exp.sol",
        "0.7.6",
    ),
    Test(
        all_detectors.IncorrectOperatorExponentiation,
        "incorrect_exp_yul.sol",
        "0.8.28",
    ),
    Test(
        all_detectors.TautologicalCompare,
        "compare.sol",
        "0.8.20",
    ),
    Test(
        all_detectors.ReturnBomb,
        "return_bomb.sol",
        "0.8.20",
    ),
    Test(
        all_detectors.OutOfOrderRetryable,
        "out_of_order_retryable.sol",
        "0.8.20",
    ),
    Test(
        all_detectors.GelatoUnprotectedRandomness,
        "gelato_unprotected_randomness.sol",
        "0.8.20",
    ),
    Test(
        all_detectors.ChronicleUncheckedPrice,
        "chronicle_unchecked_price.sol",
        "0.8.20",
    ),
    Test(
        all_detectors.PythUncheckedConfidence,
        "pyth_unchecked_confidence.sol",
        "0.8.20",
    ),
    Test(
        all_detectors.PythUncheckedPublishTime,
        "pyth_unchecked_publishtime.sol",
        "0.8.20",
    ),
    Test(
        all_detectors.ChainlinkFeedRegistry,
        "chainlink_feed_registry.sol",
        "0.8.20",
    ),
    Test(
        all_detectors.PythDeprecatedFunctions,
        "pyth_deprecated_functions.sol",
        "0.8.20",
    ),
    Test(
        all_detectors.OptimismDeprecation,
        "optimism_deprecation.sol",
        "0.8.20",
    ),
    Test(
        all_detectors.UnindexedEventAddress,
        "unindexed_event_address.sol",
        "0.8.22",
    ),
    Test(
        all_detectors.UnusedImport,
        "ConstantContractLevelUsedInContractTest.sol",
        "0.8.16",
    ),
    Test(
        all_detectors.UnusedImport,
        "NamedImportUnusedTest.sol",
        "0.8.16",
    ),
    Test(
        all_detectors.UnusedImport,
        "AggregatorTest.sol",
        "0.8.16",
    ),
    Test(
        all_detectors.UnusedImport,
        "InheritdocTest.sol",
        "0.8.16",
    ),
    Test(
        all_detectors.UnusedImport,
        "ConstantContractLevelUsedTopLevelTest.sol",
        "0.8.16",
    ),
    Test(
        all_detectors.UnusedImport,
        "ConstantTopLevelUsedInContractTest.sol",
        "0.8.16",
    ),
    Test(
        all_detectors.UnusedImport,
        "ConstantTopLevelUsedTopLevelTest.sol",
        "0.8.16",
    ),
    Test(
        all_detectors.UnusedImport,
        "ContractUsedInContractTest1.sol",
        "0.8.16",
    ),
    Test(
        all_detectors.UnusedImport,
        "ContractUsedInContractTest2.sol",
        "0.8.16",
    ),
    Test(
        all_detectors.UnusedImport,
        "ContractUsedTopLevelTest.sol",
        "0.8.16",
    ),
    Test(
        all_detectors.UnusedImport,
        "CustomErrorTopLevelUsedInContractTest.sol",
        "0.8.16",
    ),
    Test(
        all_detectors.UnusedImport,
        "CustomEventContractLevelUsedInContractTest.sol",
        "0.8.16",
    ),
    Test(
        all_detectors.UnusedImport,
        "CustomEventContractLevelUsedTopLevelTest.sol",
        "0.8.16",
    ),
    Test(
        all_detectors.UnusedImport,
        "CustomTypeContractLevelUsedInContractTest1.sol",
        "0.8.16",
    ),
    Test(
        all_detectors.UnusedImport,
        "CustomTypeContractLevelUsedInContractTest2.sol",
        "0.8.16",
    ),
    Test(
        all_detectors.UnusedImport,
        "CustomTypeContractLevelUsedInContractTest3.sol",
        "0.8.16",
    ),
    Test(
        all_detectors.UnusedImport,
        "CustomTypeContractLevelUsedInContractTest4.sol",
        "0.8.16",
    ),
    Test(
        all_detectors.UnusedImport,
        "CustomTypeContractLevelUsedTopLevelTest1.sol",
        "0.8.16",
    ),
    Test(
        all_detectors.UnusedImport,
        "CustomTypeContractLevelUsedTopLevelTest2.sol",
        "0.8.16",
    ),
    Test(
        all_detectors.UnusedImport,
        "CustomTypeTopLevelUsedInContractTest1.sol",
        "0.8.16",
    ),
    Test(
        all_detectors.UnusedImport,
        "CustomTypeTopLevelUsedInContractTest2.sol",
        "0.8.16",
    ),
    Test(
        all_detectors.UnusedImport,
        "CustomTypeTopLevelUsedInContractTest3.sol",
        "0.8.16",
    ),
    Test(
        all_detectors.UnusedImport,
        "CustomTypeTopLevelUsedInContractTest4.sol",
        "0.8.16",
    ),
    Test(
        all_detectors.UnusedImport,
        "CustomTypeTopLevelUsedTopLevelTest1.sol",
        "0.8.16",
    ),
    Test(
        all_detectors.UnusedImport,
        "CustomTypeTopLevelUsedTopLevelTest2.sol",
        "0.8.16",
    ),
    Test(
        all_detectors.UnusedImport,
        "EnumContractLevelUsedInContractTest.sol",
        "0.8.16",
    ),
    Test(
        all_detectors.UnusedImport,
        "EnumContractLevelUsedTopLevelTest.sol",
        "0.8.16",
    ),
    Test(
        all_detectors.UnusedImport,
        "EnumTopLevelUsedInContractTest.sol",
        "0.8.16",
    ),
    Test(
        all_detectors.UnusedImport,
        "EnumTopLevelUsedTopLevelTest.sol",
        "0.8.16",
    ),
    Test(
        all_detectors.UnusedImport,
        "FunctionContractLevelUsedInContractTest.sol",
        "0.8.16",
    ),
    Test(
        all_detectors.UnusedImport,
        "FunctionContractLevelUsedTopLevelTest.sol",
        "0.8.16",
    ),
    Test(
        all_detectors.UnusedImport,
        "FunctionTopLevelUsedInContractTest.sol",
        "0.8.16",
    ),
    Test(
        all_detectors.UnusedImport,
        "FunctionTopLevelUsedTopLevelTest.sol",
        "0.8.16",
    ),
    Test(
        all_detectors.UnusedImport,
        "LibraryUsedInContractTest.sol",
        "0.8.16",
    ),
    Test(
        all_detectors.UnusedImport,
        "LibraryUsedTopLevelTest.sol",
        "0.8.16",
    ),
    Test(
        all_detectors.UnusedImport,
        "StructContractLevelUsedInContractTest.sol",
        "0.8.16",
    ),
    Test(
        all_detectors.UnusedImport,
        "StructContractLevelUsedTopLevelTest.sol",
        "0.8.16",
    ),
    Test(
        all_detectors.UnusedImport,
        "StructTopLevelUsedInContractTest.sol",
        "0.8.16",
    ),
    Test(
        all_detectors.UnusedImport,
        "StructTopLevelUsedTopLevelTest.sol",
        "0.8.16",
    ),
    Test(
        all_detectors.UnusedImport,
        "C.sol",
        "0.8.16",
    ),
    Test(all_detectors.EvaluationOrder, "evaluation_order.sol", "0.4.25"),
    Test(all_detectors.EvaluationOrder, "evaluation_order.sol", "0.8.0"),
    # Regressions of issues fixed by the overhaul, named in each program
    Test(all_detectors.UnusedStateVars, "calldata_slice_bounds.sol", "0.8.28"),
    Test(all_detectors.BadPRNG, "modulo_without_block_values.sol", "0.5.16"),
    Test(all_detectors.UnusedReturnValues, "returned_tuple.sol", "0.8.15"),
    Test(all_detectors.DivideBeforeMultiply, "exclusive_branches.sol", "0.8.20"),
    Test(all_detectors.IncorrectStrictEquality, "enum_comparisons.sol", "0.7.6"),
    Test(all_detectors.DeadCode, "library_function_pointers.sol", "0.8.0"),
    Test(all_detectors.ReentrancyBenign, "modifier_call_placement.sol", "0.8.2"),
    Test(all_detectors.ReentrancyEth, "non_reentrant_modifier.sol", "0.8.10"),
    Test(all_detectors.MissingZeroAddressValidation, "checked_in_base_constructor.sol", "0.7.6"),
    Test(all_detectors.UninitializedLocalVars, "tuple_declarations_in_branches.sol", "0.8.0"),
    Test(all_detectors.ReentrancyEth, "create_based.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "create_based.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "create_based.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "create_based.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "create_based_safe.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "create_based_safe.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "create_based_safe.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "create_based_safe.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "delegatecall_untrusted.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "delegatecall_untrusted.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "delegatecall_untrusted.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "delegatecall_untrusted.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "gas_limited_calls.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "gas_limited_calls.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "gas_limited_calls.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "gas_limited_calls.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "guard_lock_not_checked.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "guard_lock_not_checked.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "guard_lock_not_checked.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "guard_lock_not_checked.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "guard_lock_set_late.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "guard_lock_set_late.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "guard_lock_set_late.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "guard_lock_set_late.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "guard_misleading_name.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "guard_misleading_name.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "guard_misleading_name.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "guard_misleading_name.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "guard_openzeppelin_v2_counter.sol", "0.5.17"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "guard_openzeppelin_v2_counter.sol", "0.5.17"),
    Test(all_detectors.ReadOnlyReentrancy, "guard_openzeppelin_v2_counter.sol", "0.5.17"),
    Test(all_detectors.TransactionOrderDependence, "guard_openzeppelin_v2_counter.sol", "0.5.17"),
    Test(all_detectors.ReentrancyEth, "guard_openzeppelin_v4.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "guard_openzeppelin_v4.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "guard_openzeppelin_v4.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "guard_openzeppelin_v4.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "guard_openzeppelin_v5.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "guard_openzeppelin_v5.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "guard_openzeppelin_v5.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "guard_openzeppelin_v5.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "guard_solady.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "guard_solady.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "guard_solady.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "guard_solady.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "guard_transient_bool.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "guard_transient_bool.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "guard_transient_bool.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "guard_transient_bool.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "guard_transient_openzeppelin.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "guard_transient_openzeppelin.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "guard_transient_openzeppelin.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "guard_transient_openzeppelin.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "internal_call_order.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "internal_call_order.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "internal_call_order.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "internal_call_order.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "issue_1062_library_view.sol", "0.6.12"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "issue_1062_library_view.sol", "0.6.12"),
    Test(all_detectors.ReadOnlyReentrancy, "issue_1062_library_view.sol", "0.6.12"),
    Test(all_detectors.TransactionOrderDependence, "issue_1062_library_view.sol", "0.6.12"),
    Test(all_detectors.ReentrancyEth, "issue_126_view_call.sol", "0.5.17"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "issue_126_view_call.sol", "0.5.17"),
    Test(all_detectors.ReadOnlyReentrancy, "issue_126_view_call.sol", "0.5.17"),
    Test(all_detectors.TransactionOrderDependence, "issue_126_view_call.sol", "0.5.17"),
    Test(all_detectors.ReentrancyEth, "issue_127_self_call.sol", "0.5.17"),
    Test(
        all_detectors.ReentrancyReadBeforeWritten,
        "issue_127_self_call.sol",
        "0.5.17",
        options=UNTRUSTED_FIXED,
    ),
    Test(all_detectors.ReadOnlyReentrancy, "issue_127_self_call.sol", "0.5.17"),
    Test(all_detectors.TransactionOrderDependence, "issue_127_self_call.sol", "0.5.17"),
    Test(all_detectors.ReentrancyEth, "issue_1714_no_update.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "issue_1714_no_update.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "issue_1714_no_update.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "issue_1714_no_update.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "issue_1807_privileged_caller.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "issue_1807_privileged_caller.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "issue_1807_privileged_caller.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "issue_1807_privileged_caller.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "issue_2544_internal_call.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "issue_2544_internal_call.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "issue_2544_internal_call.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "issue_2544_internal_call.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "issue_2544_internal_send.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "issue_2544_internal_send.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "issue_2544_internal_send.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "issue_2544_internal_send.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "issue_2618_mutex.sol", "0.7.6"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "issue_2618_mutex.sol", "0.7.6"),
    Test(all_detectors.ReadOnlyReentrancy, "issue_2618_mutex.sol", "0.7.6"),
    Test(all_detectors.TransactionOrderDependence, "issue_2618_mutex.sol", "0.7.6"),
    Test(all_detectors.ReentrancyEth, "issue_863_checked_arithmetic.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "issue_863_checked_arithmetic.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "issue_863_checked_arithmetic.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "issue_863_checked_arithmetic.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "issue_863_partial_guard.sol", "0.7.6"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "issue_863_partial_guard.sol", "0.7.6"),
    Test(all_detectors.ReadOnlyReentrancy, "issue_863_partial_guard.sol", "0.7.6"),
    Test(all_detectors.TransactionOrderDependence, "issue_863_partial_guard.sol", "0.7.6"),
    Test(all_detectors.ReentrancyEth, "issue_863_unchecked.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "issue_863_unchecked.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "issue_863_unchecked.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "issue_863_unchecked.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "issue_887_constructor.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "issue_887_constructor.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "issue_887_constructor.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "issue_887_constructor.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "issue_934_cross_contract_state.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "issue_934_cross_contract_state.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "issue_934_cross_contract_state.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "issue_934_cross_contract_state.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "issue_940_loop_mint.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "issue_940_loop_mint.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "issue_940_loop_mint.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "issue_940_loop_mint.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "library_external_call.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "library_external_call.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "library_external_call.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "library_external_call.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "library_internal_call.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "library_internal_call.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "library_internal_call.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "library_internal_call.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "library_storage_pointer.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "library_storage_pointer.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "library_storage_pointer.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "library_storage_pointer.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "read_only_guarded_view.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "read_only_guarded_view.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "read_only_guarded_view.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "read_only_guarded_view.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "read_only_pool.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "read_only_pool.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "read_only_pool.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "read_only_pool.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "sailfish_benign_write.sol", "0.4.24"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "sailfish_benign_write.sol", "0.4.24"),
    Test(all_detectors.ReadOnlyReentrancy, "sailfish_benign_write.sol", "0.4.24"),
    Test(all_detectors.TransactionOrderDependence, "sailfish_benign_write.sol", "0.4.24"),
    Test(all_detectors.ReentrancyEth, "sailfish_cross_function.sol", "0.4.24"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "sailfish_cross_function.sol", "0.4.24"),
    Test(all_detectors.ReadOnlyReentrancy, "sailfish_cross_function.sol", "0.4.24"),
    Test(all_detectors.TransactionOrderDependence, "sailfish_cross_function.sol", "0.4.24"),
    Test(all_detectors.ReentrancyEth, "sailfish_cross_function_chained.sol", "0.4.24"),
    Test(
        all_detectors.ReentrancyReadBeforeWritten, "sailfish_cross_function_chained.sol", "0.4.24"
    ),
    Test(
        all_detectors.IncorrectStrictEquality,
        "view_callees.sol",
        "0.8.28",
    ),
    Test(
        all_detectors.IncorrectStrictEquality,
        "unset_sentinel.sol",
        "0.8.28",
    ),
    Test(all_detectors.ReadOnlyReentrancy, "sailfish_cross_function_chained.sol", "0.4.24"),
    Test(all_detectors.TransactionOrderDependence, "sailfish_cross_function_chained.sol", "0.4.24"),
    Test(all_detectors.ReentrancyEth, "sailfish_cross_function_guarded_by_state.sol", "0.4.24"),
    Test(
        all_detectors.ReentrancyReadBeforeWritten,
        "sailfish_cross_function_guarded_by_state.sol",
        "0.4.24",
    ),
    Test(
        all_detectors.ReadOnlyReentrancy, "sailfish_cross_function_guarded_by_state.sol", "0.4.24"
    ),
    Test(
        all_detectors.TransactionOrderDependence,
        "sailfish_cross_function_guarded_by_state.sol",
        "0.4.24",
    ),
    Test(all_detectors.ReentrancyEth, "sailfish_destructive_write.sol", "0.5.17"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "sailfish_destructive_write.sol", "0.5.17"),
    Test(all_detectors.ReadOnlyReentrancy, "sailfish_destructive_write.sol", "0.5.17"),
    Test(all_detectors.TransactionOrderDependence, "sailfish_destructive_write.sol", "0.5.17"),
    Test(all_detectors.ReentrancyEth, "sailfish_loop.sol", "0.5.17"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "sailfish_loop.sol", "0.5.17"),
    Test(all_detectors.ReadOnlyReentrancy, "sailfish_loop.sol", "0.5.17"),
    Test(all_detectors.TransactionOrderDependence, "sailfish_loop.sol", "0.5.17"),
    Test(all_detectors.ReentrancyEth, "sailfish_mutex.sol", "0.4.24"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "sailfish_mutex.sol", "0.4.24"),
    Test(all_detectors.ReadOnlyReentrancy, "sailfish_mutex.sol", "0.4.24"),
    Test(all_detectors.TransactionOrderDependence, "sailfish_mutex.sol", "0.4.24"),
    Test(all_detectors.ReentrancyEth, "sailfish_not_tod_no_ether.sol", "0.5.17"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "sailfish_not_tod_no_ether.sol", "0.5.17"),
    Test(all_detectors.ReadOnlyReentrancy, "sailfish_not_tod_no_ether.sol", "0.5.17"),
    Test(all_detectors.TransactionOrderDependence, "sailfish_not_tod_no_ether.sol", "0.5.17"),
    Test(all_detectors.ReentrancyEth, "sailfish_not_tod_token.sol", "0.5.17"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "sailfish_not_tod_token.sol", "0.5.17"),
    Test(all_detectors.ReadOnlyReentrancy, "sailfish_not_tod_token.sol", "0.5.17"),
    Test(all_detectors.TransactionOrderDependence, "sailfish_not_tod_token.sol", "0.5.17"),
    Test(all_detectors.ReentrancyEth, "sailfish_same_function.sol", "0.4.24"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "sailfish_same_function.sol", "0.4.24"),
    Test(all_detectors.ReadOnlyReentrancy, "sailfish_same_function.sol", "0.4.24"),
    Test(all_detectors.TransactionOrderDependence, "sailfish_same_function.sol", "0.4.24"),
    Test(all_detectors.ReentrancyEth, "sailfish_same_function_safe.sol", "0.4.24"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "sailfish_same_function_safe.sol", "0.4.24"),
    Test(all_detectors.ReadOnlyReentrancy, "sailfish_same_function_safe.sol", "0.4.24"),
    Test(all_detectors.TransactionOrderDependence, "sailfish_same_function_safe.sol", "0.4.24"),
    Test(all_detectors.ReentrancyEth, "sailfish_tod_amount.sol", "0.5.17"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "sailfish_tod_amount.sol", "0.5.17"),
    Test(all_detectors.ReadOnlyReentrancy, "sailfish_tod_amount.sol", "0.5.17"),
    Test(all_detectors.TransactionOrderDependence, "sailfish_tod_amount.sol", "0.5.17"),
    Test(all_detectors.ReentrancyEth, "sailfish_tod_receiver.sol", "0.5.17"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "sailfish_tod_receiver.sol", "0.5.17"),
    Test(all_detectors.ReadOnlyReentrancy, "sailfish_tod_receiver.sol", "0.5.17"),
    Test(all_detectors.TransactionOrderDependence, "sailfish_tod_receiver.sol", "0.5.17"),
    Test(all_detectors.ReentrancyEth, "sailfish_tod_transfer.sol", "0.5.17"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "sailfish_tod_transfer.sol", "0.5.17"),
    Test(all_detectors.ReadOnlyReentrancy, "sailfish_tod_transfer.sol", "0.5.17"),
    Test(all_detectors.TransactionOrderDependence, "sailfish_tod_transfer.sol", "0.5.17"),
    Test(all_detectors.ReentrancyEth, "sailfish_token_callback.sol", "0.6.12"),
    Test(
        all_detectors.ReentrancyReadBeforeWritten,
        "sailfish_token_callback.sol",
        "0.6.12",
        options=UNTRUSTED_FIXED,
    ),
    Test(all_detectors.ReadOnlyReentrancy, "sailfish_token_callback.sol", "0.6.12"),
    Test(all_detectors.TransactionOrderDependence, "sailfish_token_callback.sol", "0.6.12"),
    Test(all_detectors.ReentrancyEth, "storage_constant_keys.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "storage_constant_keys.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "storage_constant_keys.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "storage_constant_keys.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "storage_fields.sol", "0.8.28"),
    Test(
        all_detectors.ReentrancyReadBeforeWritten,
        "storage_fields.sol",
        "0.8.28",
        options=UNTRUSTED_FIXED,
    ),
    Test(all_detectors.ReadOnlyReentrancy, "storage_fields.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "storage_fields.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "tod_owner_only.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "tod_owner_only.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "tod_owner_only.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "tod_owner_only.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "try_catch.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "try_catch.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "try_catch.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "try_catch.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "guard_unguarded_function.sol", "0.8.28"),
    Test(
        all_detectors.ReentrancyReadBeforeWritten,
        "guard_unguarded_function.sol",
        "0.8.28",
        options=UNTRUSTED_FIXED,
    ),
    Test(all_detectors.ReadOnlyReentrancy, "guard_unguarded_function.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "guard_unguarded_function.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "namespaced_keccak_slots.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "sailfish_cream_hook.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "sailfish_cream_hook.sol", "0.8.28", options=UNTRUSTED_FIXED),
    Test(all_detectors.ReentrancyReadBeforeWritten, "sailfish_cream_hook.sol", "0.8.28"),
    Test(
        all_detectors.ReentrancyReadBeforeWritten,
        "sailfish_cream_hook.sol",
        "0.8.28",
        options=UNTRUSTED_FIXED,
    ),
    Test(all_detectors.ReadOnlyReentrancy, "sailfish_cream_hook.sol", "0.8.28"),
    Test(
        all_detectors.ReadOnlyReentrancy,
        "sailfish_cream_hook.sol",
        "0.8.28",
        options=UNTRUSTED_FIXED,
    ),
    Test(all_detectors.TransactionOrderDependence, "sailfish_cream_hook.sol", "0.8.28"),
    Test(
        all_detectors.TransactionOrderDependence,
        "sailfish_cream_hook.sol",
        "0.8.28",
        options=UNTRUSTED_FIXED,
    ),
    Test(all_detectors.ReentrancyEth, "sailfish_false_positive_classes.sol", "0.8.28"),
    Test(
        all_detectors.ReentrancyReadBeforeWritten, "sailfish_false_positive_classes.sol", "0.8.28"
    ),
    Test(all_detectors.ReadOnlyReentrancy, "sailfish_false_positive_classes.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "sailfish_false_positive_classes.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "sailfish_fig13_fee_recipient.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "sailfish_fig13_fee_recipient.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "sailfish_fig13_fee_recipient.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "sailfish_fig13_fee_recipient.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "sailfish_fig14_self_delegatecall.sol", "0.8.28"),
    Test(
        all_detectors.ReentrancyReadBeforeWritten, "sailfish_fig14_self_delegatecall.sol", "0.8.28"
    ),
    Test(all_detectors.ReadOnlyReentrancy, "sailfish_fig14_self_delegatecall.sol", "0.8.28"),
    Test(
        all_detectors.TransactionOrderDependence, "sailfish_fig14_self_delegatecall.sol", "0.8.28"
    ),
    Test(all_detectors.ReentrancyEth, "sailfish_fig15_bet.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "sailfish_fig15_bet.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "sailfish_fig15_bet.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "sailfish_fig15_bet.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "sailfish_fig16_nonreentrant.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "sailfish_fig16_nonreentrant.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "sailfish_fig16_nonreentrant.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "sailfish_fig16_nonreentrant.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "sailfish_fig17_owner_target.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "sailfish_fig17_owner_target.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "sailfish_fig17_owner_target.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "sailfish_fig17_owner_target.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "sailfish_fig18_owner_withdraw.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "sailfish_fig18_owner_withdraw.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "sailfish_fig18_owner_withdraw.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "sailfish_fig18_owner_withdraw.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "sailfish_housing_tracker.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "sailfish_housing_tracker.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "sailfish_housing_tracker.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "sailfish_housing_tracker.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "sailfish_tod_prices.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "sailfish_tod_prices.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "sailfish_tod_prices.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "sailfish_tod_prices.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "owner_set_view_target.sol", "0.4.24"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "owner_set_view_target.sol", "0.4.24"),
    Test(all_detectors.ReadOnlyReentrancy, "owner_set_view_target.sol", "0.4.24"),
    Test(all_detectors.TransactionOrderDependence, "owner_set_view_target.sol", "0.4.24"),
    Test(all_detectors.ReentrancyBenign, "benign_locked.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "created_instance_calls.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "created_instance_calls.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "created_instance_calls.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "created_instance_calls.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "bitmask_lock.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "bitmask_lock.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "bitmask_lock.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "bitmask_lock.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "created_instances_in_arrays.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "created_instances_in_arrays.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "created_instances_in_arrays.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "created_instances_in_arrays.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "fixed_resolver.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "fixed_resolver.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "fixed_resolver.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "fixed_resolver.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "privileged_tables.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "privileged_tables.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "privileged_tables.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "privileged_tables.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "safemath_accumulator.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "safemath_accumulator.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "safemath_accumulator.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "safemath_accumulator.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "scratch_storage.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "scratch_storage.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "scratch_storage.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "scratch_storage.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "tod_offered_tokens.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "tod_offered_tokens.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "tod_offered_tokens.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "tod_offered_tokens.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "tod_same_payment.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "tod_same_payment.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "tod_same_payment.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "tod_same_payment.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "tod_seller_token.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "tod_seller_token.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "tod_seller_token.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "tod_seller_token.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "loop_scratch_builder.sol", "0.8.28"),
    Test(
        all_detectors.ReentrancyReadBeforeWritten,
        "loop_scratch_builder.sol",
        "0.8.28",
        options=UNTRUSTED_FIXED,
    ),
    Test(all_detectors.ReadOnlyReentrancy, "loop_scratch_builder.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "loop_scratch_builder.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "tod_public_initializer.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "tod_public_initializer.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "tod_public_initializer.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "tod_public_initializer.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "read_only_lock_checking_views.sol", "0.8.28"),
    Test(all_detectors.ReadOnlyReentrancy, "read_only_half_updated.sol", "0.8.28"),
    Test(
        all_detectors.ReadOnlyReentrancy,
        "read_only_exclusive_branches.sol",
        "0.8.28",
        options=UNTRUSTED_FIXED,
    ),
    Test(all_detectors.ReentrancyReadBeforeWritten, "created_through_getters.sol", "0.8.28"),
    Test(
        all_detectors.ReentrancyReadBeforeWritten,
        "overflow_guard_before_call.sol",
        "0.8.28",
        options=UNTRUSTED_FIXED,
    ),
    Test(
        all_detectors.ReentrancyReadBeforeWritten,
        "updated_source_before_call.sol",
        "0.8.28",
        options=UNTRUSTED_FIXED,
    ),
    Test(
        all_detectors.ReentrancyReadBeforeWritten,
        "namespaced_storage.sol",
        "0.8.28",
        options=UNTRUSTED_FIXED,
    ),
    Test(all_detectors.ReentrancyReadBeforeWritten, "token_balance_delta.sol", "0.8.28"),
    Test(all_detectors.ReentrancyEth, "yul_calls.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "yul_calls.sol", "0.8.28"),
    Test(all_detectors.ReentrancyBenign, "yul_calls.sol", "0.8.28"),
    Test(all_detectors.ReentrancyReadBeforeWritten, "trusted_library_callee.sol", "0.8.28"),
    Test(
        all_detectors.ReentrancyReadBeforeWritten,
        "trusted_library_callee.sol",
        "0.8.28",
        options=UNTRUSTED_FIXED,
    ),
    Test(all_detectors.ReentrancyReadBeforeWritten, "non_reentrant_array.sol", "0.8.28"),
    Test(
        all_detectors.ReentrancyReadBeforeWritten,
        "token_balance_delta.sol",
        "0.8.28",
        options=UNTRUSTED_FIXED,
    ),
    Test(
        all_detectors.ReentrancyReadBeforeWritten,
        "token_balance_safe_erc20.sol",
        "0.8.28",
        options=UNTRUSTED_FIXED,
    ),
    Test(
        all_detectors.ReentrancyReadBeforeWritten,
        "token_balance_call.sol",
        "0.4.25",
        options=UNTRUSTED_FIXED,
    ),
    Test(all_detectors.TransactionOrderDependence, "tod_token_supply.sol", "0.4.24"),
    Test(all_detectors.TransactionOrderDependence, "tod_oracle_callback.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "tod_owner_modifier.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "tod_owner_index.sol", "0.8.28"),
    Test(all_detectors.TransactionOrderDependence, "tod_zero_initialized_add.sol", "0.8.28"),
    Test(all_detectors.MemorySafeComment, "memory_safe_comment.sol", "0.8.28"),
]

GENERIC_PATH = "/GENERIC_PATH"

TEST_DATA_DIR = Path(__file__).resolve().parent / "test_data"


@pytest.mark.parametrize("test_item", ALL_TESTS, ids=id_test)
def test_detector(test_item: Test, snapshot):
    test_dir_path = Path(
        TEST_DATA_DIR,
        test_item.detector.ARGUMENT,
        test_item.solc_ver,
    ).as_posix()
    test_file_path = Path(test_dir_path, test_item.test_file).as_posix()

    zip_artifact_path = Path(f"{test_file_path}-{test_item.solc_ver}.zip").as_posix()
    crytic_compile = load_from_zip(zip_artifact_path)[0]

    sl = Slither(crytic_compile, **test_item.options)
    sl.register_detector(test_item.detector)
    results = sl.run_detectors()

    actual_output = ""
    for detector_result in results:
        for result in detector_result:
            actual_output += result["description"]
            actual_output += "\n"
            assert _filterable(result), result["description"]
    assert snapshot() == actual_output


def _filterable(result: dict) -> bool:
    """Path filters and slither-disable comments need a source-mapped element
    (crytic/slither#2497). solc-version's outdated compiler is about the compilation, which has
    no source location."""
    if result["check"] == "solc-version" and "solc-" in result["description"].split(" ")[0]:
        return True
    return any(e.get("source_mapping", {}).get("filename_absolute") for e in result["elements"])


def _generate_compile(test_item: Test, skip_existing=False):
    test_dir_path = Path(
        TEST_DATA_DIR,
        test_item.detector.ARGUMENT,
        test_item.solc_ver,
    ).as_posix()
    test_file_path = Path(test_dir_path, test_item.test_file).as_posix()
    zip_artifact_path = Path(f"{test_file_path}-{test_item.solc_ver}.zip").as_posix()

    if skip_existing:
        if os.path.isfile(zip_artifact_path):
            return

    set_solc(test_item)
    crytic_compile = CryticCompile(test_file_path)
    save_to_zip([crytic_compile], zip_artifact_path)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(
            "To generate the zip artifacts run\n\tpython tests/e2e/tests/test_detectors.py --compile"
        )
    elif sys.argv[1] == "--compile":
        for next_test in ALL_TESTS:
            _generate_compile(next_test, skip_existing=True)
