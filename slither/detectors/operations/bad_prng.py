"""
Module detecting bad PRNG due to the use of block.timestamp, now or blockhash (block.blockhash) as a source of randomness
"""

from slither.analyses.data_dependency.data_dependency import DATA_DEPENDENCY
from slither.analyses.data_dependency.data_dependency import is_dependent_ssa
from slither.analyses.dataflow.explain import Flow, FlowRules, explain
from slither.core.cfg.node import Node
from slither.core.declarations import Function, Contract
from slither.core.declarations.solidity_variables import (
    SolidityVariable,
    SolidityFunction,
    SolidityVariableComposed,
)
from slither.core.variables.variable import Variable
from slither.detectors.scope import Scope
from slither.detectors.abstract_detector import AbstractDetector, DetectorClassification
from slither.slithir.operations import BinaryType, Binary
from slither.slithir.operations import SolidityCall
from slither.utils.output import AllSupportedOutput, Output, flow_description, flow_element


def collect_return_values_of_bad_PRNG_functions(f: Function) -> list[Variable]:
    """
        Return the return-values of calls to blockhash()
    Args:
        f (Function)
    Returns:
        list(values)
    """
    values_returned: list[Variable] = []
    for n in f.nodes:
        for ir in n.irs_ssa:
            if (
                isinstance(ir, SolidityCall)
                and ir.function == SolidityFunction("blockhash(uint256)")
                and ir.lvalue
            ):
                values_returned.append(ir.lvalue)
    return values_returned


def contains_bad_PRNG_sources(func: Function, blockhash_ret_values: list[Variable]) -> list[Node]:
    """
         Check if any node in function has a modulus operator and the first operand is dependent on block.timestamp, now or blockhash()
    Returns:
        (nodes)
    """
    ret = set()

    for node in func.nodes:
        for ir in node.irs_ssa:
            if isinstance(ir, Binary) and ir.type == BinaryType.MODULO:
                var_left = ir.variable_left
                if not isinstance(var_left, (Variable, SolidityVariable)):
                    continue
                if is_dependent_ssa(
                    var_left, SolidityVariableComposed("block.timestamp"), node
                ) or is_dependent_ssa(var_left, SolidityVariable("now"), node):
                    ret.add(node)
                    break

                for ret_val in blockhash_ret_values:
                    if is_dependent_ssa(var_left, ret_val, node):
                        ret.add(node)
                        break
    return list(ret)


def _modulo_flow(node: Node, sources: list[object]) -> Flow | None:
    """How the dividend of node's modulo came to depend on the block values, in the
    contract-level tables the decision used."""
    rules = FlowRules(expand_parameters=True)
    for ir in node.irs_ssa:
        if isinstance(ir, Binary) and ir.type == BinaryType.MODULO:
            dividend = ir.variable_left
            if isinstance(dividend, (Variable, SolidityVariable)):
                flow = explain(dividend, sources, node.function, rules)
                if flow is not None:
                    return flow
    return None


def detect_bad_PRNG(contract: Contract) -> list[tuple[Function, list[Node]]]:
    """
    Args:
        contract (Contract)
    Returns:
        list((Function), (list (Node)))
    """
    blockhash_ret_values = []
    for f in contract.functions:
        blockhash_ret_values += collect_return_values_of_bad_PRNG_functions(f)
    ret: list[tuple[Function, list[Node]]] = []
    for f in contract.functions:
        bad_prng_nodes = contains_bad_PRNG_sources(f, blockhash_ret_values)
        if bad_prng_nodes:
            ret.append((f, bad_prng_nodes))
    return ret


class BadPRNG(AbstractDetector):
    """
    Detect weak PRNG due to a modulo operation on block.timestamp, now or blockhash
    """

    ANALYSES = (DATA_DEPENDENCY,)
    SCOPE = Scope.DERIVED_CONTRACTS

    ARGUMENT = "weak-prng"
    HELP = "Weak PRNG"
    IMPACT = DetectorClassification.HIGH
    CONFIDENCE = DetectorClassification.MEDIUM

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#weak-PRNG"

    WIKI_TITLE = "Weak PRNG"
    WIKI_DESCRIPTION = "Weak PRNG due to a modulo on `block.timestamp`, `now` or `blockhash`. These can be influenced by miners to some extent so they should be avoided."

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
contract Game {

    uint reward_determining_number;

    function guessing() external{
      reward_determining_number = uint256(block.blockhash(10000)) % 10;
    }
}
```
Eve is a miner. Eve calls `guessing` and re-orders the block containing the transaction.
As a result, Eve wins the game."""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = (
        "Do not use `block.timestamp`, `now` or `blockhash` as a source of randomness"
    )

    def visit_contract(self, contract: Contract) -> list[Output]:
        """Detect bad PRNG due to the use of block.timestamp, now or blockhash (block.blockhash) as a source of randomness"""
        results: list[Output] = []
        values = detect_bad_PRNG(contract)
        if not values:
            return results
        sources: list[object] = [
            SolidityVariableComposed("block.timestamp"),
            SolidityVariable("now"),
        ]
        for f in contract.functions:
            sources += collect_return_values_of_bad_PRNG_functions(f)
        for func, nodes in values:
            for node in nodes:
                info: list[AllSupportedOutput] = [func, ' uses a weak PRNG: "', node, '" \n']
                flow = _modulo_flow(node, sources)
                additional_fields = None
                if flow is not None:
                    info += [flow_description(flow)]
                    additional_fields = {"flow": [flow_element(flow, node)]}
                res = self.generate_result(info, additional_fields)
                results.append(res)
        return results
