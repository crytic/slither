"""Modules outside the Expression tier that import it. Consumers move to IR: remove a module
from ALLOWED when it stops importing the tier, and do not add new ones."""

import ast
from pathlib import Path

import slither

TIER = ("slither.core.expressions", "slither.visitors.expression")
PACKAGE = Path(slither.__file__).parent

ALLOWED = frozenset(
    {
        "slither.analyses.reentrancy.values",
        "slither.analyses.storage_pointer.propagation",
        "slither.core.cfg.node",
        "slither.core.declarations.contract",
        "slither.core.declarations.function",
        "slither.core.solidity_types.array_type",
        "slither.core.solidity_types.bounded_array_type",
        "slither.core.variables.variable",
        "slither.detectors.functions.optimism_deprecation",
        "slither.detectors.operations.cache_array_length",
        "slither.detectors.reentrancy.reentrancy",
        "slither.detectors.statements.deprecated_calls",
        "slither.detectors.statements.evaluation_order",
        "slither.detectors.statements.redundant_statements",
        "slither.detectors.statements.too_many_digits",
        "slither.detectors.statements.unary",
        "slither.detectors.variables.function_init_state_variables",
        "slither.detectors.variables.unchanged_state_variables",
        "slither.detectors.variables.unused_state_variables",
        "slither.printers.guidance.echidna",
        "slither.printers.summary.cheatcodes",
        "slither.slithir.convert",
        "slither.slithir.interpreter.interpreter",
        "slither.slithir.interpreter.operations",
        "slither.slithir.operations.operation",
        "slither.slithir.text.builder",
        "slither.slithir.utils.implicit_conversion",
        "slither.solc_parsing.cfg.node",
        "slither.solc_parsing.declarations.contract",
        "slither.solc_parsing.declarations.function",
        "slither.solc_parsing.expressions.expression_parsing",
        "slither.solc_parsing.yul.evm_functions",
        "slither.solc_parsing.yul.parse_yul",
        "slither.tools.mutator.mutators.AOR",
        "slither.tools.mutator.mutators.ASOR",
        "slither.tools.mutator.mutators.LIR",
        "slither.tools.mutator.mutators.MIA",
        "slither.tools.mutator.mutators.MWA",
        "slither.tools.mutator.mutators.UOR",
        "slither.tools.mutator.utils.initialization",
        "slither.tools.read_storage.read_storage",
        "slither.utils.control_flow_lowering",
        "slither.utils.expression_effects",
        "slither.utils.upgradeability",
        "slither.visitors.slithir.evaluation_order",
        "slither.visitors.slithir.expression_to_slithir",
        "slither.vyper_parsing.cfg.builder",
        "slither.vyper_parsing.declarations.function",
        "slither.vyper_parsing.expressions.calls",
        "slither.vyper_parsing.expressions.expression_parsing",
        "slither.vyper_parsing.type_parsing",
        "slither.vyper_parsing.vyper_compilation_unit",
    }
)


def _module_name(path: Path) -> str:
    parts = path.relative_to(PACKAGE.parent).with_suffix("").parts
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _in_tier(name: str) -> bool:
    return any(name == tier or name.startswith(f"{tier}.") for tier in TIER)


def _imported_names(tree: ast.AST) -> list[str]:
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            names.append(node.module)
            names.extend(f"{node.module}.{alias.name}" for alias in node.names)
    return names


def tier_importers() -> set[str]:
    importers: set[str] = set()
    for path in PACKAGE.rglob("*.py"):
        module = _module_name(path)
        if _in_tier(module):
            continue
        if any(_in_tier(name) for name in _imported_names(ast.parse(path.read_text()))):
            importers.add(module)
    return importers


def test_expression_tier_import_allowlist() -> None:
    importers = tier_importers()
    new = sorted(importers - ALLOWED)
    gone = sorted(ALLOWED - importers)
    assert not new, f"new importers of the Expression tier (read IR instead): {new}"
    assert not gone, f"these modules no longer import the Expression tier; remove them: {gone}"
