"""Reporting shared by the detectors listing what happens after a reentrant call.

reentrancy-benign lists the writes after a call that were not read before it,
reentrancy-events the events emitted after a call, and reentrancy-unlimited-gas
the writes and events after send, transfer or a call with a gas stipend.
"""

from abc import abstractmethod

from slither.analyses.reentrancy.hazards import CallSiteHazards
from slither.analyses.reentrancy.state import Access, CallSiteId, EventAccess
from slither.core.cfg.node import node_order_key
from slither.core.declarations.function_contract import FunctionContract
from slither.detectors.abstract_detector import DETECTOR_INFO, AbstractDetector
from slither.detectors.reentrancy.hazard_output import (
    add_accesses_to_result,
    add_calls,
    add_calls_to_result,
    add_events_to_result,
    add_node_chain,
    group_calls,
    hazards_by_function,
    sorted_accesses,
)
from slither.utils.output import Output

Selection = tuple[set[Access], set[EventAccess]]


class AfterCallReentrancy(AbstractDetector):
    @abstractmethod
    def select(self, hazards: CallSiteHazards) -> Selection:
        """The writes and events after the call site to report."""

    def _detect(self) -> list[Output]:
        results = []
        for function, by_call in hazards_by_function(self.compilation_unit):
            writes: set[Access] = set()
            events: set[EventAccess] = set()
            calls: set[CallSiteId] = set()
            eth_calls: set[CallSiteId] = set()
            for hazards in by_call:
                selected_writes, selected_events = self.select(hazards)
                if not selected_writes and not selected_events:
                    continue
                calls.add(hazards.call_id)
                writes |= selected_writes
                events |= selected_events
                for item in (*selected_writes, *selected_events):
                    eth_calls |= hazards.eth_calls.get(item, set())
            if writes or events:
                results.append(self._result(function, writes, events, calls, eth_calls))
        return results

    def _result(
        self,
        function: FunctionContract,
        writes: set[Access],
        events: set[EventAccess],
        call_ids: set[CallSiteId],
        eth_call_ids: set[CallSiteId],
    ) -> Output:
        calls = group_calls(call_ids)
        eth_calls = group_calls(eth_call_ids)
        ordered_writes = sorted_accesses(writes)
        ordered_events = sorted(
            events, key=lambda e: (e.event.name, [node_order_key(n) for n in e.chain])
        )
        info: DETECTOR_INFO = ["Reentrancy in ", function, ":\n"]
        add_calls(info, calls, eth_calls)
        if ordered_writes:
            info += ["\tState variables written after the call(s):\n"]
            for access in ordered_writes:
                add_node_chain(info, access.chain)
        if ordered_events:
            info += ["\tEvent emitted after the call(s):\n"]
            for event in ordered_events:
                add_node_chain(info, event.chain)
        res = self.generate_result(info)
        res.add(function)
        add_calls_to_result(res, calls, eth_calls)
        add_accesses_to_result(res, ordered_writes, "variables_written")
        add_events_to_result(res, ordered_events)
        return res
