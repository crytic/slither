"""SSA versions every variable a write through a storage reference may modify.

The SSA builder finds the aliases of storage pointers before SSA (root level), the points-to
analysis afterwards (on SSA, field-sensitive). Each write through a reference must give a new
version to every state variable and storage parameter the points-to analysis says it writes.
"""

from collections.abc import Callable
from pathlib import Path

import pytest

from slither import Slither
from slither.analyses.access_path import AllocRoot, ParamRoot, StateRoot
from slither.analyses.storage_pointer import store_targets
from slither.core.declarations.function import Function
from slither.slithir.operations import Index, Length, Member, OperationWithLValue, Phi
from slither.slithir.variables import LocalIRVariable, ReferenceVariable, StateIRVariable

TEST_DATA = Path(__file__).resolve().parent / "test_data"
PROGRAMS = [
    TEST_DATA / "ir" / "ssa_storage.sol",
    TEST_DATA / "ir" / "ssa_storage_aliases.sol",
    Path(__file__).resolve().parent / "interpreter" / "test_data" / "storage_pointers.sol",
    Path(__file__).resolve().parents[1] / "analyses" / "ui" / "storage_pointer" / "aliasing.sol",
    Path(__file__).resolve().parents[1] / "analyses" / "ui" / "storage_pointer" / "libraries.sol",
]


def _precise_families(function: Function, ir: OperationWithLValue) -> set[str] | None:
    """State variables and storage parameters the points-to analysis says ir writes"""
    paths, _ = store_targets(ir)
    families: set[str] = set()
    for path in paths:
        root = path.root
        if isinstance(root, StateRoot):
            families.add(root.variable.canonical_name)
        elif isinstance(root, ParamRoot):
            parameter = function.parameters[root.index]
            if parameter.is_storage:
                families.add(f"STORAGE_{parameter.name}")
        elif not isinstance(root, AllocRoot):
            # Unknown storage: the SSA gives every variable a new version
            return None
    return families


def _versioned_families(irs: list, position: int) -> set[str]:
    """Variables the SSA gives a new version right after the store at position"""
    families: set[str] = set()
    for ir in irs[position + 1 :]:
        if not isinstance(ir, Phi) or not isinstance(ir.lvalue, (StateIRVariable, LocalIRVariable)):
            break
        lvalue = ir.lvalue
        families.add(lvalue.canonical_name if isinstance(lvalue, StateIRVariable) else lvalue.name)
    return families


def _missing_versions(slither: Slither) -> list[str]:
    missing: list[str] = []
    for unit in slither.compilation_units:
        for function in unit.functions_and_modifiers:
            for node in function.nodes:
                irs = node.irs_ssa
                for position, ir in enumerate(irs):
                    is_store = isinstance(ir, OperationWithLValue) and isinstance(
                        ir.lvalue, ReferenceVariable
                    )
                    if not is_store or isinstance(ir, (Index, Member, Length)):
                        continue
                    origin = ir.lvalue.points_to_origin
                    if isinstance(origin, StateIRVariable):
                        continue
                    precise = _precise_families(function, ir)
                    if precise is None:
                        continue
                    lacking = precise - _versioned_families(irs, position)
                    if lacking:
                        missing.append(f"{function.canonical_name}: {ir} misses {sorted(lacking)}")
    return missing


@pytest.mark.parametrize("path", PROGRAMS, ids=lambda path: path.name)
def test_writes_through_references_version_their_targets(
    path: Path, solc_binary_path: Callable[[str], str]
) -> None:
    slither = Slither(path.as_posix(), solc=solc_binary_path("0.8.28"))
    assert _missing_versions(slither) == []
