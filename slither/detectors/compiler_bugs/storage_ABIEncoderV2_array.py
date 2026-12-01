"""
Module detecting ABIEncoderV2 array bug
"""

from typing import Any

from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    make_solc_versions,
    DETECTOR_INFO,
)
from slither.core.solidity_types import ArrayType, StructureType
from slither.core.variables.state_variable import StateVariable
from slither.core.variables.variable import Variable
from slither.slithir.operations import EventCall, HighLevelCall, LibraryCall, SolidityCall
from slither.slithir.operations.operation import Operation
from slither.core.declarations.solidity_variables import SolidityFunction
from slither.utils.utils import unroll
from slither.core.cfg.node import Node
from slither.core.declarations.contract import Contract
from slither.core.declarations.function import Function
from slither.utils.output import Output

_ABI_ENCODE = [
    SolidityFunction("abi.encode()"),
    SolidityFunction("abi.encodeWithSelector()"),
    SolidityFunction("abi.encodeWithSignature()"),
    SolidityFunction("abi.encodeCall()"),
]


def _encoded_arguments(ir: Operation) -> list[Any]:
    """The arguments ir ABI-encodes: those of abi.encode*, of an event, of an external call.
    A storage parameter of a library receives the slot of its argument, which is not encoded."""
    if isinstance(ir, SolidityCall):
        return ir.arguments if ir.function in _ABI_ENCODE else []
    if isinstance(ir, LibraryCall) and ir.called_function is not None:
        parameters = ir.called_function.parameters
        return [
            arg
            for i, arg in enumerate(ir.arguments)
            if i >= len(parameters) or parameters[i].location != "storage"
        ]
    if isinstance(ir, (EventCall, HighLevelCall)):
        return ir.arguments
    return []


def _is_vulnerable_storage_array(arg: object) -> bool:
    """A storage array of structs or of statically-sized arrays (bugs.json:
    ABIEncoderV2StorageArrayWithMultiSlotElement)"""
    if not isinstance(arg, Variable) or not isinstance(arg.type, ArrayType):
        return False
    if not (isinstance(arg, StateVariable) or arg.is_storage_pointer):
        return False
    element = arg.type.type
    return isinstance(element, StructureType) or (
        isinstance(element, ArrayType) and element.is_fixed_array
    )


class ABIEncoderV2Array(AbstractDetector):
    """
    Detects Storage ABIEncoderV2 array bug
    """

    ARGUMENT = "abiencoderv2-array"
    HELP = "Storage abiencoderv2 array"
    IMPACT = DetectorClassification.HIGH
    CONFIDENCE = DetectorClassification.HIGH

    WIKI = (
        "https://github.com/crytic/slither/wiki/Detector-Documentation#storage-abiencoderv2-array"
    )
    WIKI_TITLE = "Storage ABIEncoderV2 Array"
    WIKI_DESCRIPTION = """`solc` versions `0.4.7`-`0.5.9` contain a [compiler bug](https://blog.ethereum.org/2019/06/25/solidity-storage-array-bugs) leading to incorrect ABI encoder usage."""

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
contract A {
    uint[2][3] bad_arr = [[1, 2], [3, 4], [5, 6]];

    /* Array of arrays passed to abi.encode is vulnerable */
    function bad() public {
        bytes memory b = abi.encode(bad_arr);
    }
}
```
`abi.encode(bad_arr)` in a call to `bad()` will incorrectly encode the array as `[[1, 2], [2, 3], [3, 4]]` and lead to unintended behavior.
"""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = "Use a compiler >= `0.5.10`."

    VULNERABLE_SOLC_VERSIONS = make_solc_versions(4, 16, 25) + make_solc_versions(5, 0, 9)

    @staticmethod
    def _detect_storage_abiencoderv2_arrays(
        contract: Contract,
    ) -> set[tuple[Function, Node]]:
        """
        Detects and returns all nodes with storage-allocated abiencoderv2 arrays of arrays/structs in abi.encode, events or external calls
        :param contract: Contract to detect within
        :return: A list of tuples with (function, node) where function node has storage-allocated abiencoderv2 arrays of arrays/structs
        """
        # Create our result set.
        results: set[tuple[Function, Node]] = set()

        # Loop for each function and modifier.

        for function in contract.functions_and_modifiers_declared:
            for node in function.nodes:
                if any(
                    _is_vulnerable_storage_array(arg)
                    for ir in node.irs
                    for arg in unroll(_encoded_arguments(ir))
                ):
                    results.add((function, node))

        # Return the resulting set of tuples
        return results

    def _detect(self) -> list[Output]:
        """
        Detect ABIEncoderV2 array bug
        """
        results = []

        # Check if pragma experimental ABIEncoderV2 is used
        if not any(
            (p.directive[0] == "experimental" and p.directive[1] == "ABIEncoderV2")
            for p in self.compilation_unit.pragma_directives
        ):
            return results

        # Check for storage-allocated abiencoderv2 arrays of arrays/structs
        # in arguments of abi.encode, events or external calls
        for contract in self.contracts:
            storage_abiencoderv2_arrays = self._detect_storage_abiencoderv2_arrays(contract)
            for function, node in storage_abiencoderv2_arrays:
                info: DETECTOR_INFO = [
                    "Function ",
                    function,
                    " trigger an abi encoding bug:\n\t- ",
                    node,
                    "\n",
                ]
                res = self.generate_result(info)
                results.append(res)

        return results
