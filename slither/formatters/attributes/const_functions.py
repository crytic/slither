import re
from typing import Any

from slither.core.compilation_unit import SlitherCompilationUnit
from slither.formatters.exceptions import FormatError
from slither.formatters.utils.patches import create_patch


def custom_format(compilation_unit: SlitherCompilationUnit, result: dict[str, Any]) -> None:
    for file_scope in compilation_unit.scopes.values():
        elements = result["elements"]
        for element in elements:
            if element["type"] != "function":
                # Skip variable elements
                continue
            target_contract = file_scope.get_contract_from_name(
                element["type_specific_fields"]["parent"]["name"]
            )
            if target_contract:
                function = target_contract.get_function_from_full_name(
                    element["type_specific_fields"]["signature"]
                )
                if function:
                    parameters_src = function.parameters_src().source_mapping
                    returns_src = function.returns_src().source_mapping
                    if parameters_src is None or returns_src is None:
                        raise FormatError(f"No source mapping for {function.canonical_name}")
                    _patch(
                        compilation_unit,
                        result,
                        element["source_mapping"]["filename_absolute"],
                        int(parameters_src.start + parameters_src.length),
                        int(returns_src.start),
                    )


def _patch(
    compilation_unit: SlitherCompilationUnit,
    result: dict[str, Any],
    in_file: str,
    modify_loc_start: int,
    modify_loc_end: int,
) -> None:
    in_file_str = compilation_unit.core.source_code[in_file].encode("utf8")
    old_str_of_interest = in_file_str[modify_loc_start:modify_loc_end]
    # Find the keywords view|pure|constant and remove them
    m = re.search("(view|pure|constant)", old_str_of_interest.decode("utf8"))
    if m:
        create_patch(
            result,
            in_file,
            modify_loc_start + m.span()[0],
            modify_loc_start + m.span()[1],
            m.group(1),  # this is view|pure|constant
            "",
        )
    else:
        raise FormatError(
            "No view/pure/constant specifier exists. Regex failed to remove specifier!"
        )
