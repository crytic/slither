"""Reporting shared by reentrancy-eth and reentrancy-no-eth.

Both report the state inconsistencies found by slither.analyses.reentrancy:
a storage slot read before an external call and written after it, while a
reentrant call can access it. reentrancy-eth also reports a slot read before and
after the call to compute a payment while a reentrant call can write it.
"""

from slither.analyses.reentrancy.hazards import REENTRANCY_HAZARDS
from slither.analyses.reentrancy.effects import classify_call
from slither.analyses.reentrancy.hazards import CallSiteHazards, Target
from slither.analyses.reentrancy.state import Access, CallSiteId
from slither.core.declarations.function_contract import FunctionContract
from slither.detectors.abstract_detector import DETECTOR_INFO, AbstractDetector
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


def _feeds_eth(access: Access) -> bool:
    flags = [classify_call(ir) for ir in access.chain[-1].irs]
    return any(f is not None and f.sends_eth for f in flags)


class StaleStateFindings:
    """Hazards of one function, keeping those that send ether or those that do not."""

    def __init__(self, hazards: list[CallSiteHazards], sends_eth: bool) -> None:
        self.writes: dict[Access, set[Target]] = {}
        self.reads: dict[Access, set[Target]] = {}
        self.calls: set[CallSiteId] = set()
        self.eth_calls: set[CallSiteId] = set()
        for hazard in hazards:
            self._add(hazard, sends_eth)

    def _add(self, hazard: CallSiteHazards, sends_eth: bool) -> None:
        for write, targets in hazard.stale_writes.items():
            eth = hazard.eth_calls.get(write, set())
            if bool(eth) is sends_eth:
                self.writes.setdefault(write, set()).update(targets)
                self.calls.add(hazard.call_id)
                self.eth_calls |= eth
        for read, writers in hazard.destructive_reads.items():
            # A destructive read is a hazard when it computes a payment: an ether transfer
            if sends_eth and _feeds_eth(read):
                self.reads.setdefault(read, set()).update(writers)
                self.calls.add(hazard.call_id)
                if hazard.info.flags.sends_eth:
                    self.eth_calls.add(hazard.call_id)

    def __bool__(self) -> bool:
        return bool(self.writes or self.reads)


class StaleStateReentrancy(AbstractDetector):
    """Base of reentrancy-eth and reentrancy-no-eth."""

    ANALYSES = (REENTRANCY_HAZARDS,)

    SENDS_ETH = False

    def _detect(self) -> list[Output]:
        results = []
        for function, hazards in hazards_by_function(self.compilation_unit):
            findings = StaleStateFindings(hazards, self.SENDS_ETH)
            if findings:
                results.append(self._result(function, findings))
        return results

    def _result(self, function: FunctionContract, findings: StaleStateFindings) -> Output:
        calls = group_calls(findings.calls)
        eth_calls = group_calls(findings.eth_calls)
        writes = grouped_accesses(findings.writes)
        reads = grouped_accesses(findings.reads)
        info: DETECTOR_INFO = ["Reentrancy in ", function, ":\n"]
        add_calls(info, calls, eth_calls)
        if writes:
            info += ["\tState variables written after the call(s):\n"]
            self._add_accesses(info, function, writes, findings.writes, "used")
        if reads:
            info += ["\tState variables read before and after the call(s):\n"]
            self._add_accesses(info, function, reads, findings.reads, "written")
        res = self.generate_result(info)
        res.add(function)
        add_calls_to_result(res, calls, eth_calls)
        add_accesses_to_result(res, [access for access, _ in writes], "variables_written")
        add_accesses_to_result(res, [access for access, _ in reads], "variables_read")
        return res

    @staticmethod
    def _add_accesses(
        info: DETECTOR_INFO,
        function: FunctionContract,
        accesses: list[tuple[Access, list[Access]]],
        targets: dict[Access, set[Target]],
        verb: str,
    ) -> None:
        """Each access with one call chain, and the reentrant functions of any of its chains."""
        for access, members in accesses:
            add_node_chain(info, access.chain)
            cross = sorted_targets(t for member in members for t in targets[member])
            if not cross:
                continue
            info += ["\t", variable_label(access, function)]
            info += [f" can be {verb} in cross function reentrancies:\n"]
            for target in cross:
                info += ["\t- ", target, "\n"]
