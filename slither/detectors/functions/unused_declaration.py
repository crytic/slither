"""
Module detecting declarations nothing uses: custom errors, events, modifiers and local variables
"""

from slither.core.declarations import Contract, Function
from slither.core.declarations.custom_error import CustomError
from slither.core.declarations.event import Event
from slither.core.declarations.modifier import Modifier
from slither.core.variables.local_variable import LocalVariable
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.utils.output import Output


def _modifier_used(modifier: Modifier, contract: Contract) -> bool:
    """A modifier is used if it is named, or if a modifier it overrides or that overrides it is:
    an invocation of the virtual modifier runs the override"""
    unit = contract.compilation_unit
    related = [contract, *contract.inheritance, *contract.derived_contracts]
    return any(
        unit.uses(other) > 0
        for c in related
        for other in c.modifiers_declared
        if other.name == modifier.name
    )


def _unused_locals(function: Function) -> list[LocalVariable]:
    """The named local variables (not parameters or named returns) no operation reads,
    Yul variables included"""
    read = {v for node in function.nodes for v in node.local_variables_read}
    # Yul variables are declared by their nodes only
    declared = [
        *function.local_variables,
        *(n.variable_declaration for n in function.nodes if n.variable_declaration is not None),
    ]
    return [
        v
        for v in dict.fromkeys(declared)
        if v.name is not None and v.name != "" and not v.name.startswith("_") and v not in read
    ]


class UnusedDeclaration(AbstractDetector):
    """
    Declarations nothing uses
    """

    # Opt-in: on the gate projects most findings are not actionable (Yul function returns,
    # errors whose selectors assembly writes as constants, logging events of test libraries)
    DEFAULT = False
    ARGUMENT = "unused-declaration"
    HELP = "Unused custom errors, events, modifiers and local variables"
    IMPACT = DetectorClassification.INFORMATIONAL
    CONFIDENCE = DetectorClassification.HIGH
    LANGUAGE = "solidity"

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#unused-declaration"

    WIKI_TITLE = "Unused declaration"
    WIKI_DESCRIPTION = (
        "Detects custom errors, events and modifiers that no code uses (they are never raised, "
        "emitted, invoked or named, as the name resolver binds every name), and local variables, "
        "Yul ones included, that no operation reads (crytic/slither#2324, #2587, #2782). The "
        "declarations of interfaces are not reported: they describe another contract. A modifier "
        "counts as used if a modifier it overrides, or one overriding it, is invoked. The "
        "detector is opt-in: run it with `--detect unused-declaration`."
    )

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
contract Vault {
    error Unauthorized();
    address owner;

    function withdraw() external {
        payable(owner).transfer(address(this).balance);
    }
}
```
`Unauthorized` is never raised: the access check it was written for is missing."""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = "Use the declarations or remove them."

    def _unused_in(self, contract: Contract) -> list[Output]:
        unit = self.compilation_unit
        results: list[Output] = []
        unused: list[CustomError | Event | Modifier] = [
            *(e for e in contract.custom_errors_declared if unit.uses(e) == 0),
            *(e for e in contract.events_declared if unit.uses(e) == 0),
            *(m for m in contract.modifiers_declared if not _modifier_used(m, contract)),
        ]
        for declaration in unused:
            if isinstance(declaration, CustomError):
                kind = "an error"
            elif isinstance(declaration, Event):
                kind = "an event"
            else:
                kind = "a modifier"
            info: DETECTOR_INFO = [declaration, f" is {kind} nothing uses\n"]
            results.append(self.generate_result(info))
        return results

    def _detect(self) -> list[Output]:
        results: list[Output] = []
        unit = self.compilation_unit
        for contract in unit.contracts:
            if contract.is_interface:
                continue
            results += self._unused_in(contract)
            for function in contract.functions_and_modifiers_declared:
                for variable in _unused_locals(function):
                    info: DETECTOR_INFO = [variable, " is a local variable nothing reads\n"]
                    results.append(self.generate_result(info))
        for error in unit.custom_errors:
            if unit.uses(error) == 0:
                results.append(self.generate_result([error, " is an error nothing uses\n"]))
        for event in unit.events_top_level:
            if unit.uses(event) == 0:
                results.append(self.generate_result([event, " is an event nothing uses\n"]))
        return results
