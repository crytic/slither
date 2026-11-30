"""
Module detecting uninitialized local variables

A local declared without a value is reported if an operation reads it where it may still
hold that zero value: in SSA, where the version read may be version 0 of the local.
"""

from slither.core.cfg.node import Node, NodeType
from slither.core.declarations.function_contract import FunctionContract
from slither.core.declarations.structure import Structure
from slither.core.solidity_types import ArrayType, UserDefinedType
from slither.core.variables.local_variable import LocalVariable
from slither.detectors.abstract_detector import AbstractDetector, DetectorClassification
from slither.slithir.utils.ssa_form import BlockParameter
from slither.slithir.variables import LocalIRVariable
from slither.utils.output import Output


def _is_zero_allocated(variable: LocalVariable) -> bool:
    """Memory structs and fixed-size memory arrays are allocated and zeroed at their
    declaration: the declaration initializes them."""
    type_ = variable.type
    if isinstance(type_, ArrayType):
        return type_.is_fixed_array
    return isinstance(type_, UserDefinedType) and isinstance(type_.type, Structure)


def _candidates(function: FunctionContract) -> list[LocalVariable]:
    """Locals declared without a value (storage pointers are another detector's), but the
    variable of a for loop declared in its header."""
    loop_headers = {
        node.variable_declaration
        for node in function.nodes
        if node.type is NodeType.VARIABLE
        and len(node.sons) == 1
        and node.sons[0].type is NodeType.STARTLOOP
    }
    return [
        v
        for v in function.local_variables
        if not v.is_storage
        and v.uninitialized
        and not _is_zero_allocated(v)
        and v not in loop_headers
    ]


def _reaches_zero(function: FunctionContract, value: object, seen: set[object]) -> bool:
    """Whether value may be the zero version of its local: version 0, which no step
    defines, possibly through merges."""
    if value in seen or not isinstance(value, LocalIRVariable):
        return False
    seen.add(value)
    step = function.ssa_definition(value)
    if step is None:
        return value.index == 0
    if isinstance(step, BlockParameter) and not step.is_entry:
        return any(_reaches_zero(function, incoming, seen) for incoming in step.read)
    return False


def _read_uninitialized(function: FunctionContract) -> list[LocalVariable]:
    """The candidates an operation of function reads while they may still hold the zero
    value of their declaration."""
    candidates = set(_candidates(function))
    read: list[LocalVariable] = []
    for node in function.nodes:
        for ir in node.irs_ssa:
            for value in ir.read:
                if not isinstance(value, LocalIRVariable):
                    continue
                local = value.non_ssa_version
                if (
                    local in candidates
                    and local not in read
                    and _reaches_zero(function, value, set())
                ):
                    read.append(local)
    return read


class UninitializedLocalVars(AbstractDetector):
    ARGUMENT = "uninitialized-local"
    HELP = "Uninitialized local variables"
    IMPACT = DetectorClassification.MEDIUM
    CONFIDENCE = DetectorClassification.MEDIUM

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#uninitialized-local-variables"

    WIKI_TITLE = "Uninitialized local variables"
    WIKI_DESCRIPTION = (
        "Uninitialized local variables. Memory structs and fixed-size memory arrays are "
        "allocated and zeroed at their declaration, so they are not reported."
    )

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
contract Uninitialized is Owner{
    function withdraw() payable public onlyOwner{
        address to;
        to.transfer(this.balance);
    }
}
```
Bob calls `transfer`. As a result, all Ether is sent to the address `0x0` and is lost."""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = "Initialize all the variables. If a variable is meant to be initialized to zero, explicitly set it to zero to improve code readability."

    def _detect(self) -> list[Output]:
        """Locals read where they may hold the zero value of their declaration."""
        results = []
        found: list[LocalVariable] = []
        for contract in self.compilation_unit.contracts:
            for function in contract.functions:
                if (
                    function.is_implemented
                    and function.contract_declarer == contract
                    and function.entry_point
                    and not function.contains_assembly
                ):
                    found += _read_uninitialized(function)
        for uninitialized_local_variable in found:
            info = [
                uninitialized_local_variable,
                " is a local variable never initialized\n",
            ]
            json = self.generate_result(info)
            results.append(json)

        return results
