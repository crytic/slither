"""
Traversal scopes of the detectors: what a detector visits, iterated once for all the
detectors that share the scope (see CONTRIBUTING.md, "Traversal scopes").

A detector sets `SCOPE` and implements the visit method of that scope; one that needs its
own iteration leaves `SCOPE` unset and implements `_detect`.

| Scope                   | Items, per compilation unit                              | Visit method |
|-------------------------|----------------------------------------------------------|--------------|
| CONTRACTS               | every contract                                           | `visit_contract(contract)` |
| DERIVED_CONTRACTS       | every most-derived contract (`contracts_derived`)        | `visit_contract(contract)` |
| FUNCTION_DECLARATIONS   | every function and modifier declared in a contract, once | `visit_function(function)` |
| REACHABLE_FUNCTIONS     | every function and modifier of each most-derived contract, inherited ones included | `visit_reachable_function(contract, function)` |

FUNCTION_DECLARATIONS gives declarations only (the contract is `function.contract_declarer`);
REACHABLE_FUNCTIONS names the contract a function is reached in, so neither relies on
inherited functions being copies.
"""

import time
from collections.abc import Callable, Iterator, Sequence
from enum import Enum
from typing import TYPE_CHECKING, Any

from slither.utils.timing import PhaseTimer

if TYPE_CHECKING:
    from slither.core.compilation_unit import SlitherCompilationUnit
    from slither.detectors.abstract_detector import AbstractDetector
    from slither.utils.output import Output


class Scope(Enum):
    CONTRACTS = "contracts"
    DERIVED_CONTRACTS = "derived-contracts"
    FUNCTION_DECLARATIONS = "function-declarations"
    REACHABLE_FUNCTIONS = "reachable-functions"


def _items(unit: "SlitherCompilationUnit", scope: Scope) -> Iterator[tuple[Any, ...]]:
    """The arguments of each visit of scope, in order."""
    if scope is Scope.CONTRACTS:
        for contract in unit.contracts:
            yield (contract,)
    elif scope is Scope.DERIVED_CONTRACTS:
        for contract in unit.contracts_derived:
            yield (contract,)
    elif scope is Scope.FUNCTION_DECLARATIONS:
        for contract in unit.contracts:
            for function in contract.functions_and_modifiers_declared:
                yield (function,)
    else:
        for contract in unit.contracts_derived:
            for function in contract.functions_and_modifiers:
                yield (contract, function)


def visit_method(detector: "AbstractDetector", scope: Scope) -> Callable[..., list["Output"]]:
    if scope in (Scope.CONTRACTS, Scope.DERIVED_CONTRACTS):
        return detector.visit_contract
    if scope is Scope.FUNCTION_DECLARATIONS:
        return detector.visit_function
    return detector.visit_reachable_function


def visit_scope(detector: "AbstractDetector", scope: Scope) -> list["Output"]:
    """The results of one detector over its scope."""
    visit = visit_method(detector, scope)
    return [result for item in _items(detector.compilation_unit, scope) for result in visit(*item)]


def visit_shared(
    unit: "SlitherCompilationUnit", detectors: Sequence["AbstractDetector"]
) -> dict["AbstractDetector", list["Output"]]:
    """The results of the detectors with a scope, each scope iterated once for all of them.
    The time of each detector's visits counts toward its `detector:<argument>` timing."""
    results: dict[AbstractDetector, list[Output]] = {}
    timer = PhaseTimer.get()
    for scope in Scope:
        visitors = [d for d in detectors if d.SCOPE is scope]
        if not visitors:
            continue
        methods = [(d, visit_method(d, scope)) for d in visitors]
        spent = dict.fromkeys(visitors, 0.0)
        for d in visitors:
            results[d] = []
        for item in _items(unit, scope):
            for d, visit in methods:
                start = time.perf_counter()
                results[d] += visit(*item)
                spent[d] += time.perf_counter() - start
        for d in visitors:
            timer.add(f"detector:{d.ARGUMENT}", spent[d])
    return results
