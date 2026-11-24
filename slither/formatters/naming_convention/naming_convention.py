import re
import logging
from typing import Any

from collections.abc import Callable, Sequence

from slither.core.compilation_unit import SlitherCompilationUnit
from slither.core.source_mapping.source_mapping import Source, SourceMapping
from slither.core.solidity_types.type import Type
from slither.core.variables import Variable
from slither.slithir.operations import (
    Send,
    Transfer,
    OperationWithLValue,
    HighLevelCall,
    LowLevelCall,
    InternalCall,
    InternalDynamicCall,
    Operation,
)
from slither.core.declarations import Modifier, Event
from slither.core.solidity_types import UserDefinedType, MappingType
from slither.core.declarations import Enum, Contract, Structure, Function
from slither.core.solidity_types.elementary_type import ElementaryTypeName
from slither.core.variables.local_variable import LocalVariable
from slither.formatters.exceptions import FormatError, FormatImpossible
from slither.formatters.utils.patches import create_patch

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("Slither.Format")


def custom_format(compilation_unit: SlitherCompilationUnit, result: dict[str, Any]) -> None:
    elements = result["elements"]
    for element in elements:
        target = element["additional_fields"]["target"]

        convention = element["additional_fields"]["convention"]

        if convention == "l_O_I_should_not_be_used":
            # l_O_I_should_not_be_used cannot be automatically patched
            logger.info(
                f"The following naming convention cannot be patched: \n{result['description']}"
            )
            continue

        _patch(compilation_unit, result, element, target)


# endregion
###################################################################################
###################################################################################
# region Conventions
###################################################################################
###################################################################################

KEY = "ALL_NAMES_USED"

# https://solidity.readthedocs.io/en/v0.5.11/miscellaneous.html#reserved-keywords
SOLIDITY_KEYWORDS = [
    "abstract",
    "after",
    "alias",
    "apply",
    "auto",
    "case",
    "catch",
    "copyof",
    "default",
    "define",
    "final",
    "immutable",
    "implements",
    "in",
    "inline",
    "let",
    "macro",
    "match",
    "mutable",
    "null",
    "of",
    "override",
    "partial",
    "promise",
    "reference",
    "relocatable",
    "sealed",
    "sizeof",
    "static",
    "supports",
    "switch",
    "try",
    "typedef",
    "typeof",
    "unchecked",
]

# https://solidity.readthedocs.io/en/v0.5.11/miscellaneous.html#language-grammar
SOLIDITY_KEYWORDS += [
    "pragma",
    "import",
    "contract",
    "library",
    "contract",
    "function",
    "using",
    "struct",
    "enum",
    "public",
    "private",
    "internal",
    "external",
    "calldata",
    "memory",
    "modifier",
    "view",
    "pure",
    "constant",
    "storage",
    "for",
    "if",
    "while",
    "break",
    "return",
    "throw",
    "else",
    "type",
]

SOLIDITY_KEYWORDS += ElementaryTypeName


def _name_already_use(slither: SlitherCompilationUnit, name: str) -> bool:
    # Do not convert to a name used somewhere else
    if KEY not in slither.context:
        all_names: set[str] = set()
        for contract in slither.contracts_derived:
            all_names = all_names.union({st.name for st in contract.structures})
            all_names = all_names.union({f.name for f in contract.functions_and_modifiers})
            all_names = all_names.union({e.name for e in contract.enums})
            all_names = all_names.union(
                {s.name for s in contract.state_variables if s.name is not None and s.name != ""}
            )

            for function in contract.functions:
                all_names = all_names.union(
                    {v.name for v in function.variables if v.name is not None and v.name != ""}
                )

        slither.context[KEY] = all_names
    return name in slither.context[KEY]


def _convert_CapWords(original_name: str, slither: SlitherCompilationUnit) -> str:
    name = original_name.capitalize()

    while "_" in name:
        offset = name.find("_")
        if len(name) > offset:
            name = name[0:offset] + name[offset + 1].upper() + name[offset + 1 :]

    if _name_already_use(slither, name):
        raise FormatImpossible(f"{original_name} cannot be converted to {name} (already used)")

    if name in SOLIDITY_KEYWORDS:
        raise FormatImpossible(f"{original_name} cannot be converted to {name} (Solidity keyword)")
    return name


def _convert_mixedCase(original_name: str | bytes, compilation_unit: SlitherCompilationUnit) -> str:
    if isinstance(original_name, bytes):
        name = original_name.decode("utf8")
    else:
        name = original_name

    while "_" in name:
        offset = name.find("_")
        if len(name) > offset:
            name = name[0:offset] + name[offset + 1].upper() + name[offset + 2 :]

    name = name[0].lower() + name[1:]
    if _name_already_use(compilation_unit, name):
        raise FormatImpossible(f"{original_name!s} cannot be converted to {name} (already used)")
    if name in SOLIDITY_KEYWORDS:
        raise FormatImpossible(
            f"{original_name!s} cannot be converted to {name} (Solidity keyword)"
        )
    return name


def _convert_UPPER_CASE_WITH_UNDERSCORES(
    name: str, compilation_unit: SlitherCompilationUnit
) -> str:
    if _name_already_use(compilation_unit, name.upper()):
        raise FormatImpossible(f"{name} cannot be converted to {name.upper()} (already used)")
    if name.upper() in SOLIDITY_KEYWORDS:
        raise FormatImpossible(f"{name} cannot be converted to {name.upper()} (Solidity keyword)")
    return name.upper()


TARGET_TYPE = Contract | Variable | Function | Structure | Event | Enum
CONVENTION_F_TYPE = Callable[[str, SlitherCompilationUnit], str]

conventions: dict[str, CONVENTION_F_TYPE] = {
    "CapWords": _convert_CapWords,
    "mixedCase": _convert_mixedCase,
    "UPPER_CASE_WITH_UNDERSCORES": _convert_UPPER_CASE_WITH_UNDERSCORES,
}


# endregion
###################################################################################
###################################################################################
# region Helpers
###################################################################################
###################################################################################


def _get_from_contract(
    compilation_unit: SlitherCompilationUnit, element: dict[str, Any], name: str, getter: str
) -> TARGET_TYPE | None:
    scope = compilation_unit.get_scope(element["source_mapping"]["filename_absolute"])
    contract_name = element["type_specific_fields"]["parent"]["name"]
    contract = scope.get_contract_from_name(contract_name)
    if contract is None:
        raise FormatError(f"Contract {contract_name} not found")
    target = getattr(contract, getter)(name)
    if target is None or isinstance(target, (Contract, Variable, Function, Structure, Event, Enum)):
        return target
    raise FormatError(f"Unexpected target {target} for {name}")


def _source_mapping(obj: SourceMapping) -> Source:
    source_mapping = obj.source_mapping
    if source_mapping is None:
        raise FormatError(f"No source mapping for {obj}")
    return source_mapping


# endregion
###################################################################################
###################################################################################
# region Patch dispatcher
###################################################################################
###################################################################################


def _patch(
    compilation_unit: SlitherCompilationUnit,
    result: dict[str, Any],
    element: dict[str, Any],
    _target: str,
) -> None:
    scope = compilation_unit.get_scope(element["source_mapping"]["filename_absolute"])

    target: TARGET_TYPE | None = None

    if _target == "contract":
        target = scope.get_contract_from_name(element["name"])

    elif _target == "structure":
        target = _get_from_contract(
            compilation_unit, element, element["name"], "get_structure_from_name"
        )

    elif _target == "event":
        target = _get_from_contract(
            compilation_unit, element, element["name"], "get_event_from_name"
        )

    elif _target == "function":
        # Avoid constructor (FP?)
        if element["name"] != element["type_specific_fields"]["parent"]["name"]:
            function_sig = element["type_specific_fields"]["signature"]
            target = _get_from_contract(
                compilation_unit, element, function_sig, "get_function_from_signature"
            )

    elif _target == "modifier":
        modifier_sig = element["type_specific_fields"]["signature"]
        target = _get_from_contract(
            compilation_unit, element, modifier_sig, "get_modifier_from_signature"
        )

    elif _target == "parameter":
        contract_name = element["type_specific_fields"]["parent"]["type_specific_fields"]["parent"][
            "name"
        ]
        function_sig = element["type_specific_fields"]["parent"]["type_specific_fields"][
            "signature"
        ]
        param_name = element["name"]
        contract = scope.get_contract_from_name(contract_name)
        assert contract
        function = contract.get_function_from_full_name(function_sig)
        assert function
        target = function.get_local_variable_from_name(param_name)

    elif _target in ["variable", "variable_constant"]:
        # Local variable
        if element["type_specific_fields"]["parent"] == "function":
            contract_name = element["type_specific_fields"]["parent"]["type_specific_fields"][
                "parent"
            ]["name"]
            function_sig = element["type_specific_fields"]["parent"]["type_specific_fields"][
                "signature"
            ]
            var_name = element["name"]
            contract = scope.get_contract_from_name(contract_name)
            assert contract
            function = contract.get_function_from_full_name(function_sig)
            assert function
            target = function.get_local_variable_from_name(var_name)
        # State variable
        else:
            target = _get_from_contract(
                compilation_unit, element, element["name"], "get_state_variable_from_name"
            )

    elif _target == "enum":
        target = _get_from_contract(
            compilation_unit, element, element["name"], "get_enum_from_name"
        )

    else:
        raise FormatError("Unknown naming convention! " + _target)

    assert target
    _explore(
        compilation_unit, result, target, conventions[element["additional_fields"]["convention"]]
    )


# endregion
###################################################################################
###################################################################################
# region Explore functions
###################################################################################
###################################################################################

# group 1: beginning of the from type
# group 2: beginning of the to type
# nested mapping are within the group 1
# RE_MAPPING = '[ ]*mapping[ ]*\([ ]*([\=\>\(\) a-zA-Z0-9\._\[\]]*)[ ]*=>[ ]*([a-zA-Z0-9\._\[\]]*)\)'
RE_MAPPING_FROM = rb"([a-zA-Z0-9\._\[\]]*)"
RE_MAPPING_TO = rb"([\=\>\(\) a-zA-Z0-9\._\[\]\   ]*)"
RE_MAPPING = (
    rb"[ ]*mapping[ ]*\([ ]*" + RE_MAPPING_FROM + b"[ ]*" + b"=>" + b"[ ]*" + RE_MAPPING_TO + rb"\)"
)


def _is_var_declaration(slither: SlitherCompilationUnit, filename: str, start: int) -> bool:
    """
    Detect usage of 'var ' for Solidity < 0.5
    :param slither:
    :param filename:
    :param start:
    :return:
    """
    v = "var "
    return (
        slither.core.source_code[filename].encode("utf8")[start : start + len(v)].decode("utf8")
        == v
    )


def _explore_type(
    slither: SlitherCompilationUnit,
    result: dict[str, Any],
    target: TARGET_TYPE,
    convert: CONVENTION_F_TYPE,
    custom_type: Type | list[Type] | Function | None,
    filename_source_code: str,
    start: int,
    end: int,
) -> None:
    if isinstance(custom_type, UserDefinedType):
        # Patch type based on contract/enum
        if isinstance(custom_type.type, (Enum, Contract)):
            if custom_type.type == target:
                old_str = custom_type.type.name
                new_str = convert(old_str, slither)

                loc_start = start
                if _is_var_declaration(slither, filename_source_code, start):
                    loc_end = loc_start + len("var")
                else:
                    loc_end = loc_start + len(old_str)

                create_patch(result, filename_source_code, loc_start, loc_end, old_str, new_str)

        else:
            # Patch type based on structure
            assert isinstance(custom_type.type, Structure)
            if custom_type.type == target:
                old_str = custom_type.type.name
                new_str = convert(old_str, slither)

                loc_start = start
                if _is_var_declaration(slither, filename_source_code, start):
                    loc_end = loc_start + len("var")
                else:
                    loc_end = loc_start + len(old_str)

                create_patch(result, filename_source_code, loc_start, loc_end, old_str, new_str)

            # Structure contain a list of elements, that might need patching
            # .elems return a list of VariableStructure
            _explore_variables_declaration(
                slither, list(custom_type.type.elems.values()), result, target, convert
            )

    if isinstance(custom_type, MappingType):
        # Mapping has three steps:
        # Convert the "from" type
        # Convert the "to" type
        # Convert nested type in the "to"
        # Ex: mapping (mapping (badName => uint) => uint)

        # Do the comparison twice, so we can factor together the re matching
        # type_from/type_to are types, while target is a declaration
        type_from = custom_type.type_from
        type_to = custom_type.type_to
        type_from_is_target = isinstance(type_from, UserDefinedType) and type_from.type == target
        type_to_is_target = isinstance(type_to, UserDefinedType) and type_to.type == target
        if (
            isinstance(type_to, (UserDefinedType, MappingType))
            or type_from_is_target
            or type_to_is_target
        ):
            full_txt_start = start
            full_txt_end = end
            full_txt = slither.core.source_code[filename_source_code].encode("utf8")[
                full_txt_start:full_txt_end
            ]
            re_match = re.match(RE_MAPPING, full_txt)
            assert re_match

            if isinstance(type_from, UserDefinedType) and type_from_is_target:
                old_str = type_from.type.name
                new_str = convert(old_str, slither)

                loc_start = start + re_match.start(1)
                loc_end = loc_start + len(old_str)

                create_patch(result, filename_source_code, loc_start, loc_end, old_str, new_str)

            if isinstance(type_to, UserDefinedType) and type_to_is_target:
                old_str = type_to.type.name
                new_str = convert(old_str, slither)

                loc_start = start + re_match.start(2)
                loc_end = loc_start + len(old_str)

                create_patch(result, filename_source_code, loc_start, loc_end, old_str, new_str)

            if isinstance(custom_type.type_to, (UserDefinedType, MappingType)):
                loc_start = start + re_match.start(2)
                loc_end = start + re_match.end(2)
                _explore_type(
                    slither,
                    result,
                    target,
                    convert,
                    custom_type.type_to,
                    filename_source_code,
                    loc_start,
                    loc_end,
                )


def _explore_variables_declaration(
    slither: SlitherCompilationUnit,
    variables: Sequence[Variable],
    result: dict[str, Any],
    target: TARGET_TYPE,
    convert: CONVENTION_F_TYPE,
    patch_comment: bool = False,
) -> None:
    for variable in variables:
        # First explore the type of the variable
        variable_source_mapping = _source_mapping(variable)
        filename_source_code = variable_source_mapping.filename.absolute
        full_txt_start = variable_source_mapping.start
        full_txt_end = full_txt_start + variable_source_mapping.length
        full_txt = slither.core.source_code[filename_source_code].encode("utf8")[
            full_txt_start:full_txt_end
        ]

        _explore_type(
            slither,
            result,
            target,
            convert,
            variable.type,
            filename_source_code,
            full_txt_start,
            variable_source_mapping.start + variable_source_mapping.length,
        )

        # If the variable is the target
        if variable == target:
            old_str = variable.name
            if old_str is None:
                old_str = ""
            new_str = convert(old_str, slither)

            loc_start = full_txt_start + full_txt.find(old_str.encode("utf8"))
            loc_end = loc_start + len(old_str)

            create_patch(result, filename_source_code, loc_start, loc_end, old_str, new_str)

            # Patch comment only makes sense for local variable declaration in the parameter list
            if patch_comment and isinstance(variable, LocalVariable):
                if variable_source_mapping.lines:
                    func = variable.function
                    func_source_mapping = _source_mapping(func)
                    end_line = func_source_mapping.lines[0]
                    if variable in func.parameters:
                        idx = len(func.parameters) - func.parameters.index(variable) + 1
                        first_line = end_line - idx - 2

                        potential_comments_ = slither.core.source_code[filename_source_code].encode(
                            "utf8"
                        )
                        potential_comments = potential_comments_.splitlines(keepends=True)[
                            first_line : end_line - 1
                        ]

                        idx_beginning = func_source_mapping.start
                        idx_beginning += -func_source_mapping.starting_column + 1
                        idx_beginning += -sum(len(c) for c in potential_comments)

                        old_comment = f"@param {old_str}".encode()

                        for line in potential_comments:
                            idx = line.find(old_comment)
                            if idx >= 0:
                                loc_start = idx + idx_beginning
                                loc_end = loc_start + len(old_comment)
                                new_comment = f"@param {new_str}".encode()

                                create_patch(
                                    result,
                                    filename_source_code,
                                    loc_start,
                                    loc_end,
                                    old_comment,
                                    new_comment,
                                )

                                break
                            idx_beginning += len(line)


def _explore_structures_declaration(
    slither: SlitherCompilationUnit,
    structures: Sequence[Structure],
    result: dict[str, Any],
    target: TARGET_TYPE,
    convert: CONVENTION_F_TYPE,
) -> None:
    for st in structures:
        # Explore the variable declared within the structure (VariableStructure)
        _explore_variables_declaration(slither, list(st.elems.values()), result, target, convert)

        # If the structure is the target
        if st == target:
            old_str = st.name
            new_str = convert(old_str, slither)

            st_source_mapping = _source_mapping(st)
            filename_source_code = st_source_mapping.filename.absolute
            full_txt_start = st_source_mapping.start
            full_txt_end = full_txt_start + st_source_mapping.length
            full_txt = slither.core.source_code[filename_source_code].encode("utf8")[
                full_txt_start:full_txt_end
            ]

            # The name is after the space
            matches = re.finditer(b"struct[ ]*", full_txt)
            # Look for the end offset of the largest list of ' '
            loc_start = full_txt_start + max(matches, key=lambda x: len(x.group())).end()
            loc_end = loc_start + len(old_str)

            create_patch(result, filename_source_code, loc_start, loc_end, old_str, new_str)


def _explore_events_declaration(
    slither: SlitherCompilationUnit,
    events: Sequence[Event],
    result: dict[str, Any],
    target: TARGET_TYPE,
    convert: CONVENTION_F_TYPE,
) -> None:
    for event in events:
        # Explore the parameters
        _explore_variables_declaration(slither, event.elems, result, target, convert)

        # If the event is the target
        if event == target:
            event_source_mapping = _source_mapping(event)
            filename_source_code = event_source_mapping.filename.absolute

            old_str = event.name
            new_str = convert(old_str, slither)

            loc_start = event_source_mapping.start
            loc_end = loc_start + len(old_str)

            create_patch(result, filename_source_code, loc_start, loc_end, old_str, new_str)


def get_ir_variables(ir: Operation) -> list[SourceMapping]:
    all_vars: list[SourceMapping | None] = list(ir.read)

    if isinstance(ir, (InternalCall, InternalDynamicCall, HighLevelCall)):
        all_vars += [ir.function]

    if isinstance(ir, (HighLevelCall, Send, LowLevelCall, Transfer)):
        all_vars += [ir.call_value]

    if isinstance(ir, (HighLevelCall, LowLevelCall)):
        all_vars += [ir.call_gas]

    if isinstance(ir, OperationWithLValue):
        all_vars += [ir.lvalue]

    return [v for v in all_vars if v is not None]


def _explore_irs(
    slither: SlitherCompilationUnit,
    irs: list[Operation],
    result: dict[str, Any],
    target: TARGET_TYPE,
    convert: CONVENTION_F_TYPE,
) -> None:
    if not irs:
        return
    for ir in irs:
        for v in get_ir_variables(ir):
            if target == v or (
                isinstance(target, Function)
                and isinstance(v, Function)
                and v.canonical_name == target.canonical_name
            ):
                if ir.expression is None:
                    raise FormatError(f"No expression for {ir}")
                source_mapping = _source_mapping(ir.expression)
                filename_source_code = source_mapping.filename.absolute
                full_txt_start = source_mapping.start
                full_txt_end = full_txt_start + source_mapping.length
                full_txt = slither.core.source_code[filename_source_code].encode("utf8")[
                    full_txt_start:full_txt_end
                ]

                target_name = target.name
                if target_name is None:
                    raise FormatError(f"{target} has no name")
                old_str = target_name.encode("utf8")
                if old_str not in full_txt:
                    raise FormatError(f"{target} not found in {full_txt!r} ({source_mapping}")

                new_name = convert(target_name, slither)

                counter = 0
                # Can be found multiple time on the same IR
                # We patch one by one
                while old_str in full_txt:
                    target_found_at = full_txt.find(old_str)

                    full_txt = full_txt[target_found_at + 1 :]
                    counter += target_found_at

                    loc_start = full_txt_start + counter
                    loc_end = loc_start + len(old_str)

                    create_patch(
                        result,
                        filename_source_code,
                        loc_start,
                        loc_end,
                        target_name,
                        new_name,
                    )


def _explore_functions(
    slither: SlitherCompilationUnit,
    functions: Sequence[Function],
    result: dict[str, Any],
    target: TARGET_TYPE,
    convert: CONVENTION_F_TYPE,
) -> None:
    for function in functions:
        _explore_variables_declaration(slither, function.variables, result, target, convert, True)
        _explore_irs(slither, function.all_slithir_operations(), result, target, convert)

        if isinstance(target, Function) and function.canonical_name == target.canonical_name:
            old_str = function.name
            new_str = convert(old_str, slither)

            function_source_mapping = _source_mapping(function)
            filename_source_code = function_source_mapping.filename.absolute
            full_txt_start = function_source_mapping.start
            full_txt_end = full_txt_start + function_source_mapping.length
            full_txt = slither.core.source_code[filename_source_code].encode("utf8")[
                full_txt_start:full_txt_end
            ]

            # The name is after the space
            if isinstance(target, Modifier):
                matches = re.finditer(b"modifier([ ]*)", full_txt)
            else:
                matches = re.finditer(b"function([ ]*)", full_txt)
            # Look for the end offset of the largest list of ' '
            loc_start = full_txt_start + max(matches, key=lambda x: len(x.group())).end()
            loc_end = loc_start + len(old_str)

            create_patch(result, filename_source_code, loc_start, loc_end, old_str, new_str)


def _explore_enums(
    slither: SlitherCompilationUnit,
    enums: Sequence[Enum],
    result: dict[str, Any],
    target: TARGET_TYPE,
    convert: CONVENTION_F_TYPE,
) -> None:
    for enum in enums:
        if enum == target:
            old_str = enum.name
            new_str = convert(old_str, slither)

            enum_source_mapping = _source_mapping(enum)
            filename_source_code = enum_source_mapping.filename.absolute
            full_txt_start = enum_source_mapping.start
            full_txt_end = full_txt_start + enum_source_mapping.length
            full_txt = slither.core.source_code[filename_source_code].encode("utf8")[
                full_txt_start:full_txt_end
            ]

            # The name is after the space
            matches = re.finditer(b"enum([ ]*)", full_txt)
            # Look for the end offset of the largest list of ' '
            loc_start = full_txt_start + max(matches, key=lambda x: len(x.group())).end()
            loc_end = loc_start + len(old_str)

            create_patch(result, filename_source_code, loc_start, loc_end, old_str, new_str)


def _explore_contract(
    slither: SlitherCompilationUnit,
    contract: Contract,
    result: dict[str, Any],
    target: TARGET_TYPE,
    convert: CONVENTION_F_TYPE,
) -> None:
    _explore_variables_declaration(slither, contract.state_variables, result, target, convert)
    _explore_structures_declaration(slither, contract.structures, result, target, convert)
    _explore_functions(slither, contract.functions_and_modifiers, result, target, convert)
    _explore_enums(slither, contract.enums, result, target, convert)

    if contract == target:
        contract_source_mapping = _source_mapping(contract)
        filename_source_code = contract_source_mapping.filename.absolute
        full_txt_start = contract_source_mapping.start
        full_txt_end = full_txt_start + contract_source_mapping.length
        full_txt = slither.core.source_code[filename_source_code].encode("utf8")[
            full_txt_start:full_txt_end
        ]

        old_str = contract.name
        new_str = convert(old_str, slither)

        # The name is after the space
        matches = re.finditer(b"(contract|library|interface)[ ]*", full_txt)
        # Look for the end offset of the largest list of ' '
        loc_start = full_txt_start + max(matches, key=lambda x: len(x.group())).end()

        loc_end = loc_start + len(old_str)

        create_patch(result, filename_source_code, loc_start, loc_end, old_str, new_str)


def _explore(
    compilation_unit: SlitherCompilationUnit,
    result: dict[str, Any],
    target: TARGET_TYPE,
    convert: CONVENTION_F_TYPE,
) -> None:
    for contract in compilation_unit.contracts_derived:
        _explore_contract(compilation_unit, contract, result, target, convert)


# endregion
