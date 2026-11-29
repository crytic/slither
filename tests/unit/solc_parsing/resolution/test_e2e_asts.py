"""
The resolver agrees with solc on the ASTs of the AST parsing tests (tests/e2e/solc_parsing),
compiled by every solc version from 0.4.0 to 0.8.x, in the legacy and compact formats.

solc < 0.4.12 reports no reference: these ASTs are only checked for crashes, and to refer to
known declarations. The other ones are checked against solc's references (with function scoped
local variables before 0.5.0).
"""

import re
from collections import defaultdict
from pathlib import Path

import pytest
from crytic_compile.utils.zip import load_from_zip

from tests.unit.solc_parsing.resolution.solc_oracle import Exports, check_against_solc

ZIPS = Path(__file__).resolve().parents[3] / "e2e" / "solc_parsing" / "test_data" / "compile"
_VERSION = re.compile(r"^(?P<test>.+)-(?P<version>0\.\d+\.\d+)-(compact|legacy)\.zip$")


def _zips_by_test() -> dict[str, list[tuple[Path, tuple[int, ...]]]]:
    by_test: dict[str, list[tuple[Path, tuple[int, ...]]]] = defaultdict(list)
    for zip_path in sorted(ZIPS.glob("*.zip")):
        match = _VERSION.match(zip_path.name)
        if match is not None:
            version = tuple(int(part) for part in match["version"].split("."))
            by_test[match["test"]].append((zip_path, version))
    return by_test


ZIPS_BY_TEST = _zips_by_test()


def _exports(version: tuple[int, ...]) -> Exports:
    if version < (0, 4, 12):
        return "none"
    # solc < 0.8.8 does not export the symbols imported with an alias (ethereum/solidity#11881)
    return "subset" if version < (0, 8, 8) else "exact"


@pytest.mark.parametrize("test_name", sorted(ZIPS_BY_TEST))
def test_resolution_matches_solc_on_all_versions(test_name: str) -> None:
    problems = []
    for zip_path, version in ZIPS_BY_TEST[test_name]:
        for crytic_compile in load_from_zip(str(zip_path)):
            for unit in crytic_compile.compilation_units.values():
                asts = {su.filename.absolute: su.ast for su in unit.source_units.values()}
                found = check_against_solc(asts, version >= (0, 5, 0), _exports(version))
                problems += [f"{zip_path.name}: {problem}" for problem in found]
    assert problems == []
