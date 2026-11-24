"""SSA well-formedness of every function of the parsing and detector corpora"""

import re
from pathlib import Path

import pytest
from crytic_compile.utils.zip import load_from_zip

from slither import Slither
from slither.analyses.data_dependency.data_dependency import get_all_dependencies
from slither.slithir.utils.ssa_verifier import verify_function_ssa

E2E_ROOT = Path(__file__).resolve().parent
PARSING_ROOT = E2E_ROOT / "solc_parsing" / "test_data" / "compile"
DETECTORS_ROOT = E2E_ROOT / "detectors" / "test_data"

# Defects of the non-SSA IR that the verifier reports, not SSA construction bugs
IR_DEFECTS = {
    "functioncall-0.4.0.sol-0.4.26-compact.zip": "new I assigned from an undefined temporary",
    "functioncall-0.4.5.sol-0.4.9-legacy.zip": "new I assigned from an undefined temporary",
    "user_defined_operators-0.8.19.sol-0.8.19-compact.zip": "library call result not assigned",
    "CacheArrayLength.sol-0.8.17.zip": "array.push() = v assigns a temporary twice",
}
# The IR of these files cannot be generated
UNPARSABLE = {"emit-0.4.21.sol-0.4.26-compact.zip", "emit-0.4.8.sol-0.4.20-compact.zip"}

_VERSIONED = re.compile(r"(?P<name>.*)-(?P<version>\d+\.\d+\.\d+)-(?P<flavor>legacy|compact)\.zip")


def _parsing_files() -> list[Path]:
    """One compilation per test file and minor solc version: the latest patch, compact first"""
    best: dict[tuple[str, str], tuple[tuple[int, ...], bool, Path]] = {}
    for path in PARSING_ROOT.glob("*.zip"):
        match = _VERSIONED.fullmatch(path.name)
        if match is None:
            continue
        version = tuple(int(part) for part in match["version"].split("."))
        key = (match["name"], ".".join(str(part) for part in version[:2]))
        candidate = (version, match["flavor"] == "compact", path)
        if key not in best or candidate[:2] > best[key][:2]:
            best[key] = candidate
    return sorted(entry[2] for entry in best.values())


def _cases() -> list[object]:
    files = _parsing_files() + sorted(DETECTORS_ROOT.rglob("*.zip"))
    cases: list[object] = []
    for path in files:
        if path.name in UNPARSABLE:
            continue
        marks = []
        if path.name in IR_DEFECTS:
            marks.append(pytest.mark.xfail(strict=True, reason=IR_DEFECTS[path.name]))
        cases.append(pytest.param(path, id=str(path.relative_to(E2E_ROOT)), marks=marks))
    return cases


@pytest.mark.parametrize("path", _cases())
def test_ssa_is_well_formed(path: Path) -> None:
    compilation = load_from_zip(str(path))[0]
    slither = Slither(compilation, solc_force_legacy_json=path.name.endswith("-legacy.zip"))
    violations = []
    for unit in slither.compilation_units:
        for function in [*unit.functions_and_modifiers, *unit.functions_top_level]:
            violations += verify_function_ssa(function)
    assert not violations, "\n".join(str(violation) for violation in violations)


def _ssa_fingerprint(path: Path) -> list[str]:
    slither = Slither(load_from_zip(str(path))[0])
    lines: list[str] = []
    for unit in slither.compilation_units:
        for contract in unit.contracts:
            for function in contract.functions_and_modifiers:
                lines.append(function.canonical_name)
                lines += [str(ir) for node in function.nodes for ir in node.irs_ssa]
                dependencies = get_all_dependencies(function)
                lines += sorted(
                    f"{var} <- {sorted(str(dep) for dep in deps)}"
                    for var, deps in dependencies.items()
                )
    return lines


def test_ssa_is_deterministic() -> None:
    """Versions, phi operands and data dependencies do not depend on object hashes"""
    path = PARSING_ROOT / "yul-solady.sol-0.8.27-compact.zip"
    first = _ssa_fingerprint(path)
    for _ in range(3):
        assert _ssa_fingerprint(path) == first
