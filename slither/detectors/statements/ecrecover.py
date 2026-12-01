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

from slither.analyses.dataflow.value_analysis import VALUE_ANALYSIS
from slither.analyses.data_dependency.data_dependency import DATA_DEPENDENCY
from slither.analyses.data_dependency.data_dependency import (
    get_dependencies_ssa,
    is_dependent,
    is_dependent_ssa,
)
from slither.analyses.dataflow.storage_values import value_with_storage
from slither.analyses.dataflow.value_analysis import ValueDriver, value_analysis
from slither.analyses.dataflow.values import AbstractValue, Nullness
from slither.core.cfg.node import Node, NodeType
from slither.core.declarations import (
    Contract,
    Function,
    FunctionContract,
    SolidityFunction,
    SolidityVariableComposed,
)
from slither.core.solidity_types.elementary_type import ElementaryType, Int, Uint
from slither.core.variables.state_variable import StateVariable
from slither.core.variables.variable import Variable, non_ssa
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
    Return,
    SolidityCall,
    TypeConversion,
)
from slither.slithir.operations.operation import Operation
from slither.slithir.utils.ssa_form import (
    BlockParameter,
    SSALinks,
    SSAResult,
    SSAStep,
    ssa_sequence,
)
from slither.slithir.variables import Constant, ReferenceVariable, StateIRVariable
from slither.utils.output import Output
from slither.core.declarations.binding import inline_callee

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
                if ir.lvalue is None:
                    continue
                if _is_ecrecover(ir) or self._wrapper_call(function, ir):
                    found.add(ir.lvalue)
        return self._copies(function, found)

    def _wrapper_call(self, function: Function, ir: Operation) -> bool:
        callee = inline_callee(function, ir)
        return callee is not None and self.returns_recovered(callee)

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
            links = function.ssa_links
            for node in function.nodes:
                for ir in ssa_sequence(node, links):
                    copied = _copied_values(ir, links)
                    if any(v in sources for v in copied) and isinstance(
                        ir, (OperationWithLValue, BlockParameter, SSAResult)
                    ):
                        lvalue = ir.lvalue
                        if lvalue is not None and lvalue not in sources:
                            sources.add(lvalue)
                            changed = True
        return sources


def _copied_values(ir: SSAStep, links: SSALinks) -> list[object]:
    """Values ir copies into its lvalue (any of them, for a join)"""
    if isinstance(ir, (BlockParameter, SSAResult)):
        return links.read(ir)
    if isinstance(ir, Assignment) and not isinstance(
        ir.lvalue, (ReferenceVariable, StateIRVariable)
    ):
        return [ir.rvalue]
    if isinstance(ir, TypeConversion):
        return [ir.variable]
    return []


def _nonzero(value: object) -> bool:
    return value is None or getattr(value, "nullness", None) is Nullness.NONZERO


def _unchecked_use(
    driver: ValueDriver, function: Function, node: Node, ir: Operation, var: Variable
) -> bool:
    """True if `ir` of function uses the recovered `var` in a way that needs it to be
    non-zero."""
    if isinstance(ir, Binary) and ir.type in (BinaryType.EQUAL, BinaryType.NOT_EQUAL):
        other = ir.variable_right if ir.variable_left is var else ir.variable_left
        other_value = driver.value_before(function, node, ir, other)
        if other_value is not None and other_value.singleton == 0:
            # a comparison with zero (a literal or a constant) is the zero check
            return False
        # a state variable proven non-zero in storage (set once in the constructor) is not
        # a zero the signer can match; one that is always zero is the bug itself
        stored = value_with_storage(driver, function, node, ir, other)
        if _nonzero(driver.value_before(function, node, ir, var)) or _nonzero(stored):
            return False
        # `require(owner == signer && owner != address(0))` checks the other side
        return not (
            _checked_by_condition(driver, function, node, var)
            or _checked_by_condition(driver, function, node, other)
        )
    if isinstance(ir, Call) and not isinstance(ir, (SolidityCall, EventCall)):
        return not _nonzero(driver.value_after(function, node, ir, var))
    if isinstance(ir, Assignment) and isinstance(ir.lvalue, (ReferenceVariable, StateIRVariable)):
        return not _nonzero(driver.value_before(function, node, ir, var))
    return False


def _checked_by_condition(driver: ValueDriver, function: Function, node: Node, var: object) -> bool:
    """True if the condition this comparison belongs to also proves `var` non-zero.

    The comparison may be evaluated before the zero check in the same condition, as in
    `require(signer != address(0) && signer == owner)`.
    """
    if node.contains_require_or_assert():
        last = node.irs_ssa[-1] if node.irs_ssa else None
        return last is not None and _nonzero(driver.value_after(function, node, last, var))
    if node.type in (NodeType.IF, NodeType.IFLOOP) and node.son_true is not None:
        return _nonzero(driver.value_in(function, node.son_true, var))
    return False


def unchecked_uses(driver: ValueDriver, recovered: _Recovered, function: Function) -> list[Node]:
    sources = recovered.sources(function)
    nodes: list[Node] = []
    for node in function.nodes:
        for ir in node.irs_ssa:
            used = [v for v in ir.read_variables if v in sources]
            if any(_unchecked_use(driver, function, node, ir, var) for var in used):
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
        base = non_ssa(dependency)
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
    """True if the function consumes an entry keyed only by signed values: it sets a used
    flag (`require(!used[from][nonce]); used[from][nonce] = true;`), or it increments a
    counter whose value it compares with a signed value (OpenZeppelin's keyed nonces:
    `if (nonce != _nonces[owner][key]++) revert`).

    Storing a signed amount under the signer (`allowance[owner][spender] = value`) or
    debiting a balance consumes nothing, and neither does a counter no signed value is
    compared with.
    """
    sources: set[object] = set()
    for digest in digests:
        sources |= _sources(digest, contract)
    read = set(function.all_state_variables_read())
    arguments = _arguments_of_parameters(function)
    for node in function.all_nodes():
        for ir, base, keys in _state_writes(node):
            state = base.non_ssa_version
            if state not in read or not keys:
                continue
            if not all(_flow_sources(key, contract, arguments) & sources for key in keys):
                continue
            if _sets_flag(ir):
                return True
            if _increments(ir) and _compared_with_signed(function, contract, state, sources):
                return True
    return False


def _arguments_of_parameters(function: Function) -> dict[object, list[object]]:
    """For each parameter of a function `function` calls (transitively), the arguments
    passed to it."""
    arguments: dict[object, list[object]] = {}
    for binding, node in function.all_bound_nodes():
        for ir in node.irs_ssa:
            callee = inline_callee(binding, ir)
            if callee is None or not isinstance(ir, (InternalCall, LibraryCall)):
                continue
            for parameter, argument in zip(callee.parameters, ir.arguments, strict=False):
                arguments.setdefault(parameter, []).append(argument)
    return arguments


def _flow_sources(
    value: object, contract: Contract, arguments: dict[object, list[object]]
) -> set[object]:
    """`_sources` of `value`, continued from a callee's parameters to the arguments of the
    calls to it, so that a key written in a helper traces back to what the caller signed."""
    found: set[object] = set()
    work = [value]
    while work:
        for source in _sources(work.pop(), contract):
            if source in found:
                continue
            found.add(source)
            work += arguments.get(non_ssa(source), [])
    return found


def _sets_flag(ir: Operation) -> bool:
    return isinstance(ir, Assignment) and isinstance(ir.rvalue, Constant)


def _increments(ir: Operation) -> bool:
    """`x = x + c` or `x = x - c` for a constant c (what `x++` becomes)."""
    if not isinstance(ir, Binary) or ir.type not in (BinaryType.ADDITION, BinaryType.SUBTRACTION):
        return False
    operands = (ir.variable_left, ir.variable_right)
    return ir.lvalue in operands and any(isinstance(v, Constant) for v in operands)


def _compared_with_signed(
    function: Function, contract: Contract, state: object, sources: set[object]
) -> bool:
    """True if the function compares a value read from `state` with a signed value."""
    for node in function.all_nodes():
        for ir in node.irs_ssa:
            if not isinstance(ir, Binary) or ir.type not in (
                BinaryType.EQUAL,
                BinaryType.NOT_EQUAL,
            ):
                continue
            sides = [_sources(ir.variable_left, contract), _sources(ir.variable_right, contract)]
            stored = [any(_is_version_of(v, state) for v in side) for side in sides]
            signed = [bool(side & sources) for side in sides]
            if (stored[0] and signed[1] and not stored[1]) or (
                stored[1] and signed[0] and not stored[0]
            ):
                return True
    return False


def _is_version_of(value: object, state: object) -> bool:
    return non_ssa(value) is state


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
        if not isinstance(ir, (Index, Member)) and isinstance(ir.lvalue, ReferenceVariable)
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
        trusted_caller = _restricts_caller(function)
        return [
            node
            for node, digests, signature in self._checks(function)
            if not _protected(function, contract, digests, signature)
            and not (trusted_caller and _parameter_indices(function, digests))
        ]

    def _checks(self, function: Function) -> list[tuple[Node, list[object], list[object]]]:
        """(node, digest values, signature values) of each check in `function`."""
        checks: list[tuple[Node, list[object], list[object]]] = []
        for node in function.nodes:
            for ir in node.irs_ssa:
                if _is_ecrecover(ir) and isinstance(ir, SolidityCall) and ir.arguments:
                    checks.append((node, [ir.arguments[0]], list(ir.arguments)))
                elif (callee := inline_callee(function, ir)) is not None and isinstance(
                    ir, (InternalCall, LibraryCall)
                ):
                    digest_params, signature_params = self.verifier(callee)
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


def _restricts_caller(function: Function) -> bool:
    """True if the function, its modifiers or its callees compare msg.sender (or a copy of
    it): a digest it receives from such a caller (an ERC-4337 EntryPoint, which checks the
    nonce in the user operation hash) is that caller's to protect from replay."""
    sender = SolidityVariableComposed("msg.sender")
    # all_bound_nodes reaches the modifiers and the callees, each node once, with the
    # binding it runs in
    for context, node in function.all_bound_nodes():
        for ir in node.irs:
            if not isinstance(ir, Binary) or ir.type not in (
                BinaryType.EQUAL,
                BinaryType.NOT_EQUAL,
            ):
                continue
            if any(
                read == sender
                or (isinstance(read, Variable) and is_dependent(read, sender, context))
                for read in ir.read
            ):
                return True
    return False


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
            bases.add(non_ssa(source))
    return {i for i, parameter in enumerate(function.parameters) if parameter in bases}


# secp256k1n / 2: the largest s EIP-2 accepts. For each signature (r, s, v), (r, n - s, v')
# recovers the same address, so a verifier accepting both admits a second signature.
HALF_ORDER = 0x7FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF5D576E7357A4501DDFE92F46681B20A0


def _at_most_half_order(value: AbstractValue | None) -> bool:
    return value is not None and value.high is not None and value.high <= HALF_ORDER


def _keys_or_stores(
    function: Function, contract: Contract, values: list[object], recovered: _Recovered
) -> bool:
    """True if a state write of function or of its callees is keyed by a value computed from
    values (`used[keccak256(signature)] = true`, `used[r][s]`), or stores one (`last = sig`,
    `signatures.push(sig)`). Keys and values computed from the digest only do not count: a
    second signature of the same digest hits the same entry."""
    arguments = _arguments_of_parameters(function)
    # s, and what it is computed from (the packed signature, vs)
    bases = {non_ssa(src) for v in values for src in {v, *_flow_sources(v, contract, arguments)}}
    signers = {
        non_ssa(ir.lvalue)
        for node in function.all_nodes()
        for ir in node.irs_ssa
        if ir.lvalue is not None
        and (_is_ecrecover(ir) or recovered._wrapper_call(node.function, ir))
    }

    def from_values(value: object) -> bool:
        sources = {non_ssa(src) for src in _flow_sources(value, contract, arguments)}
        # The signer (nonces[signer]++) depends on s through ecrecover, but a second
        # signature recovers the same signer
        return bool(sources & bases) and not sources & signers

    for node in function.all_nodes():
        for ir, _, keys in _state_writes(node):
            if any(from_values(key) for key in keys) or any(map(from_values, ir.read)):
                return True
        for ir in node.irs_ssa:
            if isinstance(ir.lvalue, StateIRVariable) and any(map(from_values, ir.read)):
                return True
    return False


class _Malleability:
    """Signature checks that accept a high s.

    A check is an ecrecover call, or a call to an internal or library function that passes
    the s it receives to such a check. Its s is low when the value-set analysis bounds it,
    or a conversion of it to an integer (`uint256(s) > HALF_ORDER` reverting, as in
    OpenZeppelin's ECDSA), by secp256k1n / 2 where the check runs. An internal or library
    function's s taken from its parameters is decided at each of its call sites, so the
    bound can be in the caller.
    """

    def __init__(self, driver: ValueDriver) -> None:
        self._driver = driver
        self._recovered = _Recovered()
        self._parameters: dict[Function, frozenset[int]] = {}
        self._conversions: dict[Function, list[TypeConversion]] = {}

    def exploitable(self, function: Function, contract: Contract) -> list[Node]:
        """The nodes of function whose check accepts a high s (one it does not take from a
        parameter passing it on) that function, or a function it calls, keys or stores in
        state: the second signature is then a new entry"""
        passes_on = _passes_digest_on(function)
        nodes: list[Node] = []
        for node, ir, values in self._checks(function):
            unbounded = [v for v in values if not self._low(function, node, ir, v)]
            if passes_on:
                unbounded = [v for v in unbounded if not _parameter_indices(function, [v])]
            if node in nodes or not unbounded:
                continue
            if _keys_or_stores(function, contract, unbounded, self._recovered):
                nodes.append(node)
        return nodes

    def parameters(self, function: Function) -> frozenset[int]:
        """Indices of the parameters an internal or library function passes to a check
        accepting a high s"""
        known = self._parameters.get(function)
        if known is not None:
            return known
        self._parameters[function] = frozenset()
        if not _passes_digest_on(function) or not function.is_implemented:
            return self._parameters[function]
        indices: set[int] = set()
        for node, ir, values in self._checks(function):
            unbounded = [v for v in values if not self._low(function, node, ir, v)]
            indices |= _parameter_indices(function, unbounded)
        self._parameters[function] = frozenset(indices)
        return self._parameters[function]

    def _checks(self, function: Function) -> list[tuple[Node, Operation, list[object]]]:
        """(node, operation, s values) of each check in function"""
        checks: list[tuple[Node, Operation, list[object]]] = []
        for node in function.nodes:
            for ir in node.irs_ssa:
                if _is_ecrecover(ir) and isinstance(ir, SolidityCall) and len(ir.arguments) == 4:
                    checks.append((node, ir, [ir.arguments[3]]))
                elif isinstance(ir, (InternalCall, LibraryCall)) and isinstance(
                    ir.function, Function
                ):
                    args = list(ir.arguments)
                    indices = sorted(i for i in self.parameters(ir.function) if i < len(args))
                    if indices:
                        checks.append((node, ir, [args[i] for i in indices]))
        return checks

    def _low(self, function: Function, node: Node, ir: Operation, s: object) -> bool:
        if _at_most_half_order(self._driver.value_before(function, node, ir, s)):
            return True
        return any(
            _at_most_half_order(self._driver.value_before(function, node, ir, conversion.lvalue))
            for conversion in self._integer_conversions(function)
            if conversion.variable is s
        )

    def _integer_conversions(self, function: Function) -> list[TypeConversion]:
        if function not in self._conversions:
            self._conversions[function] = [
                ir
                for node in function.nodes
                for ir in node.irs_ssa
                if isinstance(ir, TypeConversion)
                and isinstance(ir.type, ElementaryType)
                and ir.type.type in Uint + Int
            ]
        return self._conversions[function]


class Ecrecover(AbstractDetector):
    """
    Detect improper use of ecrecover
    """

    ANALYSES = (DATA_DEPENDENCY, VALUE_ANALYSIS)

    ARGUMENT = "ecrecover"
    HELP = "ecrecover result used without a zero check, or signature without replay protection"
    IMPACT = DetectorClassification.MEDIUM
    CONFIDENCE = DetectorClassification.MEDIUM

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#ecrecover"
    WIKI_TITLE = "Improper use of ecrecover"
    WIKI_DESCRIPTION = (
        "`ecrecover` returns `address(0)` for an invalid signature. The detector reports "
        "uses of the recovered address (a comparison, a storage write, a call argument) "
        "where the value-set analysis cannot prove it non-zero. Comparing it with a state "
        "variable that every write and the constructor keep non-zero (an owner set from "
        "`msg.sender`) is safe; comparing it with one that may be unset is not.\n\n"
        "It also reports state-changing functions that verify a signature, directly or "
        "through internal and library verifiers (decided at each call site), without replay "
        "protection: the signed digest must depend on state the function updates (a nonce), "
        "or the function must consume an entry keyed by signed values (a used flag set to a "
        "constant, or a counter it increments and compares with a signed nonce), or record "
        "the digest or the signature. A digest received by a function restricted to one "
        "caller (an ERC-4337 entry point) is left to that caller."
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


class EcrecoverMalleable(AbstractDetector):
    """
    Detect signature checks that accept malleable (high s) signatures
    """

    ANALYSES = (VALUE_ANALYSIS,)

    ARGUMENT = "ecrecover-malleable"
    HELP = "Malleable signatures (s above secp256k1n / 2) accepted where the signature is a key"
    IMPACT = DetectorClassification.MEDIUM
    CONFIDENCE = DetectorClassification.MEDIUM

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#ecrecover-malleable"
    WIKI_TITLE = "Malleable ecrecover signatures used as keys"
    WIKI_DESCRIPTION = (
        "For each valid signature `(r, s, v)`, `(r, secp256k1n - s, v ^ 1)` recovers the same "
        "address. `ecrecover` accepts both, unlike transactions, which EIP-2 restricts to "
        "`s <= secp256k1n / 2`. A contract that identifies a signature by its bytes accepts "
        "the second signature as a new one.\n\n"
        "The detector reports an `ecrecover` call whose `s` the value-set analysis does not "
        "bound by `secp256k1n / 2` where the call runs (the bound on `s` or on its conversion "
        "to an integer: `if (uint256(s) > 0x7FFF...20A0) revert`), when the function or a "
        "function it calls writes state keyed by a value computed from `s` or from what `s` is "
        "computed from (`used[keccak256(signature)]`, `used[r][s]`), or stores such a value. "
        "Keys computed from the digest or from the recovered signer (a nonce of the signer, a "
        "nonce in the digest, a used-digest set) are not reported: a second signature of the "
        "same digest hits the same entry.\n\n"
        "An internal or library function passing its `s` parameter to `ecrecover` is decided "
        "at each call site, so a check in the caller counts. OpenZeppelin's ECDSA checks `s` "
        "and is not reported; solady's ECDSA calls the precompile from assembly, does not check "
        "`s` (by design, see its documentation) and is not reported either. A check against a "
        "file-level constant is not seen: the value-set analysis does not fold those."
    )

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
contract Claims {
    mapping(bytes => bool) claimed;
    address signer;
    function claim(uint amount, bytes32 r, bytes32 s, uint8 v) external {
        bytes memory signature = abi.encodePacked(r, s, v);
        require(!claimed[signature]);
        claimed[signature] = true;
        bytes32 digest = keccak256(abi.encode(msg.sender, amount));
        require(ecrecover(digest, v, r, s) == signer);
        payable(msg.sender).transfer(amount);
    }
}
```
Bob claims once, then claims again with `(r, secp256k1n - s, v ^ 1)`: a different signature for
the same digest, which `claimed` has not seen."""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = (
        "Reject `s > secp256k1n / 2` "
        "(`0x7FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF5D576E7357A4501DDFE92F46681B20A0`), "
        "or use OpenZeppelin's ECDSA. Identify signed messages by their digest or a nonce, "
        "not by the signature's bytes."
    )

    def _detect(self) -> list[Output]:
        results = []
        malleability = _Malleability(value_analysis(self.compilation_unit))
        reported: set[str] = set()
        # As for Ecrecover: in the most derived contracts, an inherited function once
        for contract in self.compilation_unit.contracts_derived:
            for function in contract.functions_and_modifiers:
                if not function.is_implemented or function.canonical_name in reported:
                    continue
                nodes = malleability.exploitable(function, contract)
                if not nodes:
                    continue
                reported.add(function.canonical_name)
                info: DETECTOR_INFO = [
                    function,
                    " accepts malleable signatures (s is not checked to be at most "
                    "secp256k1n / 2) and keys or stores them:\n",
                ]
                for node in nodes:
                    info += ["\t- ", node, "\n"]
                results.append(self.generate_result(info))
        return results
