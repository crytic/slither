"""The expression tree (slither.hir) is the frontends' typed high-level IR: the parsers build it,
the lowering turns it into SlithIR. Analyses, detectors, printers and tools read SlithIR.

The modules that import the tree are frozen to the roles below. A new importer fails the test:
read SlithIR instead. A module that stops importing the tree must leave its role."""

import ast
import importlib
import pkgutil
from pathlib import Path

import slither
import slither.hir

HIR = "slither.hir"
# The former location of slither.hir, kept for code outside Slither (slither/core/expressions.py)
REEXPORT = "slither.core.expressions"
TIER = (HIR, REEXPORT, "slither.visitors.expression")
PACKAGE = Path(slither.__file__).parent

PRODUCERS = {
    "slither.solc_parsing.cfg.node",
    "slither.solc_parsing.declarations.function",
    "slither.solc_parsing.expressions.expression_parsing",
    "slither.solc_parsing.yul.evm_functions",
    "slither.solc_parsing.yul.parse_yul",
    "slither.vyper_parsing.cfg.builder",
    "slither.vyper_parsing.declarations.function",
    "slither.vyper_parsing.expressions.calls",
    "slither.vyper_parsing.expressions.expression_parsing",
    "slither.vyper_parsing.type_parsing",
    "slither.vyper_parsing.vyper_compilation_unit",
}
# Code that Slither synthesizes as expressions: initializer functions, constants evaluated by the
# interpreter, constants of IR loaded from text
SYNTHESIZED = {
    "slither.core.declarations.contract",
    "slither.slithir.interpreter.interpreter",
    "slither.slithir.text.builder",
}
# The objects that hold the tree: nodes, functions, variables, and the expression an operation
# was lowered from
HOLDERS = {
    "slither.core.cfg.node",
    "slither.core.declarations.function",
    "slither.core.variables.variable",
    "slither.slithir.operations.operation",
}
LOWERING = {
    "slither.slithir.convert",
    "slither.utils.control_flow_lowering",
    "slither.utils.expression_effects",
    "slither.visitors.slithir.evaluation_order",
    "slither.visitors.slithir.expression_to_slithir",
}
# Constants needed before SlithIR exists: array lengths, `layout at`, initializers
CONSTANTS = {
    "slither.analyses.constant_value",
    "slither.core.solidity_types.array_type",
    "slither.core.solidity_types.bounded_array_type",
    "slither.solc_parsing.declarations.contract",
}
# Detectors of syntax that SlithIR erases by design
SYNTAX_DETECTORS = {
    "slither.detectors.statements.evaluation_order",
    "slither.detectors.statements.redundant_statements",
    "slither.detectors.statements.unary",
}
ALLOWED = frozenset(PRODUCERS | SYNTHESIZED | HOLDERS | LOWERING | CONSTANTS | SYNTAX_DETECTORS)


def _module_name(path: Path) -> str:
    parts = path.relative_to(PACKAGE.parent).with_suffix("").parts
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _within(name: str, packages: tuple[str, ...]) -> bool:
    return any(name == package or name.startswith(f"{package}.") for package in packages)


def _imported_names(tree: ast.AST) -> list[str]:
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            names.append(node.module)
            names.extend(f"{node.module}.{alias.name}" for alias in node.names)
    return names


def importers(packages: tuple[str, ...]) -> set[str]:
    """The modules of Slither outside the tier that import one of `packages`"""
    found: set[str] = set()
    for path in PACKAGE.rglob("*.py"):
        module = _module_name(path)
        if _within(module, TIER):
            continue
        names = _imported_names(ast.parse(path.read_text()))
        if any(_within(name, packages) for name in names):
            found.add(module)
    return found


def test_hir_importers_are_frozen() -> None:
    found = importers(TIER)
    new = sorted(found - ALLOWED)
    gone = sorted(ALLOWED - found)
    assert not new, f"new importers of the expression tree (read SlithIR instead): {new}"
    assert not gone, f"these modules no longer import the expression tree; remove them: {gone}"


def test_slither_imports_hir_not_its_former_location() -> None:
    found = importers((REEXPORT,))
    assert not found, f"import {HIR} instead of {REEXPORT} in: {sorted(found)}"


def test_former_location_reexports_hir() -> None:
    reexport = importlib.import_module(REEXPORT)
    assert reexport.Literal is slither.hir.Literal
    for submodule in pkgutil.iter_modules(slither.hir.__path__):
        old = importlib.import_module(f"{REEXPORT}.{submodule.name}")
        assert old is importlib.import_module(f"{HIR}.{submodule.name}")
