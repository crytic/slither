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
from slither.analyses.dataflow.storage_values import value_with_storage
from slither.analyses.dataflow.value_analysis import ValueDriver, value_analysis
from slither.analyses.dataflow.values import Nullness
from slither.core.cfg.node import Node, NodeType
from slither.core.declarations import Contract, Function, FunctionContract, SolidityFunction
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
            # a comparison with zero (a literal or a constant) is the zero check
            return False
        # a state variable proven non-zero in storage (set once in the constructor) is not
        # a zero the signer can match; one that is always zero is the bug itself
        stored = value_with_storage(driver, node, ir, other)
        if _nonzero(driver.value_before(node, ir, var)) or _nonzero(stored):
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
        for _, _, keys in _state_writes(node)
        for key in keys
        for part in signature
    )


def _marks_used(function: Function, contract: Contract, digests: list[object]) -> bool:
    """True if the function checks and sets a used flag whose keys the digest is all computed
    from: `require(!used[from][nonce]); used[from][nonce] = true;` with from and nonce signed.

    The entry must be set to a constant and its mapping read, so that storing a signed amount
    under the signer (`allowance[owner][spender] = value`) is not taken for replay protection.
    """
    sources: set[object] = set()
    for digest in digests:
        sources |= _sources(digest, contract)
    read = set(function.all_state_variables_read())
    for node in function.all_nodes():
        for ir, base, keys in _state_writes(node):
            if not isinstance(ir, Assignment) or not isinstance(ir.rvalue, Constant):
                continue
            if base.non_ssa_version not in read:
                continue
            if keys and all(_sources(key, contract) & sources for key in keys):
                return True
    return False


def _sources(value: object, contract: Contract) -> set[object]:
    if not isinstance(value, Variable) or isinstance(value, Constant):
        return set()
    found = {value, *get_dependencies_ssa(value, contract)}
    return {v for v in found if not isinstance(v, Constant)}


def _state_writes(node: Node) -> list[tuple[Operation, StateIRVariable, list[object]]]:
    """(write, state variable, keys) of the state entries the node writes: `m[a][b].f = x`
    gives m with keys b and a."""
    writes: dict[object, Operation] = {
        ir.lvalue: ir
        for ir in node.irs_ssa
        if isinstance(ir, OperationWithLValue)
        and not isinstance(ir, (Index, Member))
        and isinstance(ir.lvalue, ReferenceVariable)
    }
    paths: dict[object, tuple[Operation, list[object]]] = {
        lvalue: (ir, []) for lvalue, ir in writes.items()
    }
    found: list[tuple[Operation, StateIRVariable, list[object]]] = []
    for ir in reversed(node.irs_ssa):
        if not isinstance(ir, (Index, Member)) or ir.lvalue not in paths:
            continue
        write, path = paths[ir.lvalue]
        path = path + ([ir.variable_right] if isinstance(ir, Index) else [])
        base = ir.variable_left
        if isinstance(base, ReferenceVariable):
            paths[base] = (write, path)
        elif isinstance(base, StateIRVariable):
            found.append((write, base, path))
    return found


def _dependent(var: object, source: object, contract: Contract) -> bool:
    if not isinstance(var, Variable) or not isinstance(source, Variable):
        return False
    if isinstance(var, Constant) or isinstance(source, Constant):
        return False
    return is_dependent_ssa(var, source, contract)


class _Replay:
    """Signature checks without replay protection.

    A check is an ecrecover call, or a call to a verifier: an internal or library function
    whose checks take the digest from its parameters. A check is protected if its digest
    depends on state the function writes (a nonce) or if the function records the digest or
    the signature. An unprotected check in a verifier is decided at each of its call sites,
    with the arguments the caller passes.
    """

    def __init__(self) -> None:
        self._verifiers: dict[Function, tuple[frozenset[int], frozenset[int]]] = {}

    def unprotected(self, function: Function, contract: Contract) -> list[Node]:
        if _passes_digest_on(function):
            return []
        if function.view or function.pure or not _changes_state(function):
            return []
        return [
            node
            for node, digests, signature in self._checks(function)
            if not _protected(function, contract, digests, signature)
        ]

    def _checks(self, function: Function) -> list[tuple[Node, list[object], list[object]]]:
        """(node, digest values, signature values) of each check in `function`."""
        checks: list[tuple[Node, list[object], list[object]]] = []
        for node in function.nodes:
            for ir in node.irs_ssa:
                if _is_ecrecover(ir) and isinstance(ir, SolidityCall) and ir.arguments:
                    checks.append((node, [ir.arguments[0]], list(ir.arguments)))
                elif isinstance(ir, (InternalCall, LibraryCall)) and isinstance(
                    ir.function, Function
                ):
                    digest_params, signature_params = self.verifier(ir.function)
                    if not digest_params:
                        continue
                    args = list(ir.arguments)
                    digests: list[object] = [
                        args[i] for i in sorted(digest_params) if i < len(args)
                    ]
                    signature: list[object] = [
                        args[i] for i in sorted(signature_params) if i < len(args)
                    ]
                    checks.append((node, digests, signature))
        return checks

    def verifier(self, function: Function) -> tuple[frozenset[int], frozenset[int]]:
        """Indices of the parameters an unprotected check of `function` takes its digest
        and its signature from; empty unless `function` is internal or in a library."""
        known = self._verifiers.get(function)
        if known is not None:
            return known
        self._verifiers[function] = (frozenset(), frozenset())
        if not _passes_digest_on(function) or not function.is_implemented:
            return self._verifiers[function]
        digest_params: set[int] = set()
        signature_params: set[int] = set()
        contract = function.contract if isinstance(function, FunctionContract) else None
        for _, digests, signature in self._checks(function):
            if contract is not None and _protected(function, contract, digests, signature):
                continue
            digest_params |= _parameter_indices(function, digests)
            signature_params |= _parameter_indices(function, digests + signature)
        result = (frozenset(digest_params), frozenset(signature_params))
        self._verifiers[function] = result
        return result


def _passes_digest_on(function: Function) -> bool:
    if isinstance(function, FunctionContract) and function.contract_declarer.is_library:
        return True
    return function.visibility in ("internal", "private")


def _protected(
    function: Function, contract: Contract, digests: list[object], signature: list[object]
) -> bool:
    if any(_depends_on_written_state(function, digest) for digest in digests):
        return True
    if _marks_used(function, contract, digests):
        return True
    return _records_signature(function, contract, signature)


def _parameter_indices(function: Function, values: list[object]) -> set[int]:
    """Indices of the parameters of `function` that any of `values` is computed from."""
    bases: set[object] = set()
    for value in values:
        if not isinstance(value, Variable) or isinstance(value, Constant):
            continue
        for source in {value, *get_dependencies_ssa(value, function)}:
            bases.add(getattr(source, "non_ssa_version", None) or source)
    return {i for i, parameter in enumerate(function.parameters) if parameter in bases}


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
        replay = _Replay()
        reported: set[tuple[str, str]] = set()
        # Functions are analyzed in the most derived contracts, where virtual calls (a nonce
        # helper implemented by a child) resolve; an inherited function is reported once
        for contract in self.compilation_unit.contracts_derived:
            for function in contract.functions_and_modifiers:
                if not function.is_implemented:
                    continue
                for nodes, message in (
                    (
                        unchecked_uses(driver, recovered, function),
                        " uses ecrecover's result without a zero check:\n",
                    ),
                    (
                        replay.unprotected(function, contract),
                        " verifies a signature without replay protection:\n",
                    ),
                ):
                    key = (function.canonical_name, message)
                    if not nodes or key in reported:
                        continue
                    reported.add(key)
                    info: DETECTOR_INFO = [function, message]
                    for node in nodes:
                        info += ["\t- ", node, "\n"]
                    results.append(self.generate_result(info))
        return results
