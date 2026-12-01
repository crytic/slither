"""The filtering stage of detector results (slither.core.filtering): each reason a result is
dropped, their order, and the CLI options and Python API that set them."""

import json
from pathlib import Path
from typing import Any

import pytest

from slither import Slither
from slither.core.filtering import Drop, PathFilter, ResultFilter
from slither.detectors.statements.unused_import import UnusedImport
from slither.detectors.variables.unused_state_variables import UnusedStateVars
from slither.exceptions import SlitherError


def _element(path: str, lines: list[int] | None = None, dependency: bool = False) -> dict:
    return {
        "source_mapping": {
            "filename_absolute": path,
            "lines": lines or [1],
            "is_dependency": dependency,
        }
    }


def _result(*elements: dict, rid: str = "id", description: str = "d") -> dict[str, Any]:
    return {"id": rid, "check": "check", "description": description, "elements": list(elements)}


def test_duplicate_ids_are_dropped_even_after_a_drop() -> None:
    result_filter = ResultFilter(PathFilter(filter_paths=["lib/"]))
    assert result_filter.drop_reason(_result(_element("/p/lib/a.sol"))) is Drop.FILTERED_PATH
    assert result_filter.drop_reason(_result(_element("/p/src/a.sol"))) is Drop.DUPLICATE


def test_filter_paths_drop_a_result_with_any_element_in_a_matching_file() -> None:
    result_filter = ResultFilter(PathFilter(filter_paths=["lib/", "mocks"]))
    mixed = _result(_element("/p/src/a.sol"), _element("/p/lib/b.sol"), rid="1")
    assert result_filter.drop_reason(mixed) is Drop.FILTERED_PATH
    assert result_filter.drop_reason(_result(_element("/p/src/a.sol"), rid="2")) is None
    assert result_filter.drop_reason(_result(_element("/p/mocks/M.sol"), rid="3")) is not None


def test_include_paths_keep_a_result_with_any_element_in_a_matching_file() -> None:
    result_filter = ResultFilter(PathFilter(include_paths=["src/"]))
    mixed = _result(_element("/p/src/a.sol"), _element("/p/lib/b.sol"), rid="1")
    assert result_filter.drop_reason(mixed) is None
    assert result_filter.drop_reason(_result(_element("/p/lib/b.sol"), rid="2")) is (
        Drop.NOT_INCLUDED
    )


def test_include_paths_override_filter_paths() -> None:
    result_filter = ResultFilter(PathFilter(filter_paths=["src/"], include_paths=["src/"]))
    assert result_filter.drop_reason(_result(_element("/p/src/a.sol"))) is None
    assert not result_filter.paths.excludes_file("/p/src/a.sol")


def test_patterns_are_regular_expressions_without_leading_relative_parts() -> None:
    paths = PathFilter(filter_paths=["./test/.*\\.t\\.sol", "../../lib/", "/mocks/"])
    assert paths.excludes_file("/p/test/A.t.sol")
    assert not paths.excludes_file("/p/test/A.sol")
    assert paths.excludes_file("/p/lib/x.sol")
    assert paths.excludes_file("/p/mocks/x.sol")
    # The trailing "/" is part of the pattern
    assert not paths.excludes_file("/p/library/x.sol")
    assert not paths.excludes_file("/p/test_project/mocks.sol")


def test_a_result_without_elements_is_never_path_filtered() -> None:
    result_filter = ResultFilter(PathFilter(include_paths=["src/"]))
    assert result_filter.drop_reason(_result()) is None


def test_an_incorrect_regular_expression_fails_fast() -> None:
    with pytest.raises(SlitherError, match="--filter-paths: lib/\\("):
        PathFilter(filter_paths=["lib/("])
    with pytest.raises(SlitherError, match="--include-paths"):
        PathFilter(include_paths=["["])


def test_exclude_dependencies_drops_results_only_in_dependencies() -> None:
    result_filter = ResultFilter(exclude_dependencies=True)
    only = _result(_element("/p/a.sol", dependency=True), rid="1")
    mixed = _result(_element("/p/a.sol", dependency=True), _element("/p/b.sol"), rid="2")
    assert result_filter.drop_reason(only) is Drop.DEPENDENCY
    assert result_filter.drop_reason(mixed) is None
    assert ResultFilter().drop_reason(only) is None


def test_triage_database_drops_by_id_then_by_description() -> None:
    result_filter = ResultFilter()
    result_filter.triaged_ids.add("1")
    result_filter.previous_descriptions.add("seen")
    assert result_filter.drop_reason(_result(rid="1")) is Drop.TRIAGED
    assert result_filter.drop_reason(_result(rid="2", description="seen")) is (
        Drop.PREVIOUS_DESCRIPTION
    )
    assert result_filter.drop_reason(_result(rid="3", description="new")) is None


def test_show_ignored_findings_keeps_all_but_duplicates_and_path_filters() -> None:
    result_filter = ResultFilter(
        PathFilter(filter_paths=["lib/"]), exclude_dependencies=True, show_ignored_findings=True
    )
    result_filter.triaged_ids.add("1")
    result_filter.previous_descriptions.add("seen")
    assert result_filter.drop_reason(_result(rid="1")) is None
    assert result_filter.drop_reason(_result(rid="2", description="seen")) is None
    assert result_filter.drop_reason(_result(_element("/p/a.sol", dependency=True), rid="3")) is (
        None
    )
    assert result_filter.drop_reason(_result(_element("/p/lib/a.sol"), rid="4")) is (
        Drop.FILTERED_PATH
    )
    assert result_filter.drop_reason(_result(rid="1")) is Drop.DUPLICATE


def test_apply_keeps_order_and_drops_repetitions() -> None:
    first, second = _result(rid="1"), _result(rid="2")
    assert ResultFilter().apply([first, second, first]) == [first, second]


# End to end: the options of Slither, on a project with a source, a library and a test

PROJECT = {
    "src/Vault.sol": """
import "../lib/Lib.sol";
contract Vault is Lib {
    uint unusedVault;
    // slither-disable-next-line unused-state
    uint ignoredByNextLine;
    // slither-disable-start all
    uint ignoredByRange;
    // slither-disable-end all
    function f() external view returns (uint) { return used; }
}
""",
    "lib/Lib.sol": """
contract Lib {
    uint used;
    uint unusedLib;
    function g() external view returns (uint) { return used; }
}
""",
    "lib/Unused.sol": """
contract Unused {}
""",
    "test/VaultTest.sol": """
import "../src/Vault.sol";
import "../lib/Unused.sol";
contract VaultTest {
    Vault vault = new Vault();
    uint unusedTest;
    function t() external view returns (uint) { return vault.f(); }
}
""",
}


@pytest.fixture(name="project")
def fixture_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for name, content in PROJECT.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("pragma solidity ^0.8.0;\n" + content)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _unused(project: Path, solc: str, **kwargs: Any) -> list[str]:
    slither = Slither(
        (project / "test" / "VaultTest.sol").as_posix(),
        solc=solc,
        compile_force_framework="solc",
        **kwargs,
    )
    slither.register_detector(UnusedStateVars)
    results = [r for per_detector in slither.run_detectors() for r in per_detector]
    return sorted(e["name"] for r in results for e in r["elements"] if e["type"] == "variable")


def test_slither_options(project: Path, solc_binary_path) -> None:
    solc = solc_binary_path("0.8.20")
    everything = ["unusedLib", "unusedTest", "unusedVault"]
    assert _unused(project, solc) == everything
    assert _unused(project, solc, show_ignored_findings=True) == sorted(
        [*everything, "ignoredByNextLine", "ignoredByRange"]
    )
    assert _unused(project, solc, filter_paths=["lib/", "test/"]) == ["unusedVault"]
    assert _unused(project, solc, include_paths=["lib"]) == ["unusedLib"]
    database = project / "slither.db.json"
    database.write_text(json.dumps([{"id": "unknown", "description": "unrelated"}]))
    assert _unused(project, solc, triage_database=database.as_posix()) == everything


def test_triage_database_hides_triaged_results(project: Path, solc_binary_path) -> None:
    solc = solc_binary_path("0.8.20")
    slither = Slither((project / "test" / "VaultTest.sol").as_posix(), solc=solc)
    slither.register_detector(UnusedStateVars)
    results = slither.run_detectors()[0]
    hidden = next(r for r in results if "unusedLib" in r["description"])
    (project / "slither.db.json").write_text(json.dumps([hidden]))
    assert "unusedLib" not in _unused(project, solc)


def test_path_filters_after_construction(project: Path, solc_binary_path) -> None:
    solc = solc_binary_path("0.8.20")
    slither = Slither((project / "test" / "VaultTest.sol").as_posix(), solc=solc)
    slither.add_path_to_filter("test/")
    assert slither.result_filter.paths.filter_paths == ["test/"]
    assert slither.result_filter.paths.excludes_file((project / "test/VaultTest.sol").as_posix())
    slither.add_path_to_include("src/")
    assert not slither.result_filter.paths.excludes_file(
        (project / "test/VaultTest.sol").as_posix()
    )


def test_unused_ignore_comments_after_filtering(project: Path, solc_binary_path) -> None:
    slither = Slither(
        (project / "test" / "VaultTest.sol").as_posix(), solc=solc_binary_path("0.8.20")
    )
    slither.register_detector(UnusedStateVars)
    slither.run_detectors()
    assert slither.get_unused_ignore_comments() == []


def _unused_imports(project: Path, solc: str, **kwargs: Any) -> list[dict[str, Any]]:
    slither = Slither((project / "test" / "VaultTest.sol").as_posix(), solc=solc, **kwargs)
    slither.register_detector(UnusedImport)
    return slither.run_detectors()[0]


def test_unused_imports_are_path_filtered(project: Path, solc_binary_path) -> None:
    """unused-import results used to have no elements, so no filter applied to them"""
    solc = solc_binary_path("0.8.20")
    [result] = _unused_imports(project, solc)
    assert [(e["type"], Path(e["name"]).name) for e in result["elements"]] == [
        ("import", "Unused.sol")
    ]
    assert _unused_imports(project, solc, filter_paths=["test/"]) == []
    assert _unused_imports(project, solc, include_paths=["src/"]) == []


def test_unused_imports_honor_ignore_comments(project: Path, solc_binary_path) -> None:
    test_file = project / "test" / "VaultTest.sol"
    test_file.write_text(
        test_file.read_text().replace(
            'import "../lib/Unused.sol";',
            '// slither-disable-next-line unused-import\nimport "../lib/Unused.sol";',
        )
    )
    assert _unused_imports(project, solc_binary_path("0.8.20")) == []
