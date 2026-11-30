"""Structural invariants of Slither's IR, checked on every function of real code:

- SSA: every use has a reaching, dominating definition and block arguments match their
  parameters (`verify_function_ssa`);
- dominance: the dominators, immediate dominators and frontiers of each CFG are those of their
  definitions (`check_node_dominance`, quadratic);
- IR text: printing a compilation unit (IR and SSA), parsing and building it again gives the
  same IR and the same text.
"""

from collections import Counter
from dataclasses import dataclass, field

from slither import Slither
from slither.core.compilation_unit import SlitherCompilationUnit
from slither.core.declarations.function import Function
from slither.core.dominators.check import check_node_dominance
from slither.slithir.text import (
    build_compilation_unit,
    compare_compilation_units,
    print_compilation_unit,
)
from slither.slithir.utils.ssa_verifier import verify_function_ssa

CHECKS = ("ssa", "dominators", "round-trip")


@dataclass
class StructureReport:
    functions: int = 0
    units: int = 0
    # Per check: the problems found ("function: problem")
    problems: dict[str, list[str]] = field(default_factory=dict)
    # Checks that raised, per check
    crashes: Counter[str] = field(default_factory=Counter)

    def add(self, check: str, problem: str) -> None:
        self.problems.setdefault(check, []).append(problem)


def _functions(unit: SlitherCompilationUnit) -> list[Function]:
    seen: dict[Function, None] = {}
    for contract in unit.contracts:
        for function in contract.functions_and_modifiers_declared:
            seen[function] = None
    for function in unit.functions_top_level:
        seen[function] = None
    return [f for f in seen if f.is_implemented and f.entry_point is not None]


def check_function(report: StructureReport, function: Function, checks: tuple[str, ...]) -> None:
    report.functions += 1
    name = function.canonical_name
    if "ssa" in checks:
        for violation in verify_function_ssa(function):
            report.add("ssa", str(violation))
    if "dominators" in checks and function.entry_point is not None:
        for problem in check_node_dominance(list(function.nodes), function.entry_point):
            report.add("dominators", f"{name}: {problem}")


def check_round_trip(report: StructureReport, unit: SlitherCompilationUnit, label: str) -> None:
    for ssa in (False, True):
        text = print_compilation_unit(unit, ssa=ssa)
        rebuilt = build_compilation_unit(text, label)
        for difference in compare_compilation_units(unit, rebuilt, ssa=True):
            report.add("round-trip", f"{label} (ssa={ssa}): {difference}")
        if print_compilation_unit(rebuilt, ssa=ssa) != text:
            report.add("round-trip", f"{label} (ssa={ssa}): the rebuilt unit prints differently")


def check_slither(slither: Slither, checks: tuple[str, ...] = CHECKS) -> StructureReport:
    """Check every function of every compilation unit."""
    report = StructureReport()
    for index, unit in enumerate(slither.compilation_units):
        report.units += 1
        for function in _functions(unit):
            try:
                check_function(report, function, checks)
            except Exception as error:  # reported per function, the others are still checked
                report.crashes["function"] += 1
                report.add("crash", f"{function.canonical_name}: {type(error).__name__}: {error}")
        if "round-trip" in checks:
            try:
                check_round_trip(report, unit, f"unit{index}")
            except Exception as error:  # reported, the other units are still checked
                report.crashes["round-trip"] += 1
                report.add("crash", f"round trip of unit{index}: {type(error).__name__}: {error}")
    return report
