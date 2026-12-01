"""The call path from an entry point to a reported node, in the step format of taint flows.

A detector that reports a node reached through internal calls (an external call in a loop
of a caller, for example) shows how the entry point gets there: each call site, and the
loop the node runs in, as `FlowStep`s (slither.analyses.dataflow.explain) with the kinds
`call` and `loop`. The text and the JSON (`additional_fields.call_path`) are those of a flow
(`flow_description`, `flow_element`), whose source is the entry point.
"""

from dataclasses import dataclass

from slither.analyses.dataflow.explain import Flow, FlowStep
from slither.core.cfg.node import Node
from slither.core.declarations import Function
from slither.utils.output import JsonDict, flow_description, flow_element


@dataclass(frozen=True)
class CallPath:
    """The steps from entry_point to a node: call sites (`call`) and loops (`loop`), in the
    order they are executed."""

    entry_point: Function
    steps: tuple[FlowStep, ...] = ()

    def call(self, call_site: Node) -> "CallPath":
        return CallPath(self.entry_point, (*self.steps, FlowStep("call", call_site)))

    def loop(self, loop: Node) -> "CallPath":
        return CallPath(self.entry_point, (*self.steps, FlowStep("loop", loop)))

    def without_last(self) -> "CallPath":
        return CallPath(self.entry_point, self.steps[:-1])

    @property
    def through_calls(self) -> bool:
        """True if the path enters another function"""
        return any(step.kind == "call" for step in self.steps)

    def _flow(self) -> Flow:
        return Flow(self.entry_point.canonical_name, self.steps)

    def description(self, indent: str = "\t") -> str:
        """The lines a finding prints under the node the path reaches"""
        return flow_description(self._flow(), indent, heading="call path from ")

    def element(self, sink: Node) -> JsonDict:
        """The path as JSON, as a flow element: source (the entry point), steps, sink"""
        return flow_element(self._flow(), sink)


def call_path_info(path: CallPath, sink: Node) -> tuple[list[str], JsonDict | None]:
    """The description lines and additional fields of a finding on sink: the path, when it
    goes through an internal call (otherwise the finding is in the entry point itself)."""
    if not path.through_calls:
        return [], None
    return [path.description()], {"call_path": path.element(sink)}
