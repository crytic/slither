from crytic_compile import CryticCompile
from slither.core.declarations import (
    Contract,
    FunctionContract,
)
from slither.core.source_mapping.source_mapping import Source, SourceMapping
from slither.exceptions import SlitherError


class DefinitionSource(Source):
    """Source of a definition, with the text of the whole declaration"""

    def __init__(self, source: Source) -> None:
        super().__init__(source.compilation_unit)
        self.txt: str = ""


def source_of(target: SourceMapping) -> Source:
    """Return the source mapping of a parsed object.

    Objects built from source code (contracts, functions, nodes, variables, expressions, ...)
    get their source mapping during parsing, so a missing one is an internal error.
    """
    source = target.source_mapping
    if source is None:
        raise SlitherError(f"{target} has no source mapping")
    return source


def get_definition(target: SourceMapping, crytic_compile: CryticCompile) -> DefinitionSource:
    try:
        pattern = target.pattern
    except AttributeError as exc:
        raise SlitherError(f"get_definition_generic not implemented for {type(target)}") from exc

    source = source_of(target)
    file_content = crytic_compile.src_content_for_file(source.filename.absolute)
    if file_content is None:
        raise SlitherError(f"Source code of {source.filename.absolute} is not available")
    txt = file_content[source.start : source.start + source.length]

    start_offset = txt.find(pattern) + 1  # remove the space

    starting_line, starting_column = crytic_compile.get_line_from_offset(
        source.filename, source.start + start_offset
    )

    ending_line, ending_column = crytic_compile.get_line_from_offset(
        source.filename, source.start + start_offset + len(pattern)
    )

    s = DefinitionSource(source)
    s.start = source.start + start_offset
    s.length = len(pattern)
    s.filename = source.filename
    s.is_dependency = source.is_dependency
    s.lines = list(range(starting_line, ending_line + 1))
    s.starting_column = starting_column
    s.ending_column = ending_column
    s.end = s.start + s.length
    s.txt = txt
    return s


def get_implementation(target: SourceMapping) -> Source:
    return source_of(target)


def get_all_implementations(target: SourceMapping, contracts: list[Contract]) -> set[Source]:
    """
    Get all implementations of a contract or function, accounting for inheritance and overrides
    """
    implementations: set[Source] = set()
    # Abstract contracts and interfaces are implemented by their children
    if isinstance(target, Contract):
        is_interface = target.is_interface
        is_implicitly_abstract = not target.is_fully_implemented
        is_explicitly_abstract = target.is_abstract
        if is_interface or is_implicitly_abstract or is_explicitly_abstract:
            for contract in contracts:
                if target in contract.immediate_inheritance:
                    implementations.add(source_of(contract))

    # Parent's virtual functions may be overridden by children
    elif isinstance(target, FunctionContract):
        for over in target.overridden_by:
            implementations.add(source_of(over))
        # Only show implemented virtual functions
        if not target.is_virtual or target.is_implemented:
            implementations.add(get_implementation(target))

    else:
        implementations.add(get_implementation(target))

    return implementations


def get_references(target: SourceMapping) -> list[Source]:
    return target.references
