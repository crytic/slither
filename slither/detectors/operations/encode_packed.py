"""
Module detecting usage of more than one dynamic type in abi.encodePacked() arguments which could lead to collision
"""

from slither.analyses.data_dependency.data_dependency import DATA_DEPENDENCY
from slither.detectors.scope import Scope
from slither.detectors.abstract_detector import AbstractDetector, DetectorClassification
from slither.utils.output import Output
from slither.core.cfg.node import Node
from slither.core.declarations import Contract, Function, SolidityFunction
from slither.core.declarations.solidity_variables import SolidityVariable
from slither.core.variables import Variable
from slither.analyses.data_dependency.data_dependency import is_tainted
from slither.analyses.dataflow.explain import Flow, explain_tainted
from slither.core.solidity_types import ElementaryType
from slither.core.solidity_types import ArrayType
from slither.utils.output import flow_description, flow_element


def _is_dynamic_type(arg: Variable | SolidityVariable) -> bool:
    """
    Args:
        arg (function argument)
    Returns:
        Bool
    """
    if isinstance(arg.type, ElementaryType) and (arg.type.name in ["string", "bytes"]):
        return True
    if isinstance(arg.type, ArrayType) and arg.type.length is None:
        return True

    return False


def _detect_abi_encodePacked_collision(
    contract: Contract,
) -> list[tuple[Function, Node, list[Variable | SolidityVariable]]]:
    """Calls to abi.encodePacked with consecutive tainted dynamic arguments, with those
    arguments."""
    ret: list[tuple[Function, Node, list[Variable | SolidityVariable]]] = []

    for f in contract.functions_and_modifiers_declared:
        for ir in f.solidity_calls:
            if ir.function != SolidityFunction("abi.encodePacked()"):
                continue
            run: list[Variable | SolidityVariable] = []
            for arg in ir.arguments:
                # Other arguments (e.g. inline arrays, represented as lists) cannot be tainted
                if (
                    isinstance(arg, (Variable, SolidityVariable))
                    and is_tainted(arg, contract)
                    and _is_dynamic_type(arg)
                ):
                    run.append(arg)
                    continue
                if len(run) > 1:
                    ret.append((f, ir.node, run))
                run = []
            if len(run) > 1:
                ret.append((f, ir.node, run))
    return ret


def _argument_flows(node: Node, arguments: list[Variable | SolidityVariable]) -> list[Flow]:
    """How the colliding dynamic arguments came to depend on user input."""
    flows = [explain_tainted(arg, node) for arg in arguments if isinstance(arg, Variable)]
    return [flow for flow in flows if flow is not None]


class EncodePackedCollision(AbstractDetector):
    """
    Detect usage of more than one dynamic type in abi.encodePacked() arguments which could to collision
    """

    ANALYSES = (DATA_DEPENDENCY,)
    SCOPE = Scope.CONTRACTS

    ARGUMENT = "encode-packed-collision"
    HELP = "ABI encodePacked Collision"
    IMPACT = DetectorClassification.HIGH
    CONFIDENCE = DetectorClassification.HIGH

    WIKI = (
        "https://github.com/crytic/slither/wiki/Detector-Documentation#abi-encodePacked-collision"
    )

    WIKI_TITLE = "ABI encodePacked Collision"
    WIKI_DESCRIPTION = """Detect collision due to dynamic type usages in `abi.encodePacked`"""

    WIKI_EXPLOIT_SCENARIO = """
```solidity
contract Sign {
    function get_hash_for_signature(string name, string doc) external returns(bytes32) {
        return keccak256(abi.encodePacked(name, doc));
    }
}
```
Bob calls `get_hash_for_signature` with (`bob`, `This is the content`). The hash returned is used as an ID.
Eve creates a collision with the ID using (`bo`, `bThis is the content`) and compromises the system.
"""
    WIKI_RECOMMENDATION = """Do not use more than one dynamic type in `abi.encodePacked()`
(see the [Solidity documentation](https://solidity.readthedocs.io/en/v0.5.10/abi-spec.html?highlight=abi.encodePacked#non-standard-packed-modeDynamic)).
Use `abi.encode()`, preferably."""

    def visit_contract(self, contract: Contract) -> list[Output]:
        """Detect usage of more than one dynamic type in abi.encodePacked(..) arguments which could lead to collision"""
        results: list[Output] = []
        values = _detect_abi_encodePacked_collision(contract)
        for func, node, arguments in values:
            info = [
                func,
                " calls abi.encodePacked() with multiple dynamic arguments:\n\t- ",
                node,
                "\n",
            ]
            flows = []
            for flow in _argument_flows(node, arguments):
                info += [flow_description(flow)]
                flows.append(flow_element(flow, node))
            json = self.generate_result(info, {"flow": flows} if flows else None)
            results.append(json)
        return results
