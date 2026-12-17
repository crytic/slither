"""
ERC-7562 validation reachability: banned opcodes and unverified delegatecalls.
"""

from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass, field
from typing import NamedTuple

from slither.core.cfg.node import Node
from slither.core.declarations import Contract, Function
from slither.core.declarations.function_contract import FunctionContract
from slither.detectors.abstract_detector import (
    DETECTOR_INFO,
    AbstractDetector,
    DetectorClassification,
)
from slither.slithir.operations import InternalCall, LibraryCall, LowLevelCall, SolidityCall
from slither.utils.output import Output

ENTRY_POINTS = ("validateUserOp", "validatePaymasterUserOp")
DELEGATECALL_KIND = "delegatecall"
DELEGATECALL_YUL = "delegatecall(uint256,uint256,uint256,uint256,uint256,uint256)"
_BANNED = "banned by ERC-7562 OP-011"
_STAKED_ONLY = "allowed by ERC-7562 OP-080 only if the entity is staked"

_RAW_DELEGATECALL_RE = re.compile(r"(?<![A-Za-z0-9_$])delegatecall\s*\(")

_RAW_ASM_BUILTIN_NAMES: tuple[tuple[str, str], ...] = (
    ("timestamp", "TIMESTAMP"),
    ("number", "NUMBER"),
    ("coinbase", "COINBASE"),
    ("difficulty", "PREVRANDAO"),
    ("gaslimit", "GASLIMIT"),
    ("basefee", "BASEFEE"),
    ("blobbasefee", "BLOBBASEFEE"),
    ("origin", "ORIGIN"),
    ("gasprice", "GASPRICE"),
    ("blockhash", "BLOCKHASH"),
    ("blobhash", "BLOBHASH"),
    ("selfdestruct", "SELFDESTRUCT"),
    ("suicide", "SELFDESTRUCT"),
    ("balance", "BALANCE"),
    ("selfbalance", "BALANCE"),
)


class BannedOpcode(NamedTuple):
    name: str
    rule: str


TIMESTAMP = BannedOpcode("TIMESTAMP", _BANNED)
NUMBER = BannedOpcode("NUMBER", _BANNED)
COINBASE = BannedOpcode("COINBASE", _BANNED)
PREVRANDAO = BannedOpcode("PREVRANDAO", _BANNED)
GASLIMIT = BannedOpcode("GASLIMIT", _BANNED)
BASEFEE = BannedOpcode("BASEFEE", _BANNED)
BLOBBASEFEE = BannedOpcode("BLOBBASEFEE", _BANNED)
ORIGIN = BannedOpcode("ORIGIN", _BANNED)
GASPRICE = BannedOpcode("GASPRICE", _BANNED)
BLOCKHASH = BannedOpcode("BLOCKHASH", _BANNED)
BLOBHASH = BannedOpcode("BLOBHASH", _BANNED)
SELFDESTRUCT = BannedOpcode("SELFDESTRUCT", _BANNED)
BALANCE = BannedOpcode("BALANCE", _STAKED_ONLY)

_OPCODE_BY_LABEL: dict[str, BannedOpcode] = {
    "TIMESTAMP": TIMESTAMP,
    "NUMBER": NUMBER,
    "COINBASE": COINBASE,
    "PREVRANDAO": PREVRANDAO,
    "GASLIMIT": GASLIMIT,
    "BASEFEE": BASEFEE,
    "BLOBBASEFEE": BLOBBASEFEE,
    "ORIGIN": ORIGIN,
    "GASPRICE": GASPRICE,
    "BLOCKHASH": BLOCKHASH,
    "BLOBHASH": BLOBHASH,
    "SELFDESTRUCT": SELFDESTRUCT,
    "BALANCE": BALANCE,
}

BANNED_VARIABLES: dict[str, BannedOpcode] = {
    "now": TIMESTAMP,
    "block.timestamp": TIMESTAMP,
    "block.number": NUMBER,
    "block.coinbase": COINBASE,
    "block.difficulty": PREVRANDAO,
    "block.prevrandao": PREVRANDAO,
    "block.gaslimit": GASLIMIT,
    "block.basefee": BASEFEE,
    "block.blobbasefee": BLOBBASEFEE,
    "tx.origin": ORIGIN,
    "tx.gasprice": GASPRICE,
}

BANNED_CALLS: dict[str, BannedOpcode] = {
    "blockhash(uint256)": BLOCKHASH,
    "blobhash(uint256)": BLOBHASH,
    "selfdestruct(address)": SELFDESTRUCT,
    "suicide(address)": SELFDESTRUCT,
    "balance(address)": BALANCE,
    "timestamp()": TIMESTAMP,
    "number()": NUMBER,
    "coinbase()": COINBASE,
    "difficulty()": PREVRANDAO,
    "prevrandao()": PREVRANDAO,
    "gaslimit()": GASLIMIT,
    "basefee()": BASEFEE,
    "blobbasefee()": BLOBBASEFEE,
    "origin()": ORIGIN,
    "gasprice()": GASPRICE,
    "balance(uint256)": BALANCE,
    "selfdestruct(uint256)": SELFDESTRUCT,
    "selfbalance()": BALANCE,
}


def _build_raw_asm_patterns() -> tuple[tuple[re.Pattern[str], BannedOpcode], ...]:
    patterns: list[tuple[re.Pattern[str], BannedOpcode]] = []
    for builtin, label in _RAW_ASM_BUILTIN_NAMES:
        opcode = _OPCODE_BY_LABEL[label]
        pat = re.compile(rf"(?<![A-Za-z0-9_$]){re.escape(builtin)}\s*\(")
        patterns.append((pat, opcode))
    return tuple(patterns)


_RAW_ASM_PATTERNS = _build_raw_asm_patterns()


@dataclass
class OpcodeFinding:
    entry: Function
    opcode: BannedOpcode
    contracts: list[Contract] = field(default_factory=list)
    nodes: list[Node] = field(default_factory=list)


@dataclass
class DelegatecallFinding:
    entry: Function
    contracts: list[Contract] = field(default_factory=list)
    nodes: list[Node] = field(default_factory=list)


def _is_deployable(contract: Contract) -> bool:
    if contract.is_interface or contract.is_library or contract.is_abstract:
        return False
    return contract.is_fully_implemented


def _validation_entries(contract: Contract) -> list[FunctionContract]:
    # ponytail: arity unchecked on purpose — issue #3095 matches by name only.
    return [f for f in contract.functions_entry_points if f.name in ENTRY_POINTS]


def _unique_functions(callees: list[Function]) -> list[Function]:
    seen: list[Function] = []
    for callee in callees:
        if callee not in seen:
            seen.append(callee)
    return seen


def _callees(function: Function) -> list[Function]:
    callees: list[Function] = []
    for ir in function.internal_calls:
        if isinstance(ir, InternalCall) and isinstance(ir.function, Function):
            callees.append(ir.function)
    for ir in function.library_calls:
        if isinstance(ir, LibraryCall) and isinstance(ir.function, Function):
            callees.append(ir.function)
    for modifier in function.modifiers:
        if isinstance(modifier, Function):
            callees.append(modifier)
    return _unique_functions(callees)


def _reachable_from(entry: Function) -> list[Function]:
    reachable: list[Function] = [entry]
    queue: deque[Function] = deque([entry])
    while queue:
        current = queue.popleft()
        for callee in _callees(current):
            if callee not in reachable:
                reachable.append(callee)
                queue.append(callee)
    return reachable


def _strip_asm_comments(asm: str) -> str:
    asm = re.sub(r"/\*.*?\*/", "", asm, flags=re.DOTALL)
    asm = re.sub(r"//[^\n]*", "", asm)
    return asm


def _raw_asm_opcodes(asm: str) -> list[BannedOpcode]:
    cleaned = _strip_asm_comments(asm)
    found: list[BannedOpcode] = []
    seen: set[BannedOpcode] = set()
    for pattern, opcode in _RAW_ASM_PATTERNS:
        if pattern.search(cleaned) and opcode not in seen:
            found.append(opcode)
            seen.add(opcode)
    return found


def _raw_asm_has_delegatecall(asm: str) -> bool:
    return _RAW_DELEGATECALL_RE.search(_strip_asm_comments(asm)) is not None


def _ir_delegatecall(ir: object) -> bool:
    if isinstance(ir, LowLevelCall) and ir.function_name == "delegatecall":
        return True
    if isinstance(ir, SolidityCall) and ir.function.name == DELEGATECALL_YUL:
        return True
    return False


def _banned_at_node(node: Node) -> list[BannedOpcode]:
    found: list[BannedOpcode] = []
    for variable in node.solidity_variables_read:
        opcode = BANNED_VARIABLES.get(variable.name)
        if opcode:
            found.append(opcode)
    for ir in node.solidity_calls:
        opcode = BANNED_CALLS.get(ir.function.name)
        if opcode:
            found.append(opcode)
    if isinstance(node.inline_asm, str) and not node.solidity_calls:
        found.extend(_raw_asm_opcodes(node.inline_asm))
    return found


def _unverified_nodes(function: Function) -> list[Node]:
    hits: list[Node] = []
    for node in function.nodes:
        if any(_ir_delegatecall(ir) for ir in node.irs):
            hits.append(node)
            continue
        inline = node.inline_asm
        if isinstance(inline, str) and _raw_asm_has_delegatecall(inline):
            hits.append(node)
    return hits


def _banned_uses(function: Function) -> list[tuple[Node, BannedOpcode]]:
    uses: list[tuple[Node, BannedOpcode]] = []
    for node in function.nodes:
        for opcode in _banned_at_node(node):
            uses.append((node, opcode))
    return uses


def _same_location(a: Node, b: Node) -> bool:
    return (
        a.source_mapping.filename.absolute == b.source_mapping.filename.absolute
        and a.source_mapping.start == b.source_mapping.start
    )


def _node_slot(node: Node) -> tuple[str, int]:
    return (node.function.canonical_name, node.node_id)


def _nodes_key(nodes: list[Node]) -> tuple[tuple[str, int], ...]:
    return tuple(sorted(_node_slot(n) for n in nodes))


def _append_node(nodes: list[Node], node: Node) -> None:
    if not any(_same_location(node, seen) for seen in nodes):
        nodes.append(node)


def _opcode_contract_key(
    contract: Contract, entry: FunctionContract, opcode: BannedOpcode
) -> tuple[int, str, BannedOpcode]:
    return (id(entry), entry.canonical_name, opcode)


def _delegate_contract_key(contract: Contract, entry: FunctionContract) -> tuple[int, str]:
    return (id(entry), entry.canonical_name)


def _accumulate_opcode_hits(
    hits: dict[
        tuple[int, str, BannedOpcode],
        tuple[FunctionContract, BannedOpcode, dict[Contract, list[Node]]],
    ],
    contract: Contract,
    entry: FunctionContract,
    node: Node,
    opcode: BannedOpcode,
) -> None:
    key = _opcode_contract_key(contract, entry, opcode)
    if key not in hits:
        hits[key] = (entry, opcode, {})
    _, _, by_contract = hits[key]
    nodes = by_contract.setdefault(contract, [])
    _append_node(nodes, node)


def _accumulate_delegate_hits(
    hits: dict[tuple[int, str], tuple[FunctionContract, dict[Contract, list[Node]]]],
    contract: Contract,
    entry: FunctionContract,
    node: Node,
) -> None:
    key = _delegate_contract_key(contract, entry)
    if key not in hits:
        hits[key] = (entry, {})
    _, by_contract = hits[key]
    nodes = by_contract.setdefault(contract, [])
    _append_node(nodes, node)


def _rebucket_opcode(
    hits: dict[
        tuple[int, str, BannedOpcode],
        tuple[FunctionContract, BannedOpcode, dict[Contract, list[Node]]],
    ],
) -> list[OpcodeFinding]:
    merged: dict[tuple[str, BannedOpcode, tuple[tuple[str, int], ...]], OpcodeFinding] = {}
    for entry, opcode, by_contract in hits.values():
        for contract, nodes in by_contract.items():
            if not nodes:
                continue
            bucket_key = (entry.canonical_name, opcode, _nodes_key(nodes))
            finding = merged.get(bucket_key)
            if finding is None:
                finding = OpcodeFinding(entry, opcode, [contract], list(nodes))
                merged[bucket_key] = finding
            else:
                if contract not in finding.contracts:
                    finding.contracts.append(contract)
                for node in nodes:
                    _append_node(finding.nodes, node)
    return list(merged.values())


def _rebucket_delegate(
    hits: dict[tuple[int, str], tuple[FunctionContract, dict[Contract, list[Node]]]],
) -> list[DelegatecallFinding]:
    merged: dict[tuple[str, str, tuple[tuple[str, int], ...]], DelegatecallFinding] = {}
    for entry, by_contract in hits.values():
        for contract, nodes in by_contract.items():
            if not nodes:
                continue
            bucket_key = (entry.canonical_name, DELEGATECALL_KIND, _nodes_key(nodes))
            finding = merged.get(bucket_key)
            if finding is None:
                finding = DelegatecallFinding(entry, [contract], list(nodes))
                merged[bucket_key] = finding
            else:
                if contract not in finding.contracts:
                    finding.contracts.append(contract)
                for node in nodes:
                    _append_node(finding.nodes, node)
    return list(merged.values())


def _collect_opcodes(detector: AbstractDetector) -> list[OpcodeFinding]:
    hits: dict[
        tuple[int, str, BannedOpcode],
        tuple[FunctionContract, BannedOpcode, dict[Contract, list[Node]]],
    ] = {}
    for contract in detector.compilation_unit.contracts:
        if not _is_deployable(contract):
            continue
        for entry in _validation_entries(contract):
            for function in _reachable_from(entry):
                for node, opcode in _banned_uses(function):
                    _accumulate_opcode_hits(hits, contract, entry, node, opcode)
    return _rebucket_opcode(hits)


def _collect_delegatecalls(detector: AbstractDetector) -> list[DelegatecallFinding]:
    hits: dict[tuple[int, str], tuple[FunctionContract, dict[Contract, list[Node]]]] = {}
    for contract in detector.compilation_unit.contracts:
        if not _is_deployable(contract):
            continue
        for entry in _validation_entries(contract):
            for function in _reachable_from(entry):
                for node in _unverified_nodes(function):
                    _accumulate_delegate_hits(hits, contract, entry, node)
    return _rebucket_delegate(hits)


def _opcode_result(detector: AbstractDetector, finding: OpcodeFinding) -> Output:
    contracts = ", ".join(c.name for c in finding.contracts)
    info: DETECTOR_INFO = [
        finding.entry,
        " reaches ",
        finding.opcode.name,
        " (",
        finding.opcode.rule,
        ") during validation of ",
        contracts,
        ":\n",
    ]
    for node in finding.nodes:
        info += ["\t- ", node, "\n"]
    return detector.generate_result(info)


def _delegatecall_result(detector: AbstractDetector, finding: DelegatecallFinding) -> Output:
    contracts = ", ".join(c.name for c in finding.contracts)
    info: DETECTOR_INFO = [
        finding.entry,
        " reaches an unverified external delegatecall during validation of ",
        contracts,
        " (callee not resolved in this compilation unit via low-level call or ",
        "inline assembly):\n",
    ]
    for node in finding.nodes:
        info += ["\t- ", node, "\n"]
    return detector.generate_result(info)


def _run_opcode_detect(detector: AbstractDetector) -> list[Output]:
    return [_opcode_result(detector, f) for f in _collect_opcodes(detector)]


def _run_delegatecall_detect(detector: AbstractDetector) -> list[Output]:
    return [_delegatecall_result(detector, f) for f in _collect_delegatecalls(detector)]


class ERC7562BannedOpcodes(AbstractDetector):
    """ERC-7562 banned opcodes reachable from ERC-4337 validation functions."""

    ARGUMENT = "erc7562-banned-opcodes"
    HELP = "Banned opcodes reachable from ERC-4337 validation functions"
    IMPACT = DetectorClassification.MEDIUM
    CONFIDENCE = DetectorClassification.HIGH

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#erc-7562-banned-opcodes"

    WIKI_TITLE = "ERC-7562 banned opcodes"
    WIKI_DESCRIPTION = (
        "ERC-4337 bundlers simulate validateUserOp and validatePaymasterUserOp before "
        "including a user operation and reject operations whose validation reaches "
        "ERC-7562 banned opcodes (OP-011) or BALANCE (OP-080). Nothing on-chain "
        "enforces these rules."
    )

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
contract Paymaster {
    function validatePaymasterUserOp(bytes calldata, bytes32, uint256)
        external
        returns (bytes memory context, uint256 validationData)
    {
        context = abi.encode(block.timestamp);
        validationData = 0;
    }
}
```
Validation reads block.timestamp; bundlers reject every user operation."""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = (
        "Remove banned opcodes from every path reachable from validation, including "
        "modifiers and library calls. Use validationData for time bounds and msg.sender "
        "instead of tx.origin. Stake the entity if validation must read a balance."
    )

    def _detect(self) -> list[Output]:
        return _run_opcode_detect(self)


class ERC7562UnverifiedDelegatecall(AbstractDetector):
    """Unresolved delegatecalls reachable from ERC-4337 validation functions."""

    ARGUMENT = "erc7562-unverified-delegatecall"
    HELP = "Unverified delegatecall reachable from ERC-4337 validation functions"
    IMPACT = DetectorClassification.LOW
    CONFIDENCE = DetectorClassification.LOW

    WIKI = (
        "https://github.com/crytic/slither/wiki/Detector-Documentation"
        "#erc-7562-unverified-delegatecall"
    )

    WIKI_TITLE = "ERC-7562 unverified delegatecall"
    WIKI_DESCRIPTION = (
        "Bundlers trace delegatecalls during ERC-4337 validation. Low-level "
        "delegatecall and Yul or raw inline-assembly delegatecall cannot be verified "
        "statically for ERC-7562 compliance."
    )

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
contract Account {
    function validateUserOp(bytes calldata, bytes32, uint256) external returns (uint256) {
        address(impl).delegatecall(validationData);
        return 0;
    }
}
```
Banned opcodes inside the callee cannot be ruled out without tracing past the call."""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = (
        "Avoid delegatecalls from validation, or ensure the implementation is in the "
        "same compilation unit so Slither can analyze it. Prefer in-unit library "
        "functions over low-level delegatecall."
    )

    def _detect(self) -> list[Output]:
        return _run_delegatecall_detect(self)
