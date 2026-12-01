"""
Module detecting local variable shadowing
"""

from collections.abc import Iterable

from slither.core.declarations.contract import Contract
from slither.core.declarations.event import Event
from slither.core.declarations.function_contract import FunctionContract
from slither.core.declarations.modifier import Modifier
from slither.core.variables.local_variable import LocalVariable
from slither.core.variables.state_variable import StateVariable
from slither.detectors.scope import Scope
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.utils.output import Output

# Declarations a local variable can shadow
Shadowed = FunctionContract | Modifier | Event | StateVariable | LocalVariable


class LocalShadowing(AbstractDetector):
    """
    Local variable shadowing
    """

    SCOPE = Scope.CONTRACTS
    ARGUMENT = "shadowing-local"
    HELP = "Local variables shadowing"
    IMPACT = DetectorClassification.LOW
    CONFIDENCE = DetectorClassification.HIGH
    # Vyper accesses storage and module members through `self.x` and `module.x`, and rejects
    # locals named like a constant or an immutable: a local cannot shadow them
    LANGUAGE = "solidity"

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#local-variable-shadowing"

    WIKI_TITLE = "Local variable shadowing"
    WIKI_DESCRIPTION = "Detection of shadowing using local variables."

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
pragma solidity ^0.4.24;

contract Bug {
    uint owner;

    function sensitive_function(address owner) public {
        // ...
        require(owner == msg.sender);
    }

    function alternate_sensitive_function() public {
        address owner = msg.sender;
        // ...
        require(owner == msg.sender);
    }
}
```
`sensitive_function.owner` shadows `Bug.owner`. As a result, the use of `owner` in `sensitive_function` might be incorrect."""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = "Rename the local variables that shadow another component."

    OVERSHADOWED_FUNCTION = "function"
    OVERSHADOWED_MODIFIER = "modifier"
    OVERSHADOWED_STATE_VARIABLE = "state variable"
    OVERSHADOWED_EVENT = "event"
    OVERSHADOWED_RETURN_VARIABLE = "return variable"

    def _shadowed_in_scope(
        self, variable: LocalVariable, function: FunctionContract, scope_contract: Contract
    ) -> list[tuple[str, Shadowed]]:
        name = variable.name
        overshadowed: list[tuple[str, Shadowed]] = []
        declarations: list[tuple[str, Iterable[Shadowed]]] = [
            (self.OVERSHADOWED_FUNCTION, scope_contract.functions_declared),
            (self.OVERSHADOWED_MODIFIER, scope_contract.modifiers_declared),
            (self.OVERSHADOWED_EVENT, scope_contract.events_declared),
            (self.OVERSHADOWED_STATE_VARIABLE, scope_contract.state_variables_declared),
        ]
        # A private member of a base contract is not visible in the contract
        inherited = scope_contract is not function.contract_declarer
        for kind, scope_declarations in declarations:
            overshadowed.extend(
                (kind, declaration)
                for declaration in scope_declarations
                if name == declaration.name
                and not (inherited and getattr(declaration, "visibility", None) == "private")
            )
        # Shadowed local declarations in the same function will have "_scope_" in their name.
        # See FunctionSolc._add_local_variable
        if name is not None and "_scope_" in name:
            overshadowed.extend(
                (self.OVERSHADOWED_RETURN_VARIABLE, named_return)
                for named_return in function.returns
                if name.split("_scope_")[0] == named_return.name
            )
        return overshadowed

    def detect_shadowing_definitions(
        self, contract: Contract
    ) -> list[tuple[LocalVariable, list[tuple[str, Shadowed]]]]:
        """Detects if functions, access modifiers, events, state variables, and local variables are named after
        reserved keywords. Any such definitions are returned in a list.

        Returns:
            list of tuple: (type, contract name, definition)"""
        result: list[tuple[LocalVariable, list[tuple[str, Shadowed]]]] = []

        # Loop through all functions + modifiers in this contract.
        for function in contract.functions + list(contract.modifiers):
            # We should only look for functions declared directly in this contract (not in a base contract).
            if function.contract_declarer != contract:
                continue

            for variable in function.variables:
                overshadowed: list[tuple[str, Shadowed]] = []
                for scope_contract in [contract] + contract.inheritance:
                    overshadowed.extend(self._shadowed_in_scope(variable, function, scope_contract))
                if overshadowed:
                    result.append((variable, overshadowed))

        return result

    def visit_contract(self, contract: Contract) -> list[Output]:
        """Detect shadowing local variables

        Recursively visit the calls
        Returns:
            list: {'vuln', 'filename,'contract','func', 'shadow'}

        """
        results: list[Output] = []
        shadows = self.detect_shadowing_definitions(contract)
        if shadows:
            for shadow in shadows:
                local_variable = shadow[0]
                overshadowed = shadow[1]
                info: DETECTOR_INFO = [local_variable, " shadows:\n"]
                for overshadowed_entry in overshadowed:
                    info += [
                        "\t- ",
                        overshadowed_entry[1],
                        f" ({overshadowed_entry[0]})\n",
                    ]

                # Generate relevant JSON data for this shadowing definition.
                res = self.generate_result(info)

                results.append(res)
        return results
