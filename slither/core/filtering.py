"""
The filtering stage of detector results.

A detector's results go through one `ResultFilter` (`slither.result_filter`), which drops a
result for the first of these reasons that applies, in this order:

1. DUPLICATE: a result with the same id was already seen (the same finding in another
   compilation unit, or from the same detector twice).
2. FILTERED_PATH / NOT_INCLUDED: with `--include-paths` (`include_paths`), a result none of
   whose elements is in a matching file; otherwise, with `--filter-paths` (`filter_paths`), a
   result one of whose elements is in a matching file. A pattern is a Python regular
   expression searched in the absolute POSIX path of the file; its leading `./`, `../` and
   `/` are stripped. `include_paths` takes precedence: `filter_paths` is ignored when both
   are given. A result without elements is never dropped here.
3. With `--show-ignored-findings` (`show_ignored_findings`), nothing below applies.
4. IGNORE_COMMENT: a `slither-disable-next-line` comment on the line before one of its
   elements, or a `slither-disable-start`/`-end` range containing one, names the detector or
   `all`.
5. TRIAGED: its id is in the triage database (`slither.db.json`) or the SARIF triage file.
6. DEPENDENCY: with `--exclude-dependencies` (`exclude_dependencies`), every element is in a
   dependency (as crytic-compile classifies files).
7. PREVIOUS_DESCRIPTION: a result of the triage database has the same description (kept for
   databases written before result ids existed).

`PathFilter.excludes_file` tells whether every result with an element in a file is dropped.

Filtered code is still analyzed (crytic/slither#2421). Skipping it would change results that
are kept, not only drop results that are filtered anyway:

- Results on kept code depend on the code that uses it: dead-code, constable-states or
  unused-state count the calls and writes of a test contract that inherits or calls the code.
- Detectors pair declarations of the whole compilation unit without any import between them:
  unimplemented-interface leaves out an interface once it finds a superset of it, so a
  filtered superset hides a kept finding.
- A result without elements is never path-filtered: solc-version reports an outdated
  compiler of a compilation unit, even one whose files are all filtered.
"""

import hashlib
import json
import posixpath
import re
import subprocess
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

from crytic_compile import CryticCompile

from slither.exceptions import SlitherError, SlitherException

_DIRECTIVES = r"([a-zA-Z0-9_,-]*)"
# A line comment, or a block comment opened on the line (/* slither-disable-next-line x */)
_OPEN = r"^\s*(?://|/\*)\s*"
_START = re.compile(rf"{_OPEN}slither-disable-start\s*{_DIRECTIVES}")
_END = re.compile(rf"{_OPEN}slither-disable-end\s*{_DIRECTIVES}")
_NEXT_LINE = re.compile(rf"{_OPEN}slither-disable-next-line\s*{_DIRECTIVES}")


class Drop(Enum):
    """Why the filtering stage drops a result (see the module)"""

    DUPLICATE = "duplicate"
    FILTERED_PATH = "filter-paths"
    NOT_INCLUDED = "include-paths"
    OUTSIDE_DIFF = "diff"
    IGNORE_COMMENT = "ignore-comment"
    TRIAGED = "triaged"
    DEPENDENCY = "exclude-dependencies"
    PREVIOUS_DESCRIPTION = "previous-description"


_LEADING_RELATIVE_PARTS = re.compile(r"^(?:\.{1,2}/|/)+")


def _relative_path_format(path: str) -> str:
    """The pattern without its leading "./", "../" and "/" (a pattern is searched in absolute
    paths); its trailing "/" is kept, so "test/" only matches a directory named test"""
    return _LEADING_RELATIVE_PARTS.sub("", path)


def _compile(patterns: Iterable[str], option: str) -> list[re.Pattern[str]]:
    compiled = []
    for pattern in patterns:
        try:
            compiled.append(re.compile(_relative_path_format(pattern)))
        except re.error as error:
            raise SlitherError(
                f"Incorrect regular expression for {option}: {pattern} ({error}). Slither "
                "supports the Python re format: https://docs.python.org/3/library/re.html"
            ) from error
    return compiled


class PathFilter:
    """The file patterns of --filter-paths and --include-paths"""

    def __init__(self, filter_paths: Iterable[str] = (), include_paths: Iterable[str] = ()):
        self._filter_paths: list[str] = []
        self._include_paths: list[str] = []
        self._filters: list[re.Pattern[str]] = []
        self._includes: list[re.Pattern[str]] = []
        self._resolved: dict[str, str] = {}
        for path in filter_paths:
            self.add_filter(path)
        for path in include_paths:
            self.add_include(path)

    def add_filter(self, pattern: str) -> None:
        self._filters += _compile([pattern], "--filter-paths")
        self._filter_paths.append(pattern)

    def add_include(self, pattern: str) -> None:
        self._includes += _compile([pattern], "--include-paths")
        self._include_paths.append(pattern)

    @property
    def filter_paths(self) -> list[str]:
        return list(self._filter_paths)

    @property
    def include_paths(self) -> list[str]:
        return list(self._include_paths)

    @property
    def is_empty(self) -> bool:
        return not self._filters and not self._includes

    def _posix(self, filename: str) -> str:
        if filename not in self._resolved:
            self._resolved[filename] = Path(filename).resolve().as_posix()
        return self._resolved[filename]

    def _any_match(self, patterns: list[re.Pattern[str]], filenames: list[str]) -> bool:
        posix = [self._posix(f) if f else f for f in filenames]
        return any(p.search(f) for p in patterns for f in posix)

    def drop_reason(self, filenames: list[str]) -> Drop | None:
        """Why a result whose elements are in filenames is dropped, if it is"""
        if self._includes:
            return None if self._any_match(self._includes, filenames) else Drop.NOT_INCLUDED
        return Drop.FILTERED_PATH if self._any_match(self._filters, filenames) else None

    def excludes_file(self, filename: str) -> bool:
        """True if every result with an element in filename is dropped"""
        return not self._includes and self._any_match(self._filters, [filename])

    def keeps_file(self, filename: str) -> bool:
        """True if a result with all its elements in filename is kept"""
        return self.drop_reason([filename]) is None


@dataclass
class _IgnoreComment:
    line: int
    kind: str  # "start", "end" or "next-line"
    detectors: list[str]


def _detectors(match: re.Match[str] | None) -> list[str]:
    if match is None:
        return []
    return [d.strip() for d in match.group(1).split(",") if d.strip()]


@dataclass
class IgnoreComments:
    """The slither-disable comments of the source files, and which of them were used"""

    # file -> detector -> (start, end) line ranges; end is infinite until a -end is found
    ranges: dict[str, dict[str, list[tuple[int, float]]]] = field(
        default_factory=lambda: defaultdict(lambda: defaultdict(list))
    )
    comments: dict[str, list[_IgnoreComment]] = field(default_factory=lambda: defaultdict(list))
    # (file, line, detector) of the comments that dropped a result
    used: set[tuple[str, int, str]] = field(default_factory=set)

    def parse(self, crytic_compile: CryticCompile, file: str) -> None:
        """Read the comments of file; malformed ranges raise"""
        line_number = 1
        while (line_bytes := crytic_compile.get_code_from_line(file, line_number)) is not None:
            text = line_bytes.decode("utf8")
            for kind, regex in (("start", _START), ("end", _END), ("next-line", _NEXT_LINE)):
                detectors = _detectors(regex.match(text))
                if detectors:
                    self.comments[file].append(_IgnoreComment(line_number, kind, detectors))
                    self._open_or_close(file, line_number, kind, detectors)
            line_number += 1

    def _open_or_close(self, file: str, line: int, kind: str, detectors: list[str]) -> None:
        for check in detectors:
            ranges = self.ranges[file][check]
            is_open = bool(ranges) and ranges[-1][1] == float("inf")
            if kind == "start":
                if is_open:
                    raise SlitherException(
                        "Consecutive slither-disable-starts without slither-disable-end in "
                        f"{file}#{line}"
                    )
                ranges.append((line, float("inf")))
            elif kind == "end":
                if not is_open:
                    raise SlitherException(
                        f"slither-disable-end without slither-disable-start in {file}#{line}"
                    )
                ranges[-1] = (ranges[-1][0], line)

    def ignores(self, crytic_compile: CryticCompile, result: dict[str, Any]) -> bool:
        """True if a comment ignores result; records the comments used"""
        check = result["check"]
        for element in result["elements"]:
            mapping = element.get("source_mapping", {})
            lines = mapping.get("lines")
            if "filename_absolute" not in mapping or not lines:
                continue
            file = posixpath.normpath(mapping["filename_absolute"])
            if self._in_range(file, lines, check):
                return True
            if self._next_line(crytic_compile, file, min(lines) - 1, check):
                return True
        return False

    def _in_range(self, file: str, lines: list[int], check: str) -> bool:
        for start, end in self.ranges[file][check] + self.ranges[file]["all"]:
            # The whole element must be inside the range
            if start < lines[0] and end > lines[-1]:
                self._mark(file, start, "start", check)
                return True
        return False

    def _next_line(self, crytic_compile: CryticCompile, file: str, line: int, check: str) -> bool:
        detectors = _detectors(_NEXT_LINE.match(_decode(crytic_compile, file, line)))
        if "all" not in detectors and check not in detectors:
            return False
        self.used.update((file, line, d) for d in detectors if d in (check, "all"))
        return True

    def _mark(self, file: str, line: int, kind: str, check: str) -> None:
        for comment in self.comments[file]:
            if comment.kind == kind and comment.line == line:
                self.used.update((file, line, d) for d in comment.detectors if d in (check, "all"))

    def unused(self, keeps_file: Callable[[str], bool] = lambda _: True) -> list[dict[str, Any]]:
        """The start and next-line comments naming a detector that dropped no result, in the
        files keeps_file accepts"""
        unused_comments = []
        for file, comments in self.comments.items():
            if not keeps_file(file):
                continue
            for comment in comments:
                if comment.kind == "end":
                    continue
                unused = [d for d in comment.detectors if (file, comment.line, d) not in self.used]
                if unused:
                    unused_comments.append(
                        {
                            "file": file,
                            "line": comment.line,
                            "comment_type": comment.kind,
                            "detectors": comment.detectors,
                            "unused_detectors": unused,
                        }
                    )
        return unused_comments


def _decode(crytic_compile: CryticCompile, file: str, line: int) -> str:
    code = crytic_compile.get_code_from_line(file, line)
    return "" if code is None else code.decode("utf8")


def _is_dependency(element: dict[str, Any]) -> bool:
    return bool(element.get("source_mapping", {}).get("is_dependency", False))


class ResultFilter:
    """The filtering stage of detector results (see the module)"""

    def __init__(
        self,
        paths: PathFilter | None = None,
        *,
        exclude_dependencies: bool = False,
        show_ignored_findings: bool = False,
    ) -> None:
        self.paths = paths if paths is not None else PathFilter()
        self.exclude_dependencies = exclude_dependencies
        self.show_ignored_findings = show_ignored_findings
        self.ignore_comments = IgnoreComments()
        self.crytic_compile: CryticCompile | None = None
        # From the triage database and the SARIF triage file
        self.triaged_ids: set[str] = set()
        self.triaged_keys: set[str] = set()
        self.previous_descriptions: set[str] = set()
        # Changed lines per absolute path: results with no element on one are dropped
        self.diff_lines: dict[str, set[int]] | None = None
        self._seen_ids: set[str] = set()

    def drop_reason(self, result: dict[str, Any]) -> Drop | None:
        """Why result is dropped, or None if it is kept. A result is a duplicate of the
        results this filter saw before, kept or not."""
        if result["id"] in self._seen_ids:
            return Drop.DUPLICATE
        self._seen_ids.add(result["id"])
        # Matched first, so that a comment ignoring a path-filtered result counts as used
        ignored = self.crytic_compile is not None and self.ignore_comments.ignores(
            self.crytic_compile, result
        )
        reason = self._selection_reason(result["elements"])
        if reason is not None:
            return reason
        if self.show_ignored_findings:
            return None
        if ignored:
            return Drop.IGNORE_COMMENT
        return self._ignored_reason(result)

    def _selection_reason(self, elements: list[dict[str, Any]]) -> Drop | None:
        """The path filters and the diff, which --show-ignored-findings does not bypass"""
        if not elements:
            return None
        mappings = [e["source_mapping"] for e in elements if "source_mapping" in e]
        filenames = [m.get("filename_absolute", "unknown") for m in mappings]
        reason = self.paths.drop_reason(filenames)
        if reason is not None:
            return reason
        if self.diff_lines is not None and not any(map(self._in_diff, mappings)):
            return Drop.OUTSIDE_DIFF
        return None

    def _in_diff(self, mapping: dict[str, Any]) -> bool:
        assert self.diff_lines is not None
        filename = mapping.get("filename_absolute")
        if not filename:
            return False
        changed = self.diff_lines.get(Path(filename).resolve().as_posix(), set())
        return any(line in changed for line in mapping.get("lines", []))

    def unused_ignore_comments(self) -> list[dict[str, Any]]:
        """The slither-disable comments that dropped no result, in the files whose results
        can be kept (a comment in a filtered file is not reported)"""
        return self.ignore_comments.unused(self.paths.keeps_file)

    def _ignored_reason(self, result: dict[str, Any]) -> Drop | None:
        elements = result["elements"]
        if result["id"] in self.triaged_ids or triage_key(result) in self.triaged_keys:
            return Drop.TRIAGED
        if self.exclude_dependencies and elements and all(_is_dependency(e) for e in elements):
            return Drop.DEPENDENCY
        if result["description"] in self.previous_descriptions:
            return Drop.PREVIOUS_DESCRIPTION
        return None

    def apply(self, results: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
        """The results kept, in order, without repetitions"""
        kept: list[dict[str, Any]] = []
        for result in results:
            if self.drop_reason(result) is None and result not in kept:
                kept.append(result)
        return kept


def _element_identity(element: dict[str, Any]) -> list[str]:
    mapping = element.get("source_mapping", {})
    parent = element.get("type_specific_fields", {}).get("parent", {})
    return [
        str(element.get("type", "")),
        str(element.get("name", "")),
        str(parent.get("name", "")) if isinstance(parent, dict) else "",
        str(mapping.get("filename_relative", "")),
    ]


def triage_key(result: dict[str, Any]) -> str:
    """The identity of a result in the triage database: its check and the type, name, parent
    and relative file of its elements. Unlike the id, it does not change when an edit moves
    the lines of the code, nor when the project is moved"""
    elements = sorted(_element_identity(e) for e in result.get("elements", []))
    text = json.dumps([result.get("check", ""), elements])
    return hashlib.sha3_256(text.encode("utf8")).hexdigest()


def triage_entry(result: dict[str, Any]) -> dict[str, Any]:
    """What the triage database keeps of a result: no absolute paths, no line numbers in the
    key"""
    return {
        "id": result["id"],
        "check": result.get("check", ""),
        "description": result.get("description", ""),
        "triage_key": triage_key(result),
    }


_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


def parse_diff(diff: str, root: Path) -> dict[str, set[int]]:
    """The lines a unified diff (git diff -U0) adds or changes, per absolute path. A hunk
    that only deletes marks the lines around the deletion."""
    lines: dict[str, set[int]] = defaultdict(set)
    current: str | None = None
    for line in diff.splitlines():
        if line.startswith("+++ "):
            target = line[4:].strip()
            current = None if target == "/dev/null" else (root / target[2:]).resolve().as_posix()
            continue
        match = _HUNK.match(line)
        if match is None or current is None:
            continue
        start, count = int(match.group(1)), int(match.group(2) or "1")
        changed = range(start, start + count) if count else range(max(start, 1), start + 2)
        lines[current].update(changed)
    return dict(lines)


def changed_lines(ref: str, directory: Path | None = None) -> dict[str, set[int]]:
    """The lines changed since the git revision ref, in the working tree of the repository
    holding directory (the current directory by default), per absolute path. Untracked
    files are not part of the diff."""
    cwd = (directory or Path.cwd()).as_posix()
    try:
        root = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=cwd,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        diff = subprocess.run(
            ["git", "diff", "--unified=0", "--no-color", "--no-ext-diff", ref, "--"],
            cwd=cwd,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError) as error:
        detail = getattr(error, "stderr", "") or str(error)
        raise SlitherError(f"--diff {ref}: git diff failed in {cwd}: {detail.strip()}") from error
    return parse_diff(diff, Path(root))
