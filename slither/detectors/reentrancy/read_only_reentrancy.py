"""
Read-only reentrancy: during an external call, a view function exposes a state
variable whose update is still pending (see slither.analyses.reentrancy)
"""

from slither.analyses.reentrancy.hazards import REENTRANCY_HAZARDS
from slither.analyses.reentrancy.hazards import Target
from slither.analyses.reentrancy.state import Access, CallSiteId
from slither.core.declarations.function_contract import FunctionContract
from slither.detectors.abstract_detector import (
    DETECTOR_INFO,
    AbstractDetector,
    DetectorClassification,
)
from slither.detectors.reentrancy.hazard_output import (
    add_accesses_to_result,
    add_calls,
    add_calls_to_result,
    add_node_chain,
    group_calls,
    hazards_by_function,
    grouped_accesses,
    sorted_targets,
    variable_label,
)
from slither.utils.output import Output
from slither.detectors.reentrancy.hazard_output import TRUSTED_CALLEES


class ReadOnlyReentrancy(AbstractDetector):
    ANALYSES = (REENTRANCY_HAZARDS,)
    ARGUMENT = "read-only-reentrancy"
    HELP = "View functions returning state whose update is pending during an external call"
    IMPACT = DetectorClassification.MEDIUM
    CONFIDENCE = DetectorClassification.MEDIUM

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#read-only-reentrancy"

    WIKI_TITLE = "Read-only reentrancy"

    # region wiki_description
    WIKI_DESCRIPTION = (
        """
Detects state variables that a function reads before an external call and writes after it,
while view functions (or public getters) of the contract return them. During the call, the
contract cannot be reentered to change state (for example, every state-changing function is
protected by a reentrancy lock), but other protocols calling the view functions observe a
stale value. Reentrancies exploitable through state-changing functions are reported by
`reentrancy-eth` and `reentrancy-no-eth` instead."""
        + TRUSTED_CALLEES
    )
    # endregion wiki_description

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
contract Pool is ReentrancyGuard {
    uint256 public totalSupply;
    uint256 public reserve;

    function price() external view returns (uint256) {
        return reserve * 1e18 / totalSupply;
    }

    function withdraw(uint256 shares) external nonReentrant {
        uint256 amount = shares * reserve / totalSupply;
        totalSupply -= shares;
        (bool ok, ) = msg.sender.call{value: amount}("");
        require(ok);
        reserve -= amount;
    }
}
```
During the call in `withdraw`, `totalSupply` is already decreased but `reserve` is not,
so `price()` is inflated. A lending protocol using `price()` as an oracle can be drained by
calling it from the receive function."""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = """Update all the state before the external call, or make the view
functions revert while the reentrancy lock is held."""

    STANDARD_JSON = False

    def _detect(self) -> list[Output]:
        results = []
        for function, by_call in hazards_by_function(self.compilation_unit):
            writes: dict[Access, set[Target]] = {}
            calls: set[CallSiteId] = set()
            for hazards in by_call:
                for access, viewers in hazards.read_only.items():
                    writes.setdefault(access, set()).update(viewers)
                    calls.add(hazards.call_id)
            if writes:
                results.append(self._result(function, writes, calls))
        return results

    def _result(
        self,
        function: FunctionContract,
        writes: dict[Access, set[Target]],
        call_ids: set[CallSiteId],
    ) -> Output:
        calls = group_calls(call_ids)
        accesses = grouped_accesses(writes)
        info: DETECTOR_INFO = ["Read-only reentrancy in ", function, ":\n"]
        add_calls(info, calls, [])
        info += ["\tState variables written after the call(s):\n"]
        for access, members in accesses:
            add_node_chain(info, access.chain)
            info += ["\t", variable_label(access, function)]
            info += [" can be read during the call(s) by:\n"]
            for viewer in sorted_targets(v for member in members for v in writes[member]):
                info += ["\t- ", viewer, "\n"]
        res = self.generate_result(info)
        res.add(function)
        add_calls_to_result(res, calls, [])
        add_accesses_to_result(res, [access for access, _ in accesses], "variables_written")
        return res
