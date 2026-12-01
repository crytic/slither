"""Runs the annotated tests under ui/; the syntax is documented in annotations.py.

Each file and revision is one test, so `pytest -n auto` compiles each file once on one
worker. Select files with `-k`, such as `pytest tests/unit/analyses/test_ui.py -k reentrancy`.
"""

import re
import shutil
from collections.abc import Callable
from pathlib import Path

import pytest

from tests.unit.analyses.annotations import (
    AnnotationError,
    compile_test,
    parse,
    run_checks,
)

UI = Path(__file__).resolve().parent / "ui"


def _cases() -> list[pytest.MarkDecorator | object]:
    cases: list[pytest.MarkDecorator | object] = []
    for path in sorted([*UI.rglob("*.sol"), *UI.rglob("*.vy")]):
        test = parse(path)
        bug = test.directives[None].get("known-bug")
        marks = [pytest.mark.xfail(strict=True, reason=bug)] if bug else []
        if path.suffix == ".vy" and shutil.which("vyper") is None:
            marks.append(pytest.mark.skip(reason="vyper is not installed"))
        for revision in test.revisions:
            name = path.relative_to(UI).as_posix() + (f"[{revision}]" if revision else "")
            cases.append(pytest.param(path, revision, id=name, marks=marks))
    return cases


@pytest.mark.parametrize(("path", "revision"), _cases())
def test_ui(path: Path, revision: str | None, solc_binary_path: Callable[[str], str]) -> None:
    test = parse(path)
    slither = compile_test(test, revision, solc_binary_path)
    failures = run_checks(test, revision, slither)
    if failures:
        pytest.fail("\n\n".join(str(f) for f in failures), pytrace=False)


WRONG = """\
//@ exhaustive: depends
contract C {
    uint s;
    function f(uint a, uint b) public {
        uint t = a; //~ !stale: C.s
        s = t; //~ depends: s <- b
        //~^ !depends: s <- a
        //~| depends: s <- t
    }
    function g(uint c) public returns (uint r) {
        r = c + 1; //~ value: c == 3
        //~^ depends: r <- missing
    }
}
"""


def test_failures_name_the_line_the_facts_and_the_ir(
    tmp_path: Path, solc_binary_path: Callable[[str], str]
) -> None:
    source = tmp_path / "wrong.sol"
    source.write_text(WRONG)
    test = parse(source)
    failures = run_checks(test, None, compile_test(test, None, solc_binary_path))
    report = "\n\n".join(str(f) for f in failures)
    assert f"error: `depends: s <- b` does not hold\n --> {source}:6\n" in report
    assert "actual:   s <- {a, t}" in report
    assert f"error: `!depends: s <- a` does not hold\n --> {source}:7\n" in report
    assert "s_1(uint256) := t_1(uint256)" in report
    assert re.search(r"value: c == 3` does not hold\n.*\n.*\n  actual:   c: constants \?", report)
    assert "`missing` is not declared at line 11" in report
    assert "missing:    {b}" in report and "unexpected: {a}" in report
    assert "`!stale: C.s`: no call at line 5" in report
    assert len(failures) == 6


def test_unknown_directives_are_rejected(tmp_path: Path) -> None:
    source = tmp_path / "typo.sol"
    source.write_text("//@ solcc: 0.8.28\ncontract C {}\n")
    with pytest.raises(AnnotationError, match="unknown directive `solcc`"):
        parse(source)


def test_anchors_and_revisions(tmp_path: Path) -> None:
    source = tmp_path / "anchors.vy"
    source.write_text("#@ revisions: a b\n#~v x: 1\ny = 1\n#~[b]^^ x: 2\n#~| x: 3\n")
    test = parse(source)
    assert test.revisions == ["a", "b"]
    assert [(a.line, a.body) for a in test.annotations_for("a")] == [(3, "1"), (2, "3")]
    assert [a.line for a in test.annotations_for("b")] == [3, 2, 2]
