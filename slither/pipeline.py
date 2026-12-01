"""
The passes that turn a compiler's output into Slither's IR, for each frontend.

A frontend parses one compilation unit: `SolidityCompilationUnit` (solc's AST),
`VyperCompilationUnit` (Vyper's AST) or the SlithIR text builder. Its pipeline is the
ordered list of passes below; `run_pipeline` runs each pass on every compilation unit
before the next pass, times it (`--timing`: `pass:<name>`) and, when IR verification is
on, runs the pass's verifier after it.

Every pass ends with the IR complete up to that pass: the SSA of a function, for
instance, is built once every function has its IR. The analyses computed from the IR
(data dependency, storage points-to, value sets, reentrancy summaries) are not passes:
the analysis manager of each compilation unit computes them on demand
(slither.analyses.manager).

IR verification: `Slither(..., verify_ir=True)`, `--verify-ir`, or the environment
variable SLITHER_VERIFY_IR=1 (the test suite sets it). A verifier failure raises.
"""

import os
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from slither.exceptions import SlitherException
from slither.utils.timing import PhaseTimer

if TYPE_CHECKING:
    from slither.core.compilation_unit import SlitherCompilationUnit
    from slither.core.declarations.function import Function
    from slither.slithir.text.builder import CompilationUnitBuilder
    from slither.solc_parsing.slither_compilation_unit_solc import SolidityCompilationUnit
    from slither.vyper_parsing.vyper_compilation_unit import VyperCompilationUnit

VERIFY_ENVIRONMENT_VARIABLE = "SLITHER_VERIFY_IR"


@dataclass(frozen=True)
class Pass[F]:
    """One step of a frontend's pipeline; run's docstring says what it does."""

    name: str
    inputs: str
    outputs: str
    run: Callable[[F], None]
    # The problems in what the pass built (empty: none), when IR verification is on
    verify: Callable[[F], list[str]] | None = None

    def __post_init__(self) -> None:
        if self.run.__doc__ is None or not self.run.__doc__.strip():
            raise SlitherException(f"The pass {self.name} needs a docstring")

    @property
    def description(self) -> str:
        return " ".join((self.run.__doc__ or "").split())


def verify_ir_enabled(requested: bool = False) -> bool:
    return requested or os.environ.get(VERIFY_ENVIRONMENT_VARIABLE, "") not in ("", "0")


def run_pipeline[F](
    passes: Sequence[Pass[F]],
    frontends: Sequence[F],
    *,
    stop_before: str | None = None,
    no_fail: bool = False,
    verify: bool = False,
) -> None:
    """Run each pass on every frontend, in order, up to the pass named stop_before.

    With no_fail, a frontend whose pass raises is left out of the following passes.
    """
    if not frontends:
        return
    timer = PhaseTimer.get()
    active = list(frontends)
    verify = verify_ir_enabled(verify)
    for step in passes:
        if step.name == stop_before:
            return
        failed: list[F] = []
        with timer.phase(f"pass:{step.name}"):
            for frontend in active:
                try:
                    step.run(frontend)
                except Exception:
                    if not no_fail:
                        raise
                    failed.append(frontend)
        active = [frontend for frontend in active if frontend not in failed]
        if verify and step.verify is not None:
            for frontend in active:
                _check(step, step.verify(frontend))


def _check(step: Pass[Any], problems: list[str]) -> None:
    if problems:
        shown = "\n".join(problems[:50])
        more = f"\n... and {len(problems) - 50} more" if len(problems) > 50 else ""
        raise SlitherException(
            f"IR verification failed after the pass {step.name}:\n{shown}{more}\n"
            f"(verification runs with {VERIFY_ENVIRONMENT_VARIABLE}=1 or --verify-ir)"
        )


# region Shared passes


def _functions(unit: "SlitherCompilationUnit") -> list["Function"]:
    """The implemented functions and modifiers of the unit, each body once."""
    seen: dict[Function, None] = {}
    for contract in unit.contracts:
        for function in contract.functions_and_modifiers_with_body:
            seen[function] = None
    for function in unit.functions_top_level:
        seen[function] = None
    return [f for f in seen if f.is_implemented and f.entry_point is not None]


def lower_control_flow(unit: "SlitherCompilationUnit") -> None:
    """The control flow inside expressions (conditionals, short-circuiting operators)
    becomes branches of the CFGs."""
    from slither.utils.control_flow_lowering import lower_control_flow as lower

    for contract in unit.contracts:
        for function in contract.functions_and_modifiers_with_body:
            lower(function)
    for function in unit.functions_top_level:
        lower(function)


def link_ssa(unit: "SlitherCompilationUnit", link: bool = True) -> None:
    """The interprocedural steps once every function has its SSA: the internal call sites
    of each function, what each function's SSA receives from the others (Function.link_ssa:
    entry parameters, state results of calls; skipped when the SSA was loaded as written),
    and the read/write sets from the SSA. The state variables accessed through storage
    pointers join the read/write sets when they are first read (Function.read_write_pending,
    the storage-pointers analysis)."""
    from slither.analyses.storage_pointer.pre_ssa import release_pre_ssa_targets
    from slither.analyses.storage_pointer.solver import storage_pointer_functions

    release_pre_ssa_targets(unit)
    unit.propagate_function_calls()
    for contract in unit.contracts:
        # The bindings of a shared body are linked even when the SSA was read as written
        contract.link_ssa(bindings_only=not link)
    if link:
        for function in unit.functions_top_level:
            # Top level functions have no state variables
            function.link_ssa({}, {})
    for contract in unit.contracts:
        contract.update_read_write_using_ssa()
    for function in unit.functions_top_level:
        function.update_read_write_using_ssa()
    for function in storage_pointer_functions(unit):
        function.read_write_pending = True


def verify_dominators(unit: "SlitherCompilationUnit") -> list[str]:
    """The dominators, immediate dominators and frontiers of each CFG are those of their
    definitions (slither.core.dominators.check)."""
    from slither.core.dominators.check import check_node_dominance

    problems: list[str] = []
    for function in _functions(unit):
        assert function.entry_point is not None
        for problem in check_node_dominance(list(function.nodes), function.entry_point):
            problems.append(f"{function.canonical_name}: {problem}")
    return problems


def verify_ssa(unit: "SlitherCompilationUnit") -> list[str]:
    """The SSA is well formed (slither.slithir.utils.ssa_verifier)."""
    from slither.slithir.utils.ssa_verifier import verify_function_ssa

    return [str(v) for function in _functions(unit) for v in verify_function_ssa(function)]


# endregion
# region Solidity


def _solc_typed_ast(parser: "SolidityCompilationUnit") -> None:
    """Convert solc's AST of each source unit (compact or legacy JSON) to the typed AST, and
    register its source code."""
    unit = parser.compilation_unit
    for path, ast in unit.crytic_compile_compilation_unit.asts.items():
        parser.load_source_unit(ast, path)
        unit.core.add_source_code(path)


def _solc_declarations(parser: "SolidityCompilationUnit") -> None:
    """Declare the top level items (contracts, types, functions, events, errors, variables,
    directives) in the file scopes, by AST id."""
    parser.declare_source_units()


def _solc_resolution(parser: "SolidityCompilationUnit") -> None:
    """Bind every name of the typed AST to its declaration (scope graph,
    slither.solc_parsing.resolution)."""
    parser.resolve_names()


def _solc_bodies(parser: "SolidityCompilationUnit") -> None:
    """In inheritance order: the inheritance of each contract, its enums, structures, state
    variables, events, errors, signatures, then the CFG of each body (nodes holding
    expressions) and the using-for directives."""
    parser.parse_contracts()


def _solc_cfg(parser: "SolidityCompilationUnit") -> None:
    """The control flow inside expressions (conditionals, short-circuiting operators)
    becomes branches of the CFGs."""
    lower_control_flow(parser.compilation_unit)


def _solc_ir(parser: "SolidityCompilationUnit") -> None:
    """Lower each node's expression to SlithIR, with the implicit constructors of the state
    variables' initializers, and compute the read/write and call sets from the IR."""
    parser.lower_to_slithir()


def _solc_ssa(parser: "SolidityCompilationUnit") -> None:
    """Dominators, then the SSA of every function (block parameters, state versions)."""
    parser.build_ssa()


def _solc_ssa_link(parser: "SolidityCompilationUnit") -> None:
    """Bind the SSA across functions and compute the read/write sets from it (link_ssa)."""
    link_ssa(parser.compilation_unit)


def _frontend_dispatch(frontend: Any) -> list[str]:
    from slither.slithir.utils.dispatch_check import check_dispatch

    return check_dispatch(frontend.compilation_unit)


def _frontend_dominators(frontend: Any) -> list[str]:
    return verify_dominators(frontend.compilation_unit)


def _frontend_ssa(frontend: Any) -> list[str]:
    return verify_ssa(frontend.compilation_unit)


SOLIDITY_PIPELINE: tuple[Pass["SolidityCompilationUnit"], ...] = (
    Pass("typed-ast", "solc AST JSON per source unit", "typed AST", _solc_typed_ast),
    Pass("declarations", "typed AST", "top level declarations, contracts", _solc_declarations),
    Pass("resolution", "typed AST, declarations", "name bindings", _solc_resolution),
    Pass("bodies", "declarations, bindings", "members, expression CFGs", _solc_bodies),
    Pass("cfg", "expression CFGs", "CFGs without expression control flow", _solc_cfg),
    Pass("ir", "CFGs", "SlithIR, read/write and call sets", _solc_ir, _frontend_dispatch),
    Pass("ssa", "SlithIR", "SSA per function", _solc_ssa, _frontend_dominators),
    Pass("ssa-link", "SSA", "linked SSA, SSA read/write sets", _solc_ssa_link, _frontend_ssa),
)


# endregion
# region Vyper


def _vyper_typed_ast(parser: "VyperCompilationUnit") -> None:
    """Convert Vyper's AST of each module to the typed AST (slither.vyper_parsing.ast), with
    one contract per module, and keep the compiler's storage layout."""
    unit = parser.compilation_unit
    for path, ast in unit.crytic_compile_compilation_unit.asts.items():
        parser.parse_module(ast["ast"], path, ast.get("layout"))


def _vyper_declarations(parser: "VyperCompilationUnit") -> None:
    """Resolve the imports, declare each module's members, resolve the modules it uses or
    initializes, and declare the functions."""
    parser.parse_contracts()


def _vyper_bodies(parser: "VyperCompilationUnit") -> None:
    """Constants (they can size arrays), types, state variables, function signatures, then
    the CFG of each function body."""
    parser.analyze_bodies()


def _vyper_storage_layout(parser: "VyperCompilationUnit") -> None:
    """Record the slot of each state variable from the compiler's layout."""
    parser.set_storage_layouts()


def _vyper_ir(parser: "VyperCompilationUnit") -> None:
    """Lower each node's expression to SlithIR, with the implicit constructors, and compute
    the read/write and call sets from the IR."""
    parser.lower_to_slithir()


def _vyper_ssa(parser: "VyperCompilationUnit") -> None:
    """Dominators, then the SSA of every function."""
    parser.build_ssa()


def _vyper_ssa_link(parser: "VyperCompilationUnit") -> None:
    """Bind the SSA across functions and compute the read/write sets from it (link_ssa)."""
    link_ssa(parser.compilation_unit)


VYPER_PIPELINE: tuple[Pass["VyperCompilationUnit"], ...] = (
    Pass("typed-ast", "Vyper AST JSON and layout per module", "typed AST", _vyper_typed_ast),
    Pass("declarations", "typed AST", "modules, members, functions", _vyper_declarations),
    Pass("bodies", "declarations", "types, signatures, CFGs", _vyper_bodies),
    Pass("storage-layout", "compiler layout", "storage slots", _vyper_storage_layout),
    Pass("ir", "CFGs", "SlithIR, read/write and call sets", _vyper_ir),
    Pass("ssa", "SlithIR", "SSA per function", _vyper_ssa, _frontend_dominators),
    Pass("ssa-link", "SSA", "linked SSA, SSA read/write sets", _vyper_ssa_link, _frontend_ssa),
)


# endregion
# region SlithIR text


def _text_declarations(builder: "CompilationUnitBuilder") -> None:
    """Declare the contracts, their inheritance, types, events, errors, variables, functions
    and directives of the parsed text, and link the overrides."""
    builder.declare()


def _text_ir(builder: "CompilationUnitBuilder") -> None:
    """Build the CFG and the SlithIR of each function as written, and compute the read/write
    and call sets from the IR."""
    builder.build_ir()


def _text_ssa(builder: "CompilationUnitBuilder") -> None:
    """The SSA as written (with its dominators), or built from the IR when the text has
    none."""
    builder.build_ssa()


def _text_ssa_link(builder: "CompilationUnitBuilder") -> None:
    """Bind the SSA across functions, unless it was written, and compute the read/write sets
    from it (link_ssa)."""
    link_ssa(builder.compilation_unit, link=not builder.syntax.ssa)


def _text_verify_ssa(builder: "CompilationUnitBuilder") -> list[str]:
    # SSA loaded as written is input, not built by Slither
    return [] if builder.syntax.ssa else verify_ssa(builder.compilation_unit)


IR_TEXT_PIPELINE: tuple[Pass["CompilationUnitBuilder"], ...] = (
    Pass("declarations", "parsed SlithIR text", "declarations", _text_declarations),
    Pass("ir", "declarations, function bodies", "CFGs, SlithIR", _text_ir),
    Pass("ssa", "SlithIR", "SSA per function", _text_ssa, _frontend_dominators),
    Pass("ssa-link", "SSA", "linked SSA, SSA read/write sets", _text_ssa_link, _text_verify_ssa),
)

# endregion
