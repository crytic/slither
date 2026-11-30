"""
Detect ecrecover results that are used without excluding the zero address, and
signatures verified without replay protection.

`ecrecover` returns `address(0)` for an invalid signature. Comparing that result with
an address that may itself be zero (an unset owner, a default mapping entry), storing
it or passing it on lets any invalid signature pass. The value-set analysis decides
whether the recovered address is proven non-zero at each use, following checks in
modifiers and internal helpers and results returned by internal wrappers.

A signature that authorizes a state change can be replayed unless the signed digest
includes state the function updates (a nonce) or the function records the digest or
signature as used.
"""

from slither.analyses.data_dependency.data_dependency import get_dependencies_ssa, is_dependent_ssa
from slither.analyses.dataflow.value_analysis import ValueDriver, value_analysis
from slither.analyses.dataflow.values import Nullness
from slither.core.cfg.node import Node, NodeType
from slither.core.declarations import Contract, Function, SolidityFunction
from slither.core.variables.state_variable import StateVariable
from slither.core.variables.variable import Variable
from slither.detectors.abstract_detector import (
    DETECTOR_INFO,
    AbstractDetector,
    DetectorClassification,
)
from slither.slithir.operations import (
    Assignment,
    Binary,
    BinaryType,
    Call,
    EventCall,
    Index,
    InternalCall,
    LibraryCall,
    Member,
    OperationWithLValue,
    Phi,
    Return,
    SolidityCall,
    TypeConversion,
)
from slither.slithir.operations.operation import Operation
from slither.slithir.utils.ssa_form import BlockParameter, SSAStep, ssa_sequence
from slither.slithir.variables import Constant, ReferenceVariable, StateIRVariable
from slither.utils.output import Output

ECRECOVER = SolidityFunction("ecrecover(bytes32,uint8,bytes32,bytes32)")


def _is_ecrecover(ir: Operation) -> bool:
    return isinstance(ir, SolidityCall) and ir.function == ECRECOVER


class _Recovered:
    """SSA variables holding a recovered address, per function (copies included)."""

    def __init__(self) -> None:
        self._returns: dict[Function, bool] = {}

    def sources(self, function: Function) -> set[Variable]:
        found: set[Variable] = set()
        for node in function.nodes:
            for ir in node.irs_ssa:
                if not isinstance(ir, OperationWithLValue) or ir.lvalue is None:
                    continue
                if _is_ecrecover(ir) or self._wrapper_call(ir):
                    found.add(ir.lvalue)
        return self._copies(function, found)

    def _wrapper_call(self, ir: Operation) -> bool:
        callee = ir.function if isinstance(ir, (InternalCall, LibraryCall)) else None
        return isinstance(callee, Function) and self.returns_recovered(callee)

    def returns_recovered(self, function: Function) -> bool:
        if function in self._returns:
            return self._returns[function]
        self._returns[function] = False
        sources = self.sources(function)
        result = any(
            isinstance(ir, Return) and any(v in sources for v in ir.values)
            for node in function.nodes
            for ir in node.irs_ssa
        )
        self._returns[function] = result
        return result

    @staticmethod
    def _copies(function: Function, sources: set[Variable]) -> set[Variable]:
        changed = True
        while changed:
            changed = False
            for node in function.nodes:
                for ir in ssa_sequence(node):
                    copied = _copied_values(ir)
                    if any(v in sources for v in copied) and isinstance(
                        ir, (OperationWithLValue, BlockParameter)
                    ):
                        lvalue = ir.lvalue
                        if lvalue is not None and lvalue not in sources:
                            sources.add(lvalue)
                            changed = True
        return sources


def _copied_values(ir: SSAStep) -> list[object]:
    """Values ir copies into its lvalue (any of them, for a join)"""
    if isinstance(ir, BlockParameter):
        return list(ir.read)
    if isinstance(ir, Assignment) and not isinstance(
        ir.lvalue, (ReferenceVariable, StateIRVariable)
    ):
        return [ir.rvalue]
    if isinstance(ir, TypeConversion):
        return [ir.variable]
    if isinstance(ir, Phi):
        return list(ir.read)
    return []


def _nonzero(value: object) -> bool:
    return value is None or getattr(value, "nullness", None) is Nullness.NONZERO


def _unchecked_use(driver: ValueDriver, node: Node, ir: Operation, var: Variable) -> bool:
    """True if `ir` uses the recovered `var` in a way that needs it to be non-zero."""
    if isinstance(ir, Binary) and ir.type in (BinaryType.EQUAL, BinaryType.NOT_EQUAL):
        other = ir.variable_right if ir.variable_left is var else ir.variable_left
        other_value = driver.value_before(node, ir, other)
        if other_value is not None and other_value.singleton == 0:
            return False
        if _nonzero(driver.value_before(node, ir, var)) or _nonzero(other_value):
            return False
        return not _checked_by_condition(driver, node, var)
    if isinstance(ir, Call) and not isinstance(ir, (SolidityCall, EventCall)):
        return not _nonzero(driver.value_after(node, ir, var))
    if isinstance(ir, Assignment) and isinstance(ir.lvalue, (ReferenceVariable, StateIRVariable)):
        return not _nonzero(driver.value_before(node, ir, var))
    return False


def _checked_by_condition(driver: ValueDriver, node: Node, var: Variable) -> bool:
    """True if the condition this comparison belongs to also proves `var` non-zero.

    The comparison may be evaluated before the zero check in the same condition, as in
    `require(signer != address(0) && signer == owner)`.
    """
    if node.contains_require_or_assert():
        last = node.irs_ssa[-1] if node.irs_ssa else None
        return last is not None and _nonzero(driver.value_after(node, last, var))
    if node.type in (NodeType.IF, NodeType.IFLOOP) and node.son_true is not None:
        return _nonzero(driver.value_in(node.son_true, var))
    return False


def unchecked_uses(driver: ValueDriver, recovered: _Recovered, function: Function) -> list[Node]:
    sources = recovered.sources(function)
    nodes: list[Node] = []
    for node in function.nodes:
        for ir in node.irs_ssa:
            used = [v for v in ir.read if isinstance(v, Variable) and v in sources]
            if any(_unchecked_use(driver, node, ir, var) for var in used):
                nodes.append(node)
                break
    return nodes


def _ecrecover_calls(function: Function) -> list[tuple[Node, SolidityCall]]:
    return [
        (node, ir)
        for node in function.nodes
        for ir in node.irs_ssa
        if isinstance(ir, SolidityCall) and _is_ecrecover(ir)
    ]


def _changes_state(function: Function) -> bool:
    return (
        bool(function.all_state_variables_written())
        or bool(function.all_low_level_calls())
        or function.can_send_eth()
    )


def _depends_on_written_state(function: Function, digest: object) -> bool:
    written = set(function.all_state_variables_written())
    if not isinstance(digest, Variable) or isinstance(digest, Constant):
        return False
    for dependency in get_dependencies_ssa(digest, function):
        base = getattr(dependency, "non_ssa_version", None)
        if isinstance(base, StateVariable) and base in written:
            return True
    return False


def _records_signature(function: Function, contract: Contract, signature: list[object]) -> bool:
    """True if the function writes a state entry keyed by the digest or the signature."""
    return any(
        key is part or _dependent(key, part, contract)
        for node in function.all_nodes()
        for key in _written_state_keys(node)
        for part in signature
    )


def _written_state_keys(node: Node) -> list[object]:
    """Keys of the state entries the node writes: `m[a][b].f = x` gives b and a."""
    paths: dict[object, list[object]] = {
        ir.lvalue: []
        for ir in node.irs_ssa
        if isinstance(ir, OperationWithLValue)
        and not isinstance(ir, (Index, Member))
        and isinstance(ir.lvalue, ReferenceVariable)
    }
    keys: list[object] = []
    for ir in reversed(node.irs_ssa):
        if not isinstance(ir, (Index, Member)) or ir.lvalue not in paths:
            continue
        path = paths[ir.lvalue] + ([ir.variable_right] if isinstance(ir, Index) else [])
        base = ir.variable_left
        if isinstance(base, ReferenceVariable):
            paths[base] = path
        elif isinstance(base, StateIRVariable):
            keys += path
    return keys


def _dependent(var: object, source: object, contract: Contract) -> bool:
    if not isinstance(var, Variable) or not isinstance(source, Variable):
        return False
    if isinstance(var, Constant) or isinstance(source, Constant):
        return False
    return is_dependent_ssa(var, source, contract)


def lacks_replay_protection(function: Function, contract: Contract) -> list[Node]:
    if function.view or function.pure or not _changes_state(function):
        return []
    nodes = []
    for node, ir in _ecrecover_calls(function):
        digest = ir.arguments[0] if ir.arguments else None
        signature: list[object] = list(ir.arguments)
        if _depends_on_written_state(function, digest):
            continue
        if _records_signature(function, contract, signature):
            continue
        nodes.append(node)
    return nodes


class Ecrecover(AbstractDetector):
    """
    Detect improper use of ecrecover
    """

    ARGUMENT = "ecrecover"
    HELP = "ecrecover result used without a zero check, or signature without replay protection"
    IMPACT = DetectorClassification.MEDIUM
    CONFIDENCE = DetectorClassification.MEDIUM

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#ecrecover"
    WIKI_TITLE = "Improper use of ecrecover"
    WIKI_DESCRIPTION = (
        "`ecrecover` returns `address(0)` for an invalid signature. The detector reports "
        "uses of the recovered address (comparisons with an address that may be zero, "
        "storage writes, call arguments) where the analysis cannot prove it non-zero, and "
        "state-changing functions whose signed digest neither includes state the function "
        "updates (a nonce) nor is recorded as used."
    )

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
contract Vault {
    address owner;
    function withdraw(uint amount, uint8 v, bytes32 r, bytes32 s) external {
        bytes32 digest = keccak256(abi.encode(amount));
        require(ecrecover(digest, v, r, s) == owner);
        payable(msg.sender).transfer(amount);
    }
}
```
While `owner` is unset, any invalid signature recovers `address(0)` and passes the
check. Once the owner signs a withdrawal, Bob replays the same signature to drain the
vault, because the digest contains no nonce."""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = (
        "Require the recovered address to be non-zero (or use OpenZeppelin's ECDSA), include "
        "a nonce that is incremented on use in the signed data, or record used digests."
    )

    def _detect(self) -> list[Output]:
        results = []
        driver = value_analysis(self.compilation_unit)
        recovered = _Recovered()
        for contract in self.compilation_unit.contracts:
            for function in contract.functions_and_modifiers_declared:
                if not function.is_implemented:
                    continue
                for nodes, message in (
                    (
                        unchecked_uses(driver, recovered, function),
                        " uses ecrecover's result without a zero check:\n",
                    ),
                    (
                        lacks_replay_protection(function, contract),
                        " verifies a signature without replay protection:\n",
                    ),
                ):
                    if nodes:
                        info: DETECTOR_INFO = [function, message]
                        for node in nodes:
                            info += ["\t- ", node, "\n"]
                        results.append(self.generate_result(info))
        return results
