import re

from crytic_compile import CryticCompile
from slither.core.declarations import (
    Contract,
    FunctionContract,
)
from slither.core.source_mapping.source_mapping import Source, SourceMapping
from slither.exceptions import SlitherError


def get_definition(target: SourceMapping, crytic_compile: CryticCompile) -> Source:
    try:
        pattern = target.pattern
    except AttributeError as exc:
        raise SlitherError(f"get_definition_generic not implemented for {type(target)}") from exc

    file_content = crytic_compile.src_content_for_file(target.source_mapping.filename.absolute)
    # Source mapping offsets are byte offsets, not character offsets. Slicing
    # the decoded text directly misaligns every definition that follows a
    # non-ASCII character, so search the UTF-8 encoding instead, as
    # Source.content does.
    file_content_bytes = file_content.encode("utf8")
    txt_bytes = file_content_bytes[
        target.source_mapping.start : target.source_mapping.start + target.source_mapping.length
    ]
    pattern_bytes = pattern.encode("utf8")

    pattern_offset = txt_bytes.find(pattern_bytes)
    if pattern_offset == -1 and pattern_bytes.startswith(b" "):
        # The name may be separated from the preceding keyword by a newline,
        # tab, or other whitespace instead of the single space in the pattern.
        match = re.search(rb"(?<!\S)" + re.escape(pattern_bytes[1:]) + rb"(?!\w)", txt_bytes)
        pattern_offset = match.start() - 1 if match else -1
    # Remove the separator; if the pattern is absent, fall back to the start
    # of the declaration instead of silently deriving an offset from -1.
    start_offset = pattern_offset + 1 if pattern_offset != -1 else 0

    starting_line, starting_column = crytic_compile.get_line_from_offset(
        target.source_mapping.filename, target.source_mapping.start + start_offset
    )

    ending_line, ending_column = crytic_compile.get_line_from_offset(
        target.source_mapping.filename,
        target.source_mapping.start + start_offset + len(pattern_bytes),
    )

    s = Source(target.source_mapping.compilation_unit)
    s.start = target.source_mapping.start + start_offset
    s.length = len(pattern_bytes)
    s.filename = target.source_mapping.filename
    s.is_dependency = target.source_mapping.is_dependency
    s.lines = list(range(starting_line, ending_line + 1))
    s.starting_column = starting_column
    s.ending_column = ending_column
    s.end = s.start + s.length
    s.txt = txt_bytes.decode("utf8")
    return s


def get_implementation(target: SourceMapping) -> Source:
    return target.source_mapping


def get_all_implementations(target: SourceMapping, contracts: list[Contract]) -> set[Source]:
    """
    Get all implementations of a contract or function, accounting for inheritance and overrides
    """
    implementations = set()
    # Abstract contracts and interfaces are implemented by their children
    if isinstance(target, Contract):
        is_interface = target.is_interface
        is_implicitly_abstract = not target.is_fully_implemented
        is_explicitly_abstract = target.is_abstract
        if is_interface or is_implicitly_abstract or is_explicitly_abstract:
            for contract in contracts:
                if target in contract.immediate_inheritance:
                    implementations.add(contract.source_mapping)

    # Parent's virtual functions may be overridden by children
    elif isinstance(target, FunctionContract):
        for over in target.overridden_by:
            implementations.add(over.source_mapping)
        # Only show implemented virtual functions
        if not target.is_virtual or target.is_implemented:
            implementations.add(get_implementation(target))

    else:
        implementations.add(get_implementation(target))

    return implementations


def get_references(target: SourceMapping) -> list[Source]:
    return target.references
