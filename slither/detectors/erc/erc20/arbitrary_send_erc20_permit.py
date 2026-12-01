from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.analyses.data_dependency.data_dependency import DATA_DEPENDENCY
from slither.utils.output import Output, flow_description, flow_element
from slither.detectors.erc.erc20.arbitrary_send_erc20 import ArbitrarySendErc20, origin_of_from


class ArbitrarySendErc20Permit(AbstractDetector):
    """
    Detect when `msg.sender` is not used as `from` in transferFrom along with the use of permit.
    """

    ANALYSES = (DATA_DEPENDENCY,)

    ARGUMENT = "arbitrary-send-erc20-permit"
    HELP = "transferFrom uses arbitrary from with permit"
    IMPACT = DetectorClassification.HIGH
    CONFIDENCE = DetectorClassification.MEDIUM

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#arbitrary-from-in-transferfrom-used-with-permit"

    WIKI_TITLE = "Arbitrary `from` in transferFrom used with permit"
    WIKI_DESCRIPTION = (
        "Detect when `msg.sender` is not used as `from` in transferFrom and permit is used."
    )
    WIKI_EXPLOIT_SCENARIO = """
```solidity
    function bad(address from, uint256 value, uint256 deadline, uint8 v, bytes32 r, bytes32 s, address to) public {
        erc20.permit(from, address(this), value, deadline, v, r, s);
        erc20.transferFrom(from, to, value);
    }
```
If an ERC20 token does not implement permit and has a fallback function e.g. WETH, transferFrom allows an attacker to transfer all tokens approved for this contract."""

    WIKI_RECOMMENDATION = """
Ensure that the underlying ERC20 token correctly implements a permit function.
"""

    def _detect(self) -> list[Output]:
        """"""
        results: list[Output] = []

        arbitrary_sends = ArbitrarySendErc20(self.compilation_unit)
        arbitrary_sends.detect()
        for node in arbitrary_sends.permit_results:
            func = node.function
            info: DETECTOR_INFO = [
                func,
                " uses arbitrary from in transferFrom in combination with permit: ",
                node,
                "\n",
            ]
            origin = origin_of_from(node)
            additional_fields = None
            if origin is not None:
                info += [flow_description(origin, "\t", "origin of `from`: ")]
                additional_fields = {"origin": [flow_element(origin, node)]}
            res = self.generate_result(info, additional_fields)
            results.append(res)

        return results
