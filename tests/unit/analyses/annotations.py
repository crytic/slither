"""Annotation-driven tests of the analyses, after rustc's UI tests and Solar's tests/ui.

A test is a Solidity (.sol) or Vyper (.vy) file under tests/unit/analyses/ui/<analysis>/.
Comments state what the analyses must conclude, next to the code they apply to. The
comment marker is `//` in Solidity and `#` in Vyper; the examples use `//`.

Directives are header lines that configure the whole file (ui_test's `//@`):

    //@ solc: 0.8.28                 solc version (default 0.8.28)
    //@ vyper: 0.4.3                 the Vyper version the test needs; skipped under another
    //@ compile-flags: --via-ir      extra solc arguments
    //@ slither-option: NAME         set the boolean Slither option NAME, such as
                                     context_insensitive_data_dependency
    //@ context: contract            default context of depends and tainted (else function)
    //@ exhaustive: depends, stale   the annotated facts of these kinds are all the facts
    //@ revisions: old new           run the file once per revision; `//@[old] solc: 0.4.24`
                                     and `//~[old] ...` apply to one revision only
    //@ known-bug: COMPONENT: BUG    the file states facts the analysis gets wrong today;
                                     it is a strict xfail, so a fix makes it fail

Annotations are `//~ [!]KIND[(QUALIFIERS)]: BODY`. One applies to its own line, `//~^` to
the line above (one `^` per line), `//~v` to the line below and `//~|` to the line of the
previous annotation. A leading `!` negates the fact; for a list, none of its items may
hold. A line belongs to the innermost function or modifier around it.

    depends: x <- a, b       x depends on a and on b (is_dependent); qualifier `contract`
                             or `function` picks the context
    tainted: x, y            is_tainted; qualifier `inputs` leaves out msg.sender, ...
    points-to: p -> s, t     the state variables storage pointer p may point to, exactly
    writes: s, t             the state variables the function writes, transitively, exactly
    reads: s, t              the state variables the function reads, transitively, exactly
    value: x == 6            value analysis proves it where the line reads x; also
                             `x != 0`, `x >= 1`, `x <= 9` and `x in [1, 9]`; qualifier
                             `storage` adds what a state variable holds between
                             transactions (storage_values.py)
    unreachable              value analysis proves the line unreachable
    stale: PATH by f, g      reentrancy hazards of the calls on the line, by access path
    destructive: PATH by f   (`by` lists entry points that must be among the reentered
    read-only: PATH by f      ones; `!stale: PATH by f` only rules out f); benign takes a
                             path only
    benign: PATH

Hazard paths are printed access paths, such as `C.balances[msg.sender]` (a Vyper module
is named after its file), and a hazard annotation must be on a line with a call.

Names are a local variable or parameter of the line's function, `f.x` for one of function
f, a state variable (`C.x` for one of contract C, `self.x` in Vyper) or a Solidity
variable such as `msg.sender`. Facts are printed in the same form.

A failure is reported as rustc and ui_test do, `error: MESSAGE` then ` --> FILE:LINE`, with
the expected and actual facts and the SSA IR of the line.

Unannotated facts are unchecked, as in FileCheck, except for kinds listed in `exhaustive`.
For depends, each annotated x must depend on exactly the annotated state and Solidity
variables and parameters of the line's function or of public and external functions; for
the hazard kinds, the calls on an annotated line must have exactly the annotated paths.
"""

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from importlib.metadata import version
from pathlib import Path

import pytest

from slither import Slither
from slither.analyses.data_dependency.data_dependency import (
    get_dependencies,
    is_dependent,
    is_tainted,
)
from slither.analyses.dataflow.storage_values import value_with_storage
from slither.analyses.dataflow.value_analysis import value_analysis
from slither.analyses.dataflow.values import AbstractValue, Nullness
from slither.analyses.reentrancy.hazards import CallSiteHazards, reentrancy_hazards
from slither.analyses.storage_pointer import points_to
from slither.core.cfg.node import Node, NodeType
from slither.core.declarations import Contract, Function, FunctionContract
from slither.core.declarations.solidity_variables import (
    SOLIDITY_VARIABLES,
    SOLIDITY_VARIABLES_COMPOSED,
    SolidityVariable,
    SolidityVariableComposed,
)
from slither.core.variables.local_variable import LocalVariable
from slither.core.variables.state_variable import StateVariable
from slither.slithir.operations import Call, Operation

DEFAULT_SOLC = "0.8.28"
COMMENT = {".sol": "//", ".vy": "#"}
DIRECTIVES = frozenset(
    {
        "solc",
        "vyper",
        "compile-flags",
        "slither-option",
        "context",
        "exhaustive",
        "revisions",
        "known-bug",
    }
)
HAZARDS = {
    "stale": "stale_writes",
    "destructive": "destructive_reads",
    "read-only": "read_only",
    "benign": "benign_writes",
}
CONTEXTS = ("contract", "function")
QUALIFIERS: dict[str, tuple[str, ...]] = {
    "depends": CONTEXTS,
    "tainted": (*CONTEXTS, "inputs"),
    "value": ("storage",),
}

Named = LocalVariable | StateVariable | SolidityVariable


class AnnotationError(Exception):
    """An annotation the harness cannot evaluate: a typo, or a line without the code."""


@dataclass(frozen=True)
class Annotation:
    line: int
    comment_line: int
    kind: str
    negated: bool
    qualifiers: tuple[str, ...]
    body: str
    revision: str | None

    def __str__(self) -> str:
        qualifiers = f"({', '.join(self.qualifiers)})" if self.qualifiers else ""
        body = f": {self.body}" if self.body else ""
        return f"{'!' if self.negated else ''}{self.kind}{qualifiers}{body}"


@dataclass
class TestFile:
    path: Path
    directives: dict[str | None, dict[str, str]]
    annotations: list[Annotation]

    @property
    def revisions(self) -> list[str | None]:
        names = self.directives[None].get("revisions", "").split()
        return list(names) if names else [None]

    def config(self, revision: str | None) -> dict[str, str]:
        return {**self.directives[None], **self.directives.get(revision, {})}

    def annotations_for(self, revision: str | None) -> list[Annotation]:
        return [a for a in self.annotations if a.revision in (None, revision)]


def _patterns(path: Path) -> tuple[re.Pattern[str], re.Pattern[str]]:
    marker = re.escape(COMMENT[path.suffix])
    directive = re.compile(
        rf"^\s*{marker}@(?:\[(?P<rev>[\w-]+)\])?\s*(?P<key>[\w-]+)\s*(?::\s*(?P<value>.*?))?\s*$"
    )
    annotation = re.compile(
        rf"{marker}~(?:\[(?P<rev>[\w-]+)\])?(?P<anchor>\^+|v+|\|)?\s+(?P<neg>!?)"
        rf"(?P<kind>[\w-]+)(?:\((?P<quals>[^)]*)\))?\s*(?::\s*(?P<body>.*?))?\s*$"
    )
    return directive, annotation


def _target(anchor: str, line: int, previous: list[Annotation]) -> int:
    if anchor == "|":
        if not previous:
            raise AnnotationError(f"line {line}: `|` without a previous annotation")
        return previous[-1].line
    if anchor.startswith("^"):
        return line - len(anchor)
    return line + len(anchor)


def parse(path: Path) -> TestFile:
    directive_re, annotation_re = _patterns(path)
    test = TestFile(path, {None: {}}, [])
    for number, text in enumerate(path.read_text().splitlines(), start=1):
        directive = directive_re.match(text)
        if directive:
            key = directive["key"]
            if key not in DIRECTIVES:
                raise AnnotationError(f"{path}:{number}: unknown directive `{key}`")
            test.directives.setdefault(directive["rev"], {})[key] = directive["value"] or ""
            continue
        found = annotation_re.search(text)
        if not found:
            continue
        quals = found["quals"]
        test.annotations.append(
            Annotation(
                line=_target(found["anchor"] or "", number, test.annotations),
                comment_line=number,
                kind=found["kind"],
                negated=bool(found["neg"]),
                qualifiers=tuple(q.strip() for q in quals.split(",")) if quals else (),
                body=found["body"] or "",
                revision=found["rev"],
            )
        )
    return test


def compile_test(
    test: TestFile, revision: str | None, solc_binary_path: Callable[[str], str]
) -> Slither:
    config = test.config(revision)
    options: dict[str, object] = dict.fromkeys(
        config.get("slither-option", "").replace(",", " ").split(), True
    )
    if test.path.suffix == ".vy":
        required = config.get("vyper")
        if required and version("vyper") != required:
            pytest.skip(f"needs vyper {required}, found {version('vyper')}")
        return Slither(test.path.as_posix(), **options)
    if config.get("compile-flags"):
        options["solc_args"] = config["compile-flags"]
    solc = solc_binary_path(config.get("solc", DEFAULT_SOLC))
    return Slither(test.path.as_posix(), solc=solc, compile_force_framework="solc", **options)


# region Sites and names


@dataclass(frozen=True)
class Site:
    """The line an annotation applies to and the declarations around it."""

    slither: Slither
    line: int
    contract: Contract | None
    function: Function | None

    def require_function(self) -> Function:
        if self.function is None:
            raise AnnotationError(f"line {self.line} is not in a function")
        return self.function

    def nodes(self) -> list[Node]:
        """The statements at the line: the narrowest nodes covering it, so the END_IF of an
        if statement spanning the line is not one of them"""
        function = self.require_function()
        covering = [
            node
            for node in function.nodes
            if node.type is not NodeType.ENTRYPOINT and self.line in node.source_mapping.lines
        ]
        narrowest = min((len(node.source_mapping.lines) for node in covering), default=0)
        return [node for node in covering if len(node.source_mapping.lines) == narrowest]


def _innermost(candidates: Iterable[Contract | Function], line: int) -> Contract | Function | None:
    around = [c for c in candidates if line in c.source_mapping.lines]
    return min(around, key=lambda c: len(c.source_mapping.lines), default=None)


def _declared_functions(slither: Slither) -> list[Function]:
    functions: list[Function] = []
    for unit in slither.compilation_units:
        functions.extend(
            f
            for f in unit.functions_and_modifiers
            if not isinstance(f, FunctionContract) or f.contract_declarer is f.contract
        )
        functions.extend(unit.functions_top_level)
    return functions


def site_of(slither: Slither, line: int) -> Site:
    contract = _innermost(slither.contracts, line)
    function = _innermost(_declared_functions(slither), line)
    assert contract is None or isinstance(contract, Contract)
    assert function is None or isinstance(function, Function)
    return Site(slither, line, contract, function)


def _one(found: list[Named], name: str, line: int) -> Named:
    if len(found) == 1:
        return found[0]
    problem = "is ambiguous" if found else "is not declared"
    raise AnnotationError(f"`{name}` {problem} at line {line}")


def _state_variables(contract: Contract | None, name: str) -> list[Named]:
    if contract is None:
        return []
    return [v for v in contract.state_variables if v.name == name]


def _scoped(scope: str, member: str, site: Site) -> list[Named]:
    if scope == "self":
        return _state_variables(site.contract, member)
    if site.contract is not None:
        functions = [f for f in site.contract.functions_and_modifiers if f.name == scope]
        if functions:
            return [v for f in functions for v in f.variables if v.name == member]
    contracts = [c for c in site.slither.contracts if c.name == scope]
    return [v for c in contracts for v in _state_variables(c, member)]


def resolve(name: str, site: Site) -> Named:
    if name in SOLIDITY_VARIABLES_COMPOSED:
        return SolidityVariableComposed(name)
    if name in SOLIDITY_VARIABLES:
        return SolidityVariable(name)
    scope, _, member = name.rpartition(".")
    if scope:
        return _one(_scoped(scope, member, site), name, site.line)
    if site.function is not None:
        local = [v for v in site.function.variables if v.name == name]
        if local:
            return _one(list(local), name, site.line)
    return _one(_state_variables(site.contract, name), name, site.line)


def render(variable: object, site: Site) -> str | None:
    """The name an annotation uses for variable; None for IR temporaries."""
    if isinstance(variable, SolidityVariable):
        return variable.name
    if isinstance(variable, StateVariable):
        local = site.contract is not None and variable in site.contract.state_variables
        return variable.name if local else variable.canonical_name
    if isinstance(variable, LocalVariable):
        owner = variable.function
        return variable.name if owner is site.function else f"{owner.name}.{variable.name}"
    return None


def _is_root(variable: object, site: Site) -> bool:
    """A source exhaustive depends lists: an input of a transaction or of the site's function."""
    if isinstance(variable, LocalVariable):
        owner = variable.function
        entry = owner is site.function or owner.visibility in ("public", "external")
        return entry and variable in owner.parameters
    return isinstance(variable, (StateVariable, SolidityVariable))


def _names(text: str) -> list[str]:
    return [name.strip() for name in text.split(",") if name.strip()]


def _split(body: str, arrow: str, annotation: Annotation) -> tuple[str, list[str]]:
    subject, found, rest = body.partition(arrow)
    if not found or not subject.strip():
        raise AnnotationError(f"expected `SUBJECT {arrow} ITEMS` in `{annotation}`")
    return subject.strip(), _names(rest)


def _show(names: Iterable[str | None]) -> str:
    return "{" + ", ".join(sorted(n for n in names if n is not None)) + "}"


# endregion
# region Checks


@dataclass
class Verdict:
    holds: bool
    actual: str


@dataclass
class Checker:
    slither: Slither
    config: dict[str, str]

    def context(self, site: Site, annotation: Annotation) -> Contract | Function:
        chosen = [q for q in annotation.qualifiers if q in CONTEXTS]
        which = chosen[0] if chosen else self.config.get("context", "function")
        if which == "contract":
            if site.contract is None:
                raise AnnotationError(f"line {site.line} is not in a contract")
            return site.contract
        return site.require_function()


def _holds(annotation: Annotation, results: Iterable[bool]) -> bool:
    results = list(results)
    return not any(results) if annotation.negated else all(results)


def check_depends(checker: Checker, site: Site, annotation: Annotation) -> Verdict:
    subject_name, sources = _split(annotation.body, "<-", annotation)
    context = checker.context(site, annotation)
    subject = resolve(subject_name, site)
    holds = _holds(annotation, (is_dependent(subject, resolve(s, site), context) for s in sources))
    actual = _show(render(v, site) for v in get_dependencies(subject, context))
    return Verdict(holds, f"{subject_name} <- {actual}")


def check_tainted(checker: Checker, site: Site, annotation: Annotation) -> Verdict:
    context = checker.context(site, annotation)
    inputs_only = "inputs" in annotation.qualifiers
    results = {
        name: is_tainted(resolve(name, site), context, ignore_generic_taint=inputs_only)
        for name in _names(annotation.body)
    }
    tainted = [name for name, result in results.items() if result]
    return Verdict(_holds(annotation, results.values()), f"tainted: {_show(tainted)}")


def _exact(annotation: Annotation, site: Site, names: list[str], actual: set[str]) -> bool:
    expected = {render(resolve(name, site), site) for name in names}
    return (expected == actual) != annotation.negated


def check_points_to(checker: Checker, site: Site, annotation: Annotation) -> Verdict:
    pointer_name, targets = _split(annotation.body, "->", annotation)
    pointer = resolve(pointer_name, site)
    if not isinstance(pointer, LocalVariable):
        raise AnnotationError(f"`{pointer_name}` is not a local variable")
    actual = {render(v, site) or "" for v in points_to(site.require_function(), pointer)}
    return Verdict(_exact(annotation, site, targets, actual), f"{pointer_name} -> {_show(actual)}")


def check_writes(checker: Checker, site: Site, annotation: Annotation) -> Verdict:
    written = site.require_function().all_state_variables_written()
    actual = {render(v, site) or "" for v in written}
    return Verdict(_exact(annotation, site, _names(annotation.body), actual), _show(actual))


def check_reads(checker: Checker, site: Site, annotation: Annotation) -> Verdict:
    read = site.require_function().all_state_variables_read()
    actual = {render(v, site) or "" for v in read}
    return Verdict(_exact(annotation, site, _names(annotation.body), actual), _show(actual))


VALUE = re.compile(r"^(?P<var>\S+)\s*(?P<op>==|!=|>=|<=|in)\s*(?P<rhs>.+)$")
INTERVAL = re.compile(r"^\[\s*(?P<low>[-\w]+)\s*,\s*(?P<high>[-\w]+)\s*\]$")


def _within(value: AbstractValue, low: int | None, high: int | None) -> bool:
    low_ok = low is None or (value.low is not None and value.low >= low)
    high_ok = high is None or (value.high is not None and value.high <= high)
    return low_ok and high_ok


def _proves(value: AbstractValue, op: str, rhs: str) -> bool:
    if op == "in":
        interval = INTERVAL.match(rhs)
        if interval is None:
            raise AnnotationError(f"expected `[LOW, HIGH]`, found `{rhs}`")
        return _within(value, int(interval["low"], 0), int(interval["high"], 0))
    bound = int(rhs, 0)
    if op == "==":
        return value.singleton == bound
    if op == "!=":
        if bound != 0:
            raise AnnotationError("value analysis only tracks `!= 0`")
        return value.nullness is Nullness.NONZERO
    return _within(value, bound, None) if op == ">=" else _within(value, None, bound)


def _describe(value: AbstractValue | None) -> str:
    if value is None:
        return "unreachable"
    constants = _show(str(c) for c in value.constants) if value.constants is not None else "?"
    low = "-inf" if value.low is None else str(value.low)
    high = "+inf" if value.high is None else str(value.high)
    return f"constants {constants}, interval [{low}, {high}], {value.nullness.value}"


def _read_at(site: Site, variable: Named) -> tuple[Node, Operation, object]:
    for node in site.nodes():
        for ir in node.irs_ssa:
            for read in ir.read:
                if getattr(read, "non_ssa_version", read) == variable:
                    return node, ir, read
    raise AnnotationError(f"`{variable}` is not read at line {site.line}")


def check_value(checker: Checker, site: Site, annotation: Annotation) -> Verdict:
    fact = VALUE.match(annotation.body)
    if fact is None:
        raise AnnotationError(f"expected `NAME OP VALUE` in `{annotation}`")
    node, ir, read = _read_at(site, resolve(fact["var"], site))
    driver = value_analysis(node.compilation_unit)
    if "storage" in annotation.qualifiers:
        value = value_with_storage(driver, node.function, node, ir, read)
    else:
        value = driver.value_before(node.function, node, ir, read)
    proved = value is not None and _proves(value, fact["op"], fact["rhs"].strip())
    return Verdict(proved != annotation.negated, f"{fact['var']}: {_describe(value)}")


def check_unreachable(checker: Checker, site: Site, annotation: Annotation) -> Verdict:
    nodes = site.nodes()
    if not nodes:
        raise AnnotationError(f"no statement at line {site.line}")
    driver = value_analysis(nodes[0].compilation_unit)
    _, solution = driver.analyze(site.require_function())
    dead = all(solution.state_in(node) is None for node in nodes)
    return Verdict(dead != annotation.negated, "unreachable" if dead else "reachable")


def hazards_at(slither: Slither, site: Site, kind: str) -> dict[str, set[str]]:
    """Access paths of one hazard kind at the calls on the line, with the reentered targets.

    A call no entry point can be reentered through, such as a STATICCALL, has none.
    """
    line = site.line
    found: dict[str, set[str]] = {}
    calls = 0
    for unit in slither.compilation_units:
        for by_call in reentrancy_hazards(unit).values():
            for call_id, hazards in by_call.items():
                if any(line in op.node.source_mapping.lines for op in call_id):
                    calls += 1
                    _add_hazards(found, hazards, kind)
    if not calls and not _has_call(site):
        raise AnnotationError(f"no call at line {line}")
    return found


def _has_call(site: Site) -> bool:
    return any(isinstance(ir, Call) for node in site.nodes() for ir in node.irs)


def _add_hazards(found: dict[str, set[str]], hazards: CallSiteHazards, kind: str) -> None:
    accesses = getattr(hazards, HAZARDS[kind])
    for access in accesses:
        targets = accesses[access] if isinstance(accesses, dict) else set()
        found.setdefault(str(access.path), set()).update(t.name for t in targets)


def check_hazard(checker: Checker, site: Site, annotation: Annotation) -> Verdict:
    path, _, by = annotation.body.partition(" by ")
    found = hazards_at(checker.slither, site, annotation.kind)
    if annotation.negated:
        reentered = found.get(path.strip())
        holds = reentered is None or (bool(by) and not set(_names(by)) & reentered)
    else:
        holds = path.strip() in found and set(_names(by)) <= found[path.strip()]
    shown = [f"{p} by {_show(t)}" if t else p for p, t in found.items()]
    return Verdict(holds, f"{annotation.kind}: {_show(shown)}")


CHECKS: dict[str, Callable[[Checker, Site, Annotation], Verdict]] = {
    "depends": check_depends,
    "tainted": check_tainted,
    "points-to": check_points_to,
    "writes": check_writes,
    "reads": check_reads,
    "value": check_value,
    "unreachable": check_unreachable,
    **dict.fromkeys(HAZARDS, check_hazard),
}

# endregion
# region Exhaustive kinds


def _exhaustive_depends(
    checker: Checker, site: Site, annotations: list[Annotation]
) -> tuple[set[str], set[str]]:
    subject_name, _ = _split(annotations[0].body, "<-", annotations[0])
    subject = resolve(subject_name, site)
    context = checker.context(site, annotations[0])
    expected = {
        render(resolve(name, site), site) or ""
        for annotation in annotations
        for name in _split(annotation.body, "<-", annotation)[1]
        if _is_root(resolve(name, site), site)
    }
    dependencies = get_dependencies(subject, context) - {subject}
    actual = {render(v, site) or "" for v in dependencies if _is_root(v, site)}
    return expected, actual


def _exhaustive_key(checker: Checker, site: Site, annotation: Annotation) -> tuple[object, ...]:
    if annotation.kind == "depends":
        subject, _ = _split(annotation.body, "<-", annotation)
        return ("depends", resolve(subject, site), checker.context(site, annotation))
    return (annotation.kind, annotation.line)


def _exhaustive(
    checker: Checker, site: Site, annotations: list[Annotation]
) -> tuple[set[str], set[str]]:
    kind = annotations[0].kind
    if kind == "depends":
        return _exhaustive_depends(checker, site, annotations)
    expected = {a.body.partition(" by ")[0].strip() for a in annotations}
    return expected, set(hazards_at(checker.slither, site, kind))


# endregion
# region Running a test


@dataclass
class Failure:
    path: Path
    line: int
    message: str
    details: list[str] = field(default_factory=list)

    def __str__(self) -> str:
        path = (
            self.path.relative_to(Path.cwd()) if self.path.is_relative_to(Path.cwd()) else self.path
        )
        return "\n".join([f"error: {self.message}", f" --> {path}:{self.line}", *self.details])


def _ir_lines(site: Site) -> list[str]:
    if site.function is None:
        return []
    lines = [f"  IR at line {site.line} in {site.function.canonical_name}:"]
    for node in site.nodes():
        lines.append(f"    {node.type.value} {node.expression or ''}".rstrip())
        lines.extend(f"      {ir}" for ir in node.irs_ssa)
    return lines


def _evaluate(checker: Checker, site: Site, annotation: Annotation, path: Path) -> Failure | None:
    check = CHECKS.get(annotation.kind)
    if check is None:
        raise AnnotationError(f"unknown annotation kind `{annotation.kind}`")
    unknown = set(annotation.qualifiers) - set(QUALIFIERS.get(annotation.kind, ()))
    if unknown:
        raise AnnotationError(f"`{annotation.kind}` takes no qualifier {_show(unknown)}")
    verdict = check(checker, site, annotation)
    if verdict.holds:
        return None
    details = [f"  expected: {annotation}", f"  actual:   {verdict.actual}", *_ir_lines(site)]
    return Failure(path, annotation.comment_line, f"`{annotation}` does not hold", details)


def _check_exhaustive(
    checker: Checker, test: TestFile, sites: dict[int, Site], annotations: list[Annotation]
) -> list[Failure]:
    """Annotations the harness cannot evaluate are reported once, by `_evaluate`."""
    kinds = set(_names(checker.config.get("exhaustive", "")))
    unsupported = kinds - {"depends", *HAZARDS}
    if unsupported:
        return [Failure(test.path, 1, f"`exhaustive` does not support {_show(unsupported)}")]
    groups: dict[tuple[object, ...], list[Annotation]] = {}
    for annotation in annotations:
        if annotation.kind in kinds and not annotation.negated:
            try:
                key = _exhaustive_key(checker, sites[annotation.line], annotation)
            except AnnotationError:
                continue
            groups.setdefault(key, []).append(annotation)
    failures = []
    for group in groups.values():
        first = group[0]
        try:
            expected, actual = _exhaustive(checker, sites[first.line], group)
        except AnnotationError:
            continue
        if expected != actual:
            details = [
                f"  missing:    {_show(expected - actual)}",
                f"  unexpected: {_show(actual - expected)}",
                *_ir_lines(sites[first.line]),
            ]
            message = f"`{first.kind}` facts differ from the annotations (exhaustive)"
            failures.append(Failure(test.path, first.comment_line, message, details))
    return failures


def run_checks(test: TestFile, revision: str | None, slither: Slither) -> list[Failure]:
    checker = Checker(slither, test.config(revision))
    annotations = test.annotations_for(revision)
    sites = {a.line: site_of(slither, a.line) for a in annotations}
    failures: list[Failure] = []
    for annotation in annotations:
        try:
            failure = _evaluate(checker, sites[annotation.line], annotation, test.path)
        except AnnotationError as error:
            failure = Failure(test.path, annotation.comment_line, f"`{annotation}`: {error}")
        if failure is not None:
            failures.append(failure)
    failures.extend(_check_exhaustive(checker, test, sites, annotations))
    return failures


# endregion
