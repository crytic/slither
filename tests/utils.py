import inspect

from slither import Slither
from slither.core.declarations import Contract, FunctionContract
from slither.detectors import all_detectors
from slither.detectors.abstract_detector import AbstractDetector


def _run_all_detectors(slither: Slither) -> None:
    detectors = [getattr(all_detectors, name) for name in dir(all_detectors)]
    detectors = [d for d in detectors if inspect.isclass(d) and issubclass(d, AbstractDetector)]

    for detector in detectors:
        slither.register_detector(detector)

    slither.run_detectors()


def find_contract(slither: Slither, name: str) -> Contract:
    """The only contract called name"""
    [contract] = slither.get_contract_from_name(name)
    return contract


def find_function(
    scope: Slither | Contract, key: str, contract: str = "C", declared: bool = False
) -> FunctionContract:
    """The only unshadowed function whose name, full name or Solidity signature is key.
    scope is a contract, or a Slither whose contract called `contract` is searched.
    With declared, only the functions the contract declares are searched."""
    if isinstance(scope, Slither):
        scope = find_contract(scope, contract)
    functions = scope.functions_declared if declared else scope.functions
    matches = [
        f
        for f in functions
        if not f.is_shadowed and key in (f.name, f.full_name, f.solidity_signature)
    ]
    assert len(matches) == 1, f"{len(matches)} functions of {scope.name} match {key}"
    return matches[0]
