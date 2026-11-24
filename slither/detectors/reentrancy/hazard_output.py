"""Shared reporting of the reentrancy hazards computed by slither.analyses.reentrancy."""

from collections.abc import Iterable

from slither.analyses.reentrancy.hazards import CallSiteHazards, Target, reentrancy_hazards
from slither.analyses.reentrancy.state import Access, CallSiteId, EventAccess
from slither.analyses.reentrancy.storage import RootKind
from slither.core.cfg.node import Node
from slither.core.compilation_unit import SlitherCompilationUnit
from slither.core.declarations.function_contract import FunctionContract
from slither.core.variables.state_variable import StateVariable
from slither.detectors.abstract_detector import DETECTOR_INFO
from slither.utils.output import Output

CallGroups = list[tuple[Node, list[Node]]]


def hazards_by_function(
    compilation_unit: SlitherCompilationUnit,
) -> list[tuple[FunctionContract, list[CallSiteHazards]]]:
    """Hazards of every entry point, ordered by function name then source position."""
    result = reentrancy_hazards(compilation_unit)
    ordered = sorted(
        result.items(),
        key=lambda item: (item[0].name, item[0].canonical_name, _offset(item[0])),
    )
    return [(function, list(by_call.values())) for function, by_call in ordered]


def _offset(function: FunctionContract) -> int:
    return function.source_mapping.start if function.source_mapping else 0


def group_calls(call_ids: Iterable[CallSiteId]) -> CallGroups:
    """Group calls by their node in the analyzed function, with the nodes making the calls."""
    groups: dict[Node, set[Node]] = {}
    for call_id in call_ids:
        outer = call_id[0].node
        groups.setdefault(outer, set()).add(call_id[-1].node)
    return [
        (node, sorted(inner, key=lambda n: n.node_id))
        for node, inner in sorted(groups.items(), key=lambda item: item[0].node_id)
    ]


def variable_name(access: Access, function: FunctionContract) -> str:
    root = access.path.root
    if root.kind is RootKind.REMOTE:
        return root.name.split(".")[-1]
    if root.kind is not RootKind.VARIABLE:
        return str(root)
    contract = function.contract
    for variable in contract.state_variables:
        if variable.canonical_name == root.name and variable.name is not None:
            return variable.name
    return root.name.split(".")[-1]


def state_variable(access: Access, function: FunctionContract) -> StateVariable | None:
    root = access.path.root
    for variable in function.contract.state_variables:
        if root.kind is RootKind.VARIABLE and variable.canonical_name == root.name:
            return variable
    return None


def sorted_accesses(accesses: Iterable[Access], function: FunctionContract) -> list[Access]:
    unique: dict[tuple[str, Node, tuple[Node, ...]], Access] = {}
    for access in accesses:
        unique.setdefault((variable_name(access, function), access.node, access.chain), access)
    return sorted(
        unique.values(),
        key=lambda a: (variable_name(a, function), a.node.node_id, [n.node_id for n in a.chain]),
    )


def sorted_targets(targets: Iterable[Target]) -> list[Target]:
    return sorted(set(targets), key=str)


def add_calls(info: DETECTOR_INFO, calls: CallGroups, eth_calls: CallGroups) -> None:
    info += ["\tExternal calls:\n"]
    _add_groups(info, calls)
    if eth_calls and calls != eth_calls:
        info += ["\tExternal calls sending eth:\n"]
        _add_groups(info, eth_calls)


def _add_groups(info: DETECTOR_INFO, groups: CallGroups) -> None:
    for node, inner in groups:
        info += ["\t- ", node, "\n"]
        for other in inner:
            if other != node:
                info += ["\t\t- ", other, "\n"]


def add_node_chain(info: DETECTOR_INFO, chain: tuple[Node, ...]) -> None:
    info += ["\t- ", chain[0], "\n"]
    seen = {chain[0]}
    for other in chain[1:]:
        if other not in seen:
            seen.add(other)
            info += ["\t\t- ", other, "\n"]


def add_calls_to_result(res: Output, calls: CallGroups, eth_calls: CallGroups) -> None:
    for node, inner in calls:
        res.add(node, {"underlying_type": "external_calls"})
        for other in inner:
            if other != node:
                res.add(other, {"underlying_type": "external_calls_sending_eth"})
    if calls != eth_calls:
        for node, inner in eth_calls:
            res.add(node, {"underlying_type": "external_calls_sending_eth"})
            for other in inner:
                if other != node:
                    res.add(other, {"underlying_type": "external_calls_sending_eth"})


def add_accesses_to_result(
    res: Output, accesses: list[Access], function: FunctionContract, underlying_type: str
) -> None:
    for access in accesses:
        name = variable_name(access, function)
        seen: set[Node] = set()
        for node in access.chain:
            if node not in seen:
                seen.add(node)
                res.add(node, {"underlying_type": underlying_type, "variable_name": name})


def add_events_to_result(res: Output, events: list[EventAccess]) -> None:
    for event in events:
        seen: set[Node] = set()
        for node in event.chain:
            if node not in seen:
                seen.add(node)
                res.add(node, {"underlying_type": "event"})
