import re
from typing import Union, TYPE_CHECKING, Any

from Crypto.Hash import SHA1
from crytic_compile.utils.naming import Filename
from slither.core.context.context import Context
from slither.exceptions import SlitherException

if TYPE_CHECKING:
    from slither.core.declarations.natspec import NatSpec
    from slither.core.compilation_unit import SlitherCompilationUnit


# We split the source mapping into two objects
# The reasoning is to allow any object to just inherit from SourceMapping
# To have then everything accessible through obj.source_mapping._
# All an object needs to do is to inherits from SourceMapping
# And call set_offset at some point


_HASHED_FIELDS = frozenset({"start", "length", "filename", "end"})


class Source:
    __slots__ = (
        "_hash",
        "compilation_unit",
        "end",
        "ending_column",
        "filename",
        "is_dependency",
        "length",
        "lines",
        "start",
        "starting_column",
    )

    def __init__(self, compilation_unit: "SlitherCompilationUnit") -> None:
        # Sources are hashed many times once set (sets of references): the hash is cached
        # and reset when a hashed field changes
        self._hash: int | None = None
        self.start: int = 0
        self.length: int = 0
        self.filename: Filename = Filename("", "", "", "")
        self.is_dependency: bool = False
        self.lines: list[int] = []
        self.starting_column: int = 0
        self.ending_column: int = 0
        self.end: int = 0
        self.compilation_unit = compilation_unit

    def to_json(self) -> dict[str, Any]:
        return {
            "start": self.start,
            "length": self.length,
            # TODO investigate filename_used usecase
            # It creates non-deterministic result
            # As it sometimes refer to the relative and sometimes to the absolute
            "filename_relative": self.filename.relative,
            "filename_absolute": self.filename.absolute,
            "filename_short": self.filename.short,
            "is_dependency": self.is_dependency,
            "lines": self.lines,
            "starting_column": self.starting_column,
            "ending_column": self.ending_column,
        }

    def to_markdown(self, markdown_root: str) -> str:
        lines = self._get_lines_str(line_descr="L")
        filename_relative: str = self.filename.relative if self.filename.relative else ""
        return f"{markdown_root}{filename_relative}{lines}"

    def to_detailed_str(self) -> str:
        lines = self._get_lines_str()
        filename_short: str = self.filename.short if self.filename.short else ""
        return f"{filename_short}{lines} ({self.starting_column} - {self.ending_column})"

    def _get_lines_str(self, line_descr: str = "") -> str:
        line_prefix = self.compilation_unit.core.line_prefix

        lines = self.lines
        if not lines:
            return ""
        if len(lines) == 1:
            return f"{line_prefix}{line_descr}{lines[0]}"

        return f"{line_prefix}{line_descr}{lines[0]}-{line_descr}{lines[-1]}"

    @property
    def content(self) -> str:
        """
        Return the txt content of the Source

        Use this property instead of eg source_code[start:end]
        Above will return incorrect content if source_code contains any unicode
        because self.start and self.end are byte offsets, not char offsets

        Returns: str
        """
        # If the compilation unit was not initialized, it means that the set_offset was never called
        # on the corresponding object, which should not happen
        assert self.compilation_unit
        return (
            self.compilation_unit.core.source_code[self.filename.absolute]
            .encode("utf8")[self.start : self.end]
            .decode("utf8")
        )

    @property
    def content_hash(self) -> str:
        """
        Return sha1(self.content)

        Returns:

        """
        h = SHA1.new()
        h.update(self.content.encode("utf8"))
        return h.hexdigest()

    def __str__(self) -> str:
        lines = self._get_lines_str()
        filename_short: str = self.filename.short if self.filename.short else ""
        return f"{filename_short}{lines}"

    def __setattr__(self, name: str, value: Any) -> None:
        if name in _HASHED_FIELDS:
            object.__setattr__(self, "_hash", None)
        object.__setattr__(self, name, value)

    def __hash__(self) -> int:
        cached = self._hash
        if cached is None:
            cached = hash((self.start, self.length, self.filename.relative, self.end))
            object.__setattr__(self, "_hash", cached)
        return cached

    def __eq__(self, other: Any) -> bool:
        try:
            return (
                self.start == other.start
                and self.filename.relative == other.filename.relative
                and self.is_dependency == other.is_dependency
                and self.end == other.end
            )
        except AttributeError:
            return NotImplemented


def _compute_line(
    compilation_unit: "SlitherCompilationUnit", filename: Filename, start: int, length: int
) -> tuple[list[int], int, int]:
    """
    Compute line(s) numbers and starting/ending columns
    from a start/end offset. All numbers start from 1.

    Not done in an efficient way
    """

    crytic_compile = compilation_unit.core.crytic_compile
    assert crytic_compile is not None
    start_line, starting_column = crytic_compile.get_line_from_offset(filename, start)
    try:
        end_line, ending_column = crytic_compile.get_line_from_offset(filename, start + length)
    except KeyError:
        # This error may occur when the build is not synchronised with the source code on disk.
        # See the GitHub issue https://github.com/crytic/slither/issues/2296
        msg = f"""The source code appears to be out of sync with the build artifacts on disk.
        This discrepancy can occur after recent modifications to {filename.short}. To resolve this
        issue, consider executing the clean command of the build system (e.g. forge clean).
        """
        # We still re-raise the exception as a SlitherException here
        raise SlitherException(msg) from None

    return list(range(start_line, end_line + 1)), starting_column, ending_column


def _convert_source_mapping(offset: str, compilation_unit: "SlitherCompilationUnit") -> Source:
    """
    Convert a text offset to a real offset
    see https://solidity.readthedocs.io/en/develop/miscellaneous.html#source-mappings
    Returns:
        (dict): {'start':0, 'length':0, 'filename': 'file.sol'}
    """
    sourceUnits = compilation_unit.source_units

    position = re.findall("([0-9]*):([0-9]*):([-]?[0-9]*)", offset)
    if len(position) != 1:
        return Source(compilation_unit)

    s, l, f = position[0]
    s = int(s)
    l = int(l)
    f = int(f)

    if f not in sourceUnits:
        new_source = Source(compilation_unit)
        new_source.start = s
        new_source.length = l
        return new_source
    # Use cached filename lookup to avoid repeated expensive calls (367K+ calls per analysis)
    if f in compilation_unit._filename_lookup_cache:
        filename, is_dependency = compilation_unit._filename_lookup_cache[f]
    else:
        filename_used = sourceUnits[f]
        assert compilation_unit.core.crytic_compile
        filename = compilation_unit.core.crytic_compile.filename_lookup(filename_used)
        is_dependency = compilation_unit.core.crytic_compile.is_dependency(filename.absolute)
        compilation_unit._filename_lookup_cache[f] = (filename, is_dependency)

    (lines, starting_column, ending_column) = _compute_line(compilation_unit, filename, s, l)

    new_source = Source(compilation_unit)
    new_source.start = s
    new_source.length = l
    new_source.filename = filename
    new_source.is_dependency = is_dependency
    new_source.lines = lines
    new_source.starting_column = starting_column
    new_source.ending_column = ending_column
    new_source.end = new_source.start + l

    return new_source


class SourceMapping(Context):
    __slots__ = ("_pattern", "natspec", "references", "source_mapping")

    def __init__(self) -> None:
        super().__init__()
        self.source_mapping: Source | None = None
        self.references: list[Source] = []
        # The NatSpec comment of a declaration (slither.core.declarations.natspec), None without
        self.natspec: NatSpec | None = None

        self._pattern: str | None = None

    def set_offset(
        self, offset: Union["Source", str], compilation_unit: "SlitherCompilationUnit"
    ) -> None:
        assert compilation_unit
        if isinstance(offset, Source):
            self.source_mapping = offset
        else:
            self.source_mapping = _convert_source_mapping(offset, compilation_unit)
        self.source_mapping.compilation_unit = compilation_unit

    def add_reference_from_raw_source(
        self, offset: str, compilation_unit: "SlitherCompilationUnit"
    ) -> None:
        s = _convert_source_mapping(offset, compilation_unit)
        self.references.append(s)

    @property
    def pattern(self) -> str:
        if self._pattern is None:
            # Add " " to look after the first solidity keyword
            # name is defined by the subclasses
            return f" {getattr(self, 'name')}"  # noqa: B009 (name is not declared on SourceMapping)

        return self._pattern
