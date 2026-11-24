import os
import re
from pathlib import Path

import pytest

CORPUS = Path(__file__).parents[3] / "e2e" / "solc_parsing" / "test_data" / "compile"
TEST_DATA = Path(__file__).parent / "test_data"


# Artifacts that Slither itself fails to analyze
UNANALYZABLE = {
    "emit-0.4.8.sol",
    "emit-0.4.21.sol",
    "variabledeclaration-0.4.0.sol",
    "variabledeclaration-0.4.24.sol",
}


# The solc frontend only analyzes top level functions while it analyzes a contract: in files
# without contracts they are neither analyzed nor listed by the compilation unit, while the
# SlithIR builder lists every top level function
UNLISTED_TOP_LEVEL_FUNCTIONS = {
    "top-level-0.7.1.sol-0.7.3-compact.zip",
    "top-level-0.7.4.sol-0.8.15-compact.zip",
}


def corpus_params(zip_names: list[str]) -> list[object]:
    """Parameters for the zips, marking the known frontend divergence as expected failures."""
    reason = "the solc frontend does not list top level functions of files without contracts"
    return [
        pytest.param(name, marks=pytest.mark.xfail(strict=True, reason=reason))
        if name in UNLISTED_TOP_LEVEL_FUNCTIONS
        else name
        for name in zip_names
    ]


def latest_corpus_zips() -> list[str]:
    """The newest compiler version of every test file of the solc parsing corpus."""
    latest: dict[str, tuple[tuple[int, ...], str]] = {}
    for name in sorted(os.listdir(CORPUS)):
        match = re.match(r"(.*)-(\d+)\.(\d+)\.(\d+)-(compact|legacy)\.zip$", name)
        if match is None or match.group(1) in UNANALYZABLE:
            continue
        version = (int(match.group(2)), int(match.group(3)), int(match.group(4)))
        key = (*version, match.group(5) == "compact")
        if match.group(1) not in latest or key > latest[match.group(1)][0]:
            latest[match.group(1)] = (key, name)
    return sorted(name for _, name in latest.values())
