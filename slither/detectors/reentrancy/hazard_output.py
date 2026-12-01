"""Shared reporting of the reentrancy hazards computed by slither.analyses.reentrancy."""

from collections.abc import Iterable

from slither.analyses.access_path import AccessPath, RemoteRoot, StateRoot
from slither.analyses.reentrancy.hazards import (
    CallSiteHazards,
    Target,
    reentrancy_hazards,
    state_variable_of,
)
from slither.analyses.reentrancy.state import Access, CallSiteId, EventAccess
from slither.core.cfg.node import Node, node_order_key
from slither.core.compilation_unit import SlitherCompilationUnit
from slither.core.declarations.function_contract import FunctionContract
from slither.core.variables.state_variable import StateVariable
from slither.detectors.abstract_detector import DETECTOR_INFO
from slither.slithir.operations import HighLevelCall
from slither.utils.output import Output

CallGroups = list[tuple[Node, list[Node]]]


# The trust of fixed callees, shared by the WIKI_DESCRIPTION of the reentrancy detectors
TRUSTED_CALLEES = """

A call to an address no attacker can set is no reentrancy point: an immutable or constant
address, or a variable set only in the constructor, or only by entry points that a privileged
account completes (`msg.sender == owner`), also once passed to a library (SafeERC20). A
contract the codebase creates there is analyzed
from its code instead. The trade-off: such a callee that calls back anyway is not reported,
for example a token whose transfer hooks call the receiver (ERC777, the CREAM/AMP exploit).
`--reentrancy-untrusted-fixed-callees` (`Slither(..., reentrancy_untrusted_fixed_callees=True)`)
trusts only the view calls of those addresses."""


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
        (node, sorted(inner, key=node_order_key))
        for node, inner in sorted(groups.items(), key=lambda item: node_order_key(item[0]))
    ]


def variable_name(path: AccessPath) -> str:
    """The name of the state variable a path is in, or the path's root."""
    root = path.root
    if isinstance(root, (StateRoot, RemoteRoot)):
        return root.variable.canonical_name.split(".")[-1]
    return str(root)


def variable_label(access: Access, function: FunctionContract) -> StateVariable | str:
    """The state variable of the function's contract accessed, else the variable's name."""
    variable = state_variable_of(access, function.contract)
    return variable if variable else variable_name(access.path)


def grouped_accesses(accesses: Iterable[Access]) -> list[tuple[Access, list[Access]]]:
    """The accesses grouped by variable and by node of the analyzed function, each group with
    a representative: the access whose call chain is the smallest by node_order_key. Ordered
    by variable name and representative chain."""
    groups: dict[tuple[str, Node], list[Access]] = {}
    for access in accesses:
        groups.setdefault((variable_name(access.path), access.node), []).append(access)
    representatives = [(min(members, key=_access_order), members) for members in groups.values()]
    return sorted(representatives, key=lambda group: _access_order(group[0]))


def sorted_accesses(accesses: Iterable[Access]) -> list[Access]:
    """One access per variable and node of the analyzed function (see grouped_accesses)."""
    return [representative for representative, _ in grouped_accesses(accesses)]


def sorted_events(events: Iterable[EventAccess]) -> list[EventAccess]:
    """One event per event and node of the analyzed function: the one whose call chain is the
    smallest by node_order_key, ordered by event name and chain."""
    groups: dict[tuple[str, Node], list[EventAccess]] = {}
    for event in events:
        groups.setdefault((event.event.name, event.chain[0]), []).append(event)
    representatives = [min(members, key=_event_order) for members in groups.values()]
    return sorted(representatives, key=_event_order)


def _access_order(access: Access) -> tuple[object, ...]:
    chain = [node_order_key(n) for n in access.chain]
    return (variable_name(access.path), chain, str(access.path), access.kind.value)


def _event_order(event: EventAccess) -> tuple[object, ...]:
    return (event.event.name, [node_order_key(n) for n in event.chain])


def sorted_targets(targets: Iterable[Target]) -> list[Target]:
    """One target per canonical name, ordered by name. An inherited function has a copy in
    each inheriting contract: the analyses of several contracts name different copies of
    it, and which copy, or both, ended up in a set depended on object hashes."""
    unique: dict[str, Target] = {}
    for target in targets:
        current = unique.get(target.canonical_name)
        if current is None or _copy_order(target) < _copy_order(current):
            unique[target.canonical_name] = target
    return sorted(unique.values(), key=lambda t: (str(t), t.canonical_name))


def _copy_order(target: Target) -> tuple[str, int]:
    contract = target.contract if isinstance(target, FunctionContract) else None
    name = contract.name if contract is not None else ""
    mapping = target.source_mapping
    return (name, mapping.start if mapping else 0)


def add_calls(info: DETECTOR_INFO, calls: CallGroups, eth_calls: CallGroups) -> None:
    info += ["\tExternal calls:\n"]
    add_call_groups(info, calls)
    if eth_calls and calls != eth_calls:
        info += ["\tExternal calls sending eth:\n"]
        add_call_groups(info, eth_calls)


# Token functions (ERC20, ERC721, ERC777, ERC1155, and SafeERC20's wrappers): a reentrancy
# through them is a token's (a transfer hook, a malicious token), tagged in the output
_TOKEN_FUNCTIONS = frozenset(
    {
        "transfer",
        "transferFrom",
        "approve",
        "balanceOf",
        "safeTransfer",
        "safeTransferFrom",
        "safeApprove",
        "forceApprove",
        "safeIncreaseAllowance",
        "safeDecreaseAllowance",
        "send",
        "operatorSend",
        "safeBatchTransferFrom",
    }
)
_TOKEN_TAG = " [token call]"


def is_token_call(node: Node) -> bool:
    """The node calls a token function (see _TOKEN_FUNCTIONS)."""
    return any(str(ir.function_name) in _TOKEN_FUNCTIONS for ir in node.irs_of(HighLevelCall))


def _tag(node: Node) -> str:
    return _TOKEN_TAG if is_token_call(node) else ""


def add_call_groups(info: DETECTOR_INFO, groups: CallGroups) -> None:
    for node, inner in groups:
        info += ["\t- ", node, _tag(node), "\n"]
        for other in inner:
            if other != node:
                info += ["\t\t- ", other, _tag(other), "\n"]


def add_node_chain(info: DETECTOR_INFO, chain: tuple[Node, ...]) -> None:
    info += ["\t- ", chain[0], "\n"]
    seen = {chain[0]}
    for other in chain[1:]:
        if other not in seen:
            seen.add(other)
            info += ["\t\t- ", other, "\n"]


def _call_fields(node: Node, underlying_type: str) -> dict[str, str | bool]:
    return {"underlying_type": underlying_type, "token_call": is_token_call(node)}


def add_calls_to_result(res: Output, calls: CallGroups, eth_calls: CallGroups) -> None:
    for node, inner in calls:
        res.add(node, _call_fields(node, "external_calls"))
        for other in inner:
            if other != node:
                res.add(other, _call_fields(other, "external_calls"))
    if calls != eth_calls:
        for node, inner in eth_calls:
            res.add(node, _call_fields(node, "external_calls_sending_eth"))
            for other in inner:
                if other != node:
                    res.add(other, _call_fields(other, "external_calls_sending_eth"))


def add_accesses_to_result(res: Output, accesses: list[Access], underlying_type: str) -> None:
    for access in accesses:
        name = variable_name(access.path)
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
