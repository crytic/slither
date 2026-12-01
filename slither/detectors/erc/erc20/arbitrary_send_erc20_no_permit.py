from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.analyses.data_dependency.data_dependency import DATA_DEPENDENCY
from slither.utils.output import Output, flow_description, flow_element
from slither.detectors.erc.erc20.arbitrary_send_erc20 import ArbitrarySendErc20, origin_of_from


class ArbitrarySendErc20NoPermit(AbstractDetector):
    """
    Detect when `msg.sender` is not used as `from` in transferFrom
    """

    ANALYSES = (DATA_DEPENDENCY,)

    ARGUMENT = "arbitrary-send-erc20"
    HELP = "transferFrom uses arbitrary `from`"
    IMPACT = DetectorClassification.HIGH
    CONFIDENCE = DetectorClassification.HIGH

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#arbitrary-from-in-transferfrom"

    WIKI_TITLE = "Arbitrary `from` in transferFrom"
    WIKI_DESCRIPTION = "Detect when `msg.sender` is not used as `from` in transferFrom."
    WIKI_EXPLOIT_SCENARIO = """
```solidity
    function a(address from, address to, uint256 amount) public {
        erc20.transferFrom(from, to, am);
    }
```
Alice approves this contract to spend her ERC20 tokens. Bob can call `a` and specify Alice's address as the `from` parameter in `transferFrom`, allowing him to transfer Alice's tokens to himself."""

    WIKI_RECOMMENDATION = """
Use `msg.sender` as `from` in transferFrom.
"""

    def _detect(self) -> list[Output]:
        """"""
        results: list[Output] = []

        arbitrary_sends = ArbitrarySendErc20(self.compilation_unit)
        arbitrary_sends.detect()
        for node in arbitrary_sends.no_permit_results:
            func = node.function
            info: DETECTOR_INFO = [func, " uses arbitrary from in transferFrom: ", node, "\n"]
            origin = origin_of_from(node)
            additional_fields = None
            if origin is not None:
                info += [flow_description(origin, "\t", "origin of `from`: ")]
                additional_fields = {"origin": [flow_element(origin, node)]}
            res = self.generate_result(info, additional_fields)
            results.append(res)

        return results
