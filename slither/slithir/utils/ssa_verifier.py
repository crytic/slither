"""
Structural verifier for SlithIR SSA.

The verifier checks, for one function at a time:

- every SSA variable is defined at most once (multiple-definitions);
- every use is dominated by its definition (use-not-dominated) and refers
  to a version that exists (undefined-version);
- every use of a local or state variable reads the version that reaches it
  (stale-version) and never a point where several versions reach without a
  block parameter (missing-merge); a result of an operation (Operation.ssa_results)
  uses the version before the operation, and a state result's sources are versions
  of other functions;
- every block argument is the version that reaches the end of its predecessor
  (block-argument);
- locals belong to the function that uses them (foreign-local).

Definitions are the block parameters, the lvalues of the operations and their results,
in the order of slither.slithir.utils.ssa_form.ssa_sequence (a WEAK result before its
operation, the others after).

Every version read must be defined in the function: the parameters are the entry
block's parameters (version 0), and so are the state variables read at entry. Version 0
of another local is its zero value, defined at entry and by its declarations without
value.

The verifier also checks the merges against classic reaching definitions computed on
the non-SSA IR (reaching-definitions, slither.slithir.utils.ssa_reaching).

On the exceptional edges of a TRY node (to its catch clauses) the try call
reverted: the state results of the call do not reach the clauses.
"""

from dataclasses import dataclass

from slither.core.cfg.node import Node, NodeType
from slither.slithir.utils.ssa_builder import dedup, is_store
from slither.slithir.utils.ssa_form import BlockParameter, SSAStep, ssa_sequence
from slither.slithir.utils.ssa_reaching import check_reaching_definitions
from slither.utils.utils import unroll
from slither.core.declarations.function import Function
from slither.slithir.operations import (
    HighLevelCall,
    InternalDynamicCall,
    NewContract,
    Operation,
    OperationWithLValue,
    ResultKind,
    SSAResult,
)
from slither.slithir.variables import (
    LocalIRVariable,
    ReferenceVariable,
    StateIRVariable,
    TemporaryVariable,
    TupleVariable,
)

# A variable family: one non-SSA variable, identified by kind, object identity and name
Family = tuple[str, int, str]
# A version of a family
VersionKey = tuple[Family, int]
# Reaching versions per family (absent family = version 0)
ReachState = dict[Family, frozenset[int]]
SSAVariable = LocalIRVariable | StateIRVariable

_INITIAL: frozenset[int] = frozenset({0})


@dataclass(frozen=True)
class SSAViolation:
    kind: str
    function: str
    node: str
    message: str

    def __str__(self) -> str:
        return f"[{self.kind}] {self.function} @ {self.node}: {self.message}"


def _family(variable: object) -> Family | None:
    if isinstance(variable, LocalIRVariable):
        return ("local", id(variable.non_ssa_version), variable.name or "")
    if isinstance(variable, StateIRVariable):
        return ("state", id(variable.non_ssa_version), variable.canonical_name)
    return None


def _version_key(variable: object) -> VersionKey | None:
    if isinstance(variable, (LocalIRVariable, StateIRVariable)):
        family = _family(variable)
        assert family is not None
        return (family, variable.index)
    if isinstance(variable, TemporaryVariable):
        return (("tmp", 0, ""), int(variable.index))
    if isinstance(variable, ReferenceVariable):
        return (("ref", 0, ""), int(variable.index))
    if isinstance(variable, TupleVariable):
        return (("tuple", 0, ""), int(variable.index))
    return None


def _defined_lvalue(ir: SSAStep) -> object | None:
    """The variable a step defines (stores through references define nothing: the version
    they write is their WEAK result)"""
    if isinstance(ir, (BlockParameter, SSAResult)):
        return ir.lvalue
    if not isinstance(ir, OperationWithLValue) or is_store(ir):
        return None
    return ir.lvalue


def _defined_version(ir: SSAStep) -> tuple[Family, int] | None:
    defined = _defined_lvalue(ir)
    if isinstance(defined, (LocalIRVariable, StateIRVariable)):
        return _defined_version_of(defined)
    return None


def _defined_version_of(variable: SSAVariable) -> tuple[Family, int]:
    family = _family(variable)
    assert family is not None
    return (family, variable.index)


class _FunctionVerifier:
    def __init__(self, function: Function) -> None:
        self._function = function
        self._violations: list[SSAViolation] = []
        self._nodes = self._reachable_nodes()
        self._reachable = set(self._nodes)
        self._dominators = self._compute_dominators()
        # version -> (node, position in irs_ssa)
        self._defs: dict[VersionKey, tuple[Node, int]] = {}
        self._reach_in: dict[Node, ReachState] = {}
        self._reach_out: dict[Node, ReachState] = {}
        # For TRY nodes: the state reaching the catch clauses (the try call reverted)
        self._reach_out_reverted: dict[Node, ReachState] = {}
        # The block parameters, operations and results of each node, in order
        self._steps: dict[Node, list[SSAStep]] = {
            node: list(ssa_sequence(node)) for node in self._nodes
        }

    def _report(self, kind: str, node: Node, message: str) -> None:
        name = self._function.canonical_name
        self._violations.append(SSAViolation(kind, name, str(node), message))

    def _reachable_nodes(self) -> list[Node]:
        entry = self._function.entry_point
        if entry is None:
            return []
        order: list[Node] = []
        seen = {entry}
        worklist = [entry]
        while worklist:
            node = worklist.pop()
            order.append(node)
            for son in node.sons:
                if son not in seen:
                    seen.add(son)
                    worklist.append(son)
        return order

    def _fathers(self, node: Node) -> list[Node]:
        return [father for father in node.fathers if father in self._reachable]

    def _compute_dominators(self) -> dict[Node, set[Node]]:
        nodes = self._nodes
        if not nodes:
            return {}
        dominators: dict[Node, set[Node]] = {node: set(nodes) for node in nodes}
        dominators[nodes[0]] = {nodes[0]}
        changed = True
        while changed:
            changed = False
            for node in nodes[1:]:
                fathers = self._fathers(node)
                new = set.intersection(*(dominators[f] for f in fathers)) | {node}
                if new != dominators[node]:
                    dominators[node] = new
                    changed = True
        return dominators

    def run(self) -> list[SSAViolation]:
        self._collect_definitions()
        self._compute_reaching_versions()
        for node in self._nodes:
            self._check_node(node)
        return self._violations

    def _collect_definitions(self) -> None:
        for node in self._nodes:
            for position, step in enumerate(self._steps[node]):
                self._define(node, position, _defined_lvalue(step), str(step))

    def _define(self, node: Node, position: int, variable: object, definition: str) -> None:
        key = _version_key(variable)
        if key is None:
            return
        if key in self._defs:
            self._report("multiple-definitions", node, f"{definition} redefines a version")
            return
        self._defs[key] = (node, position)

    def _transfer(self, node: Node, state: ReachState, reverted: bool = False) -> ReachState:
        """State after node; with reverted, the definitions of the try call are dropped"""
        out = dict(state)
        declared = node.variable_declaration
        if declared is not None:
            declared_family: Family = ("local", id(declared), declared.name or "")
            defined = [_defined_version(step) for step in self._steps[node]]
            if not any(d is not None and d[0] == declared_family for d in defined):
                out[declared_family] = _INITIAL
        tried = _try_call_ssa(node) if reverted else None
        for ir in self._steps[node]:
            if isinstance(ir, SSAResult) and tried is not None and ir.operation is tried:
                if ir.kind is ResultKind.STATE:
                    continue
            version = _defined_version(ir)
            if version is not None:
                out[version[0]] = frozenset({version[1]})
        return out

    def _out_on_edge(self, father: Node, son: Node) -> ReachState | None:
        if father.type is NodeType.TRY and son in father.sons_try_catch:
            return self._reach_out_reverted.get(father)
        return self._reach_out.get(father)

    @staticmethod
    def _merge(states: list[ReachState]) -> ReachState:
        families = {family for state in states for family in state}
        merged: ReachState = {}
        for family in families:
            versions: set[int] = set()
            for state in states:
                versions |= state.get(family, _INITIAL)
            merged[family] = frozenset(versions)
        return merged

    def _compute_reaching_versions(self) -> None:
        worklist = list(self._nodes)
        while worklist:
            node = worklist.pop(0)
            incoming = [self._out_on_edge(f, node) for f in self._fathers(node)]
            states = [state for state in incoming if state is not None]
            state = self._merge(states) if states else {}
            self._reach_in[node] = state
            out = self._transfer(node, state)
            changed = self._reach_out.get(node) != out
            self._reach_out[node] = out
            if node.type is NodeType.TRY:
                reverted = self._transfer(node, state, reverted=True)
                changed = changed or self._reach_out_reverted.get(node) != reverted
                self._reach_out_reverted[node] = reverted
            if changed:
                worklist += [son for son in node.sons if son not in worklist]

    def _check_block_arguments(self, node: Node) -> None:
        """Check the arguments passed to the block parameters"""
        params = node.ssa_block_params
        for father in dedup(self._fathers(node)):
            args = father.ssa_jump_args(node)
            if args is None or len(args) != len(params):
                if params or (args is not None and len(args) > 0):
                    count = "no" if args is None else len(args)
                    message = f"{len(params)} parameters, {count} arguments from {father}"
                    self._report("block-argument", node, message)
                continue
            for param, arg in zip(params, args, strict=True):
                if _family(param) != _family(arg) or str(param.type) != str(arg.type):
                    self._report("block-argument", node, f"{param} receives {arg} from {father}")
                else:
                    self._check_jump_argument(node, father, param, arg)

    def _check_jump_argument(
        self, node: Node, father: Node, param: SSAVariable, arg: SSAVariable
    ) -> None:
        """The argument a predecessor passes is the version reaching the end of the predecessor"""
        family = _family(arg)
        assert family is not None
        if _version_key(arg) not in self._defs and not self._is_zero_value(arg):
            self._report("undefined-version", node, f"{father} passes {arg}, never defined")
            return
        reaching = (self._out_on_edge(father, node) or {}).get(family, _INITIAL)
        if reaching != {arg.index}:
            message = f"{param} receives {arg} from {father}, where {sorted(reaching)} reach"
            self._report("block-argument", node, message)

    def _check_node(self, node: Node) -> None:
        self._check_block_arguments(node)
        state = dict(self._reach_in.get(node, {}))
        for position, ir in enumerate(self._steps[node]):
            self._check_uses(node, position, ir, state)
            defined = _defined_lvalue(ir)
            self._check_foreign_local(node, defined)
            version = _defined_version(ir)
            if version is not None:
                state[version[0]] = frozenset({version[1]})

    def _check_uses(self, node: Node, position: int, ir: SSAStep, state: ReachState) -> None:
        if isinstance(ir, BlockParameter):
            # Its arguments are checked on the edges (_check_block_arguments)
            return
        if isinstance(ir, SSAResult) and ir.kind is ResultKind.STATE:
            # The sources are versions of other functions (see Function.link_ssa)
            self._check_use(node, position, ir.previous, state)
            return
        for used in unroll(ir.read):
            self._check_use(node, position, used, state)

    def _is_zero_value(self, variable: object) -> bool:
        """Version 0 of a local that is not a parameter: its zero value, defined at entry and
        by its declarations without value"""
        if not isinstance(variable, LocalIRVariable) or variable.index != 0:
            return False
        return all(variable is not p for p in self._function.parameters_ssa)

    def _check_foreign_local(self, node: Node, variable: object) -> None:
        if isinstance(variable, LocalIRVariable) and variable.function is not self._function:
            self._report("foreign-local", node, f"{variable} belongs to {variable.function}")

    def _dominates(self, definition: tuple[Node, int], node: Node, position: int) -> bool:
        def_node, def_position = definition
        if def_node is node:
            return def_position < position
        return def_node in self._dominators.get(node, set())

    def _check_use(self, node: Node, position: int, used: object, state: ReachState) -> None:
        self._check_foreign_local(node, used)
        key = _version_key(used)
        if key is None:
            return
        family, version = key
        is_variable = family[0] in ("local", "state")
        definition = self._defs.get(key)
        if definition is None and not self._is_zero_value(used):
            self._report("undefined-version", node, f"{used} is never defined")
            return
        if definition is not None and not self._dominates(definition, node, position):
            self._report("use-not-dominated", node, f"{used} defined at {definition[0]}")
        if not is_variable:
            return
        reaching = state.get(family, _INITIAL)
        if len(reaching) > 1:
            self._report("missing-merge", node, f"{used} read while {sorted(reaching)} reach")
        elif version not in reaching:
            self._report("stale-version", node, f"{used} read while {sorted(reaching)} reaches")


def _try_call_ssa(node: Node) -> Operation | None:
    """The SSA copy of the try call of a TRY node (the last call that may revert to a catch)"""
    for ir in reversed(node.irs_ssa):
        if isinstance(ir, (HighLevelCall, NewContract, InternalDynamicCall)):
            return ir
    return None


def verify_function_ssa(function: Function) -> list[SSAViolation]:
    """Return the SSA violations found in function (empty when well-formed)"""
    if not function.is_implemented or function.entry_point is None:
        return []
    violations = _FunctionVerifier(function).run()
    name = function.canonical_name
    for message in check_reaching_definitions(function):
        violations.append(SSAViolation("reaching-definitions", name, "", message))
    return violations
