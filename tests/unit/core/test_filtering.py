"""The filtering stage of detector results (slither.core.filtering): each reason a result is
dropped, their order, and the CLI options and Python API that set them."""

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from slither import Slither
from slither.core.filtering import (
    Drop,
    IgnoreComments,
    PathFilter,
    ResultFilter,
    changed_lines,
    parse_diff,
    triage_key,
)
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


# crytic/slither#3137: unused ignore comments of filtered files, and of comments whose result
# a path filter dropped


def test_unused_comments_only_in_kept_files(project: Path, solc_binary_path) -> None:
    lib = project / "lib" / "Lib.sol"
    lib.write_text(
        lib.read_text().replace(
            "    uint used;", "    // slither-disable-next-line reentrancy-eth\n    uint used;"
        )
    )
    slither = Slither(
        (project / "test" / "VaultTest.sol").as_posix(),
        solc=solc_binary_path("0.8.20"),
        filter_paths=["lib/"],
    )
    slither.register_detector(UnusedStateVars)
    slither.run_detectors()
    assert not [u for u in slither.get_unused_ignore_comments() if "Lib.sol" in u["file"]]


def test_a_comment_dropping_a_path_filtered_result_is_used(project: Path, solc_binary_path) -> None:
    """unusedLib is reported in Vault: --filter-paths src/ drops the result, but the comment
    before it in lib/, a kept file, did its job"""
    lib = project / "lib" / "Lib.sol"
    lib.write_text(
        lib.read_text().replace(
            "    uint unusedLib;",
            "    // slither-disable-next-line unused-state\n    uint unusedLib;",
        )
    )
    slither = Slither(
        (project / "test" / "VaultTest.sol").as_posix(),
        solc=solc_binary_path("0.8.20"),
        filter_paths=["src/"],
    )
    slither.register_detector(UnusedStateVars)
    slither.run_detectors()
    assert [u for u in slither.get_unused_ignore_comments() if "Lib.sol" in u["file"]] == []


# crytic/slither#834: block comments


def test_block_comments_ignore(project: Path, solc_binary_path) -> None:
    vault = project / "src" / "Vault.sol"
    vault.write_text(
        vault.read_text().replace(
            "    uint unusedVault;",
            "    /* slither-disable-next-line unused-state */\n    uint unusedVault;",
        )
    )
    assert _unused(project, solc_binary_path("0.8.20")) == ["unusedLib", "unusedTest"]


def test_block_comment_ranges(tmp_path: Path) -> None:
    class Source:
        lines = [
            b"/* slither-disable-start all */",
            b"uint a;",
            b"/* slither-disable-end all */",
        ]

        def get_code_from_line(self, _file: str, line: int) -> bytes | None:
            return self.lines[line - 1] if line <= len(self.lines) else None

    comments = IgnoreComments()
    comments.parse(Source(), "f.sol")  # ty: ignore[invalid-argument-type]
    assert comments.ranges["f.sol"]["all"] == [(1, 3)]


# crytic/slither#1954: results on the lines a diff changes


DIFF = """diff --git a/src/A.sol b/src/A.sol
--- a/src/A.sol
+++ b/src/A.sol
@@ -3 +3,2 @@ contract A {
-    uint a;
+    uint b;
+    uint c;
@@ -10,2 +11,0 @@
-    x;
-    y;
diff --git a/old.sol b/old.sol
--- a/old.sol
+++ /dev/null
@@ -1 +0,0 @@
-x
"""


def test_parse_diff(tmp_path: Path) -> None:
    lines = parse_diff(DIFF, tmp_path)
    assert lines == {(tmp_path / "src/A.sol").resolve().as_posix(): {3, 4, 11, 12}}


def test_diff_drops_results_on_unchanged_lines() -> None:
    result_filter = ResultFilter()
    result_filter.diff_lines = {Path("/p/a.sol").resolve().as_posix(): {5}}
    assert result_filter.drop_reason(_result(_element("/p/a.sol", [5, 6]), rid="1")) is None
    assert result_filter.drop_reason(_result(_element("/p/a.sol", [7]), rid="2")) is (
        Drop.OUTSIDE_DIFF
    )
    assert result_filter.drop_reason(_result(_element("/p/b.sol", [5]), rid="3")) is (
        Drop.OUTSIDE_DIFF
    )


def test_slither_diff_option(project: Path, solc_binary_path) -> None:
    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=project, check=True, capture_output=True)

    git("init", "-q")
    git("-c", "user.email=t@t", "-c", "user.name=t", "add", ".")
    git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "base")
    test_file = project / "test" / "VaultTest.sol"
    test_file.write_text(test_file.read_text().replace("uint unusedTest;", "uint unusedTest2;"))
    assert _unused(project, solc_binary_path("0.8.20"), diff="HEAD") == ["unusedTest2"]
    with pytest.raises(SlitherError, match="--diff nope"):
        changed_lines("nope", project)


# crytic/slither#2300, #1138: triage keys


def test_triage_key_ignores_lines_and_absolute_paths() -> None:
    def located(line: int, absolute: str) -> dict[str, Any]:
        element = _element(absolute, [line])
        element["source_mapping"]["filename_relative"] = "src/a.sol"
        element.update({"type": "variable", "name": "x"})
        return {"check": "c", "elements": [element]}

    assert triage_key(located(3, "/home/a/p/src/a.sol")) == triage_key(
        located(9, "/home/b/q/src/a.sol")
    )
    assert triage_key(located(3, "/p/src/a.sol")) != triage_key(
        {**located(3, "/p/src/a.sol"), "check": "other"}
    )


def test_triage_survives_edits_above(project: Path, solc_binary_path) -> None:
    solc = solc_binary_path("0.8.20")
    slither = Slither((project / "test" / "VaultTest.sol").as_posix(), solc=solc)
    slither.register_detector(UnusedStateVars)
    hidden = next(r for r in slither.run_detectors()[0] if "unusedLib" in r["description"])
    slither.save_results_to_hide([hidden])
    database = (project / "slither.db.json").read_text()
    assert project.as_posix() not in database
    lib = project / "lib" / "Lib.sol"
    lib.write_text(lib.read_text().replace("contract Lib {", "\n\ncontract Lib {"))
    assert "unusedLib" not in _unused(project, solc)
