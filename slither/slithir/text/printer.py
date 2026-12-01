"""Print SlithIR as text, in an MLIR-like syntax.

The grammar is documented in docs/src/api/SlithIR-text.md. The printer and
slither.slithir.text.parser are inverses: parsing the printed text of a compilation unit and
printing the result yields the same text, and the rebuilt IR is structurally equal to the
original (see slither.slithir.text.compare).
"""

import json
from typing import Any, assert_never
from collections.abc import Callable, Sequence
from contextvars import ContextVar

from slither.core.cfg.node import Node, NodeType
from slither.core.cfg.scope import Scope
from slither.core.compilation_unit import SlitherCompilationUnit
from slither.core.declarations import (
    Contract,
    Enum,
    Event,
    Function,
    FunctionContract,
    Modifier,
    SolidityFunction,
    SolidityVariable,
    Structure,
)
from slither.core.declarations.custom_error import CustomError
from slither.core.declarations.pragma_directive import Pragma
from slither.core.declarations.using_for_top_level import UsingForTopLevel
from slither.core.declarations.custom_error_contract import CustomErrorContract
from slither.core.declarations.enum_contract import EnumContract
from slither.core.declarations.event_contract import EventContract
from slither.core.declarations.function import FunctionLanguage, FunctionType as FunctionKind
from slither.core.declarations.function import ModifierStatements
from slither.core.declarations.solidity_variables import SolidityCustomError, SolidityCustomRevert
from slither.analyses.storage_pointer.propagation import is_reference_type
from slither.core.declarations.structure_contract import StructureContract
from slither.core.solidity_types import (
    ArrayType,
    ElementaryType,
    FunctionType,
    MappingType,
    TypeAlias,
    TypeInformation,
    ContractType,
    UserDefinedType,
)
from slither.core.solidity_types.bounded_array_type import BoundedArrayType
from slither.core.solidity_types.function_ref_type import FunctionRefType
from slither.core.solidity_types.solidity_type import SolidityType, as_solidity_type
from slither.core.solidity_types.tuple_type import TupleType
from slither.core.solidity_types.type import Type
from slither.core.solidity_types.type_alias import TypeAliasContract
from slither.core.variables.local_variable import LocalVariable
from slither.core.variables.local_variable_init_from_tuple import LocalVariableInitFromTuple
from slither.core.variables.state_variable import StateVariable
from slither.core.variables.top_level_variable import TopLevelVariable
from slither.core.variables.variable import Variable
from slither.slithir.exceptions import SlithIRError
from slither.slithir.operations import (
    Assignment,
    Binary,
    Catch,
    Condition,
    Delete,
    EventCall,
    HighLevelCall,
    Index,
    InitArray,
    InternalCall,
    InternalDynamicCall,
    Length,
    IndexRange,
    LibraryCall,
    LowLevelCall,
    Member,
    NewArray,
    NewContract,
    NewElementaryType,
    NewStructure,
    Nop,
    Operation,
    Placeholder,
    SSAResult,
    Return,
    Send,
    SolidityCall,
    Transfer,
    TypeConversion,
    Unary,
    Unpack,
)
from slither.slithir.operations.codesize import CodeSize
from slither.core.declarations.dispatch import DispatchSite
from slither.slithir.text.lexer import is_plain_identifier, quote_name
from slither.slithir.utils.ssa_form import SSALinks, pointer_targets
from slither.slithir.variables import (
    Constant,
    LocalIRVariable,
    ReferenceVariable,
    StateIRVariable,
    TemporaryVariable,
    TupleVariable,
)

FORMAT_VERSION = 1
INDENT = "  "
DIALECT = "slithir."


class IRTextPrintError(SlithIRError):
    pass


# Contracts and top level declarations of one compilation unit can share a name (in different
# files). While printing a compilation unit, each gets a unique name in the text; its
# declaration keeps the real one.
_TEXT_NAMES: ContextVar[dict[object, str] | None] = ContextVar("slithir_text_names", default=None)

TopLevelDeclaration = Contract | Structure | Enum | TypeAlias | TopLevelVariable


def text_name(declaration: TopLevelDeclaration) -> str:
    real = declaration.name or ""
    names = _TEXT_NAMES.get()
    return real if names is None else names.get(declaration, real)


def contract_text_name(contract: Contract) -> str:
    return text_name(contract)


def _unique_names(declarations: Sequence[TopLevelDeclaration]) -> dict[object, str]:
    names: dict[object, str] = {}
    used = {d.name or "" for d in declarations}
    seen: set[str] = set()
    for declaration in declarations:
        real = declaration.name or ""
        name = real
        if name in seen:
            suffix = 1
            while real + "$" + str(suffix) in used:
                suffix += 1
            name = real + "$" + str(suffix)
            used.add(name)
        seen.add(name)
        names[declaration] = name
    return names


def _top_level_named(compilation_unit: SlitherCompilationUnit) -> list[TopLevelDeclaration]:
    """The declarations named @name in the text, contracts first"""
    return [
        *compilation_unit.contracts,
        *compilation_unit.structures_top_level,
        *compilation_unit.enums_top_level,
        *compilation_unit.type_aliases.values(),
        *compilation_unit.variables_top_level,
    ]


def _real_name(declaration: TopLevelDeclaration) -> list[str]:
    """The name attribute of a declaration printed under another name"""
    real = declaration.name or ""
    return [] if text_name(declaration) == real else [f"name = {json.dumps(real)}"]


def attribute_dict(items: Sequence[str]) -> str:
    """An MLIR attribute dictionary: {key = value, flag}, or nothing without attributes."""
    return " {" + ", ".join(items) + "}" if items else ""


def block_name(node: Node) -> str:
    return f"^bb{node.node_id}"


###################################################################################
# region Types and references
###################################################################################


def _user_defined_name(declaration: object) -> str:
    if isinstance(declaration, Contract):
        return contract_text_name(declaration)
    if isinstance(declaration, (StructureContract, EnumContract)):
        return f"{contract_text_name(declaration.contract)}.{declaration.name}"
    if isinstance(declaration, (Structure, Enum)):
        return text_name(declaration)
    raise IRTextPrintError(f"Unsupported user defined type {declaration!r}")


def _alias_name(alias: TypeAlias) -> str:
    if isinstance(alias, TypeAliasContract):
        return f"{contract_text_name(alias.contract)}.{alias.name}"
    return text_name(alias)


def format_type(t: object) -> str:
    """Format a type: a Type, a list of types formatted as a tuple, None or a function."""
    if t is None:
        return "none"
    if isinstance(t, str):
        # Some types are still the raw type string of the compiler's AST
        return json.dumps(t)
    if isinstance(t, list):
        return "(" + ", ".join(format_type(x) for x in t) + ")"
    if isinstance(t, Function):
        return "func " + function_ref(t)
    if isinstance(t, Type):
        return _format_solidity_type(as_solidity_type(t))
    raise IRTextPrintError(f"Unsupported type {t!r} ({type(t).__name__})")


def _format_function_type(t: FunctionType) -> str:
    params = ", ".join(format_type(p.type) for p in t.params)
    text = f"function({params})" + (" external" if t.is_external else "")
    if t.state_mutability != "nonpayable":
        text += f" {t.state_mutability}"
    if t.return_values:
        returns = ", ".join(format_type(r.type) for r in t.return_values)
        return f"{text} -> ({returns})"
    return text


def _format_type_information(t: TypeInformation) -> str:
    inner = t.type
    if isinstance(inner, ElementaryType):
        return f"type<{inner}>"
    return f"type<{_user_defined_name(inner)}>"


def _format_solidity_type(t: SolidityType) -> str:
    match t:
        case ElementaryType():
            return str(t)
        case BoundedArrayType():
            return f"{format_type(t.type)}[max {t.max_length}]"
        case ArrayType():
            length = "" if t.length_value is None else str(t.length_value)
            return f"{format_type(t.type)}[{length}]"
        case MappingType():
            return f"mapping<{format_type(t.type_from)}, {format_type(t.type_to)}>"
        case FunctionType():
            return _format_function_type(t)
        case UserDefinedType():
            return _user_defined_name(t.type)
        case TypeAlias():
            return _alias_name(t)
        case TypeInformation():
            return _format_type_information(t)
        case TupleType():
            return "(" + ", ".join(format_type(x) for x in t.elements) + ")"
        case FunctionRefType():
            return "func " + function_ref(t.function)
        case _:
            assert_never(t)


def _parameter_types(parameters: Sequence[Variable]) -> str:
    return "(" + ", ".join(format_type(p.type) for p in parameters) + ")"


def _dotted_part(name: str) -> str:
    """A part of a dotted reference (@C.f, @C.x), which cannot be quoted."""
    if not is_plain_identifier(name):
        raise IRTextPrintError(f"{name!r} cannot be written in a dotted reference")
    return name


def function_ref(function: Function) -> str:
    """Reference to a function: @[Contract[::Declarer].]scope.name(param types)."""
    path = ".".join(_dotted_part(part) for part in [*function.internal_scope, function.name])
    if isinstance(function, FunctionContract):
        owner = contract_text_name(function.contract)
        if function.contract_declarer is not function.contract:
            owner += "::" + contract_text_name(function.contract_declarer)
        path = owner + "." + path
    return "@" + path + _parameter_types(function.parameters)


def _event_ref(event: Event) -> str:
    prefix = f"{contract_text_name(event.contract)}." if isinstance(event, EventContract) else ""
    return "@" + prefix + event.name + _parameter_types(event.elems)


def _error_ref(error: CustomError) -> str:
    prefix = (
        f"{contract_text_name(error.contract)}." if isinstance(error, CustomErrorContract) else ""
    )
    return "@" + prefix + error.name + _parameter_types(error.parameters)


def implied_location(variable_type: object, language: str) -> str | None:
    """The location a declaration has when the text does not write one.

    In Solidity functions, value types are in the default location (they have none); reference
    types always write their location. The variables of Vyper functions are in memory.
    """
    if language == "vyper":
        return "memory"
    if language != "solidity" or is_reference_type(variable_type):
        return None
    return "default"


# endregion
###################################################################################
# region Operands
###################################################################################


def _format_constant(constant: Constant) -> str:
    value = constant.value
    if isinstance(value, bool):
        text = "true" if value else "false"
    elif isinstance(value, int):
        text = str(value)
    else:
        text = json.dumps(value)
    text += f":{format_type(constant.type)}"
    original = json.dumps(constant.original_value)
    if constant.subdenomination is not None:
        text += f" orig({original}, {constant.subdenomination})"
    elif constant.original_value != _canonical_literal(value):
        text += f" orig({original})"
    return text


def _canonical_literal(value: bool | int | str) -> str:
    """The literal the builder passes to Constant when no original literal is printed."""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


# The text names of the locals of other functions the printed function reads (its callers'
# arguments, at its entry), when their names are taken
_LOCAL_NAMES: ContextVar[dict[LocalVariable, str] | None] = ContextVar(
    "slithir_local_names", default=None
)
# Separates the function of a local from its name: %"C.g(uint256)::x", the function being
# written as its reference (function_ref) without the @
FOREIGN_SEPARATOR = "::"


def _format_local(variable: LocalVariable, ssa_index: int | None) -> str:
    base = variable.non_ssa_version
    names = _LOCAL_NAMES.get()
    text = None if names is None else names.get(base)
    if text is not None and variable.name != base.name:
        # The placeholder of what a storage parameter points to (STORAGE_x)
        text = (variable.name or "").removesuffix(base.name or "") + text
    name = "%" + quote_name(text if text is not None else variable.name or "")
    if ssa_index is None:
        return name
    name += f"#{ssa_index}"
    assert isinstance(variable, LocalIRVariable)
    pointed = pointer_targets(variable)
    if pointed:
        targets = sorted(_shallow_operand(v) for v in pointed)
        name += "{" + ", ".join(targets) + "}"
    return name


def _format_state(variable: StateVariable) -> str:
    name = f"@{contract_text_name(variable.contract)}.{_dotted_part(variable.name or '')}"
    if isinstance(variable, StateIRVariable):
        name += f"#{variable.index}"
    return name


def _format_ir_variable(variable: TemporaryVariable | ReferenceVariable | TupleVariable) -> str:
    """%3 for TMP_3, %ref.3 for REF_3, %tuple.3 for TUPLE_3."""
    kind, _, number = variable.name.rpartition("_")
    if kind == "TMP":
        return "%" + number
    return f"%{kind.lower()}.{number}"


def _shallow_operand(variable: object) -> str:
    """Operand without the storage aliases of SSA locals (used inside alias sets)."""
    if isinstance(variable, LocalIRVariable):
        return _format_local(variable, None) + f"#{variable.index}"
    return format_operand(variable)


def _format_signature_operand(value: object) -> str | None:
    """Events, custom errors and Solidity functions, or None for other values."""
    if isinstance(value, Event):
        return "event " + _event_ref(value)
    if isinstance(value, CustomError):
        return "error " + _error_ref(value)
    if isinstance(value, SolidityCustomRevert):
        return "revert " + _error_ref(value.custom_error)
    if isinstance(value, SolidityCustomError):
        return "error_value " + _error_ref(value.custom_error)
    if isinstance(value, SolidityFunction):
        return f"solfn {json.dumps(value.name)}"
    return None


def _format_declaration_operand(value: object) -> str | None:
    if isinstance(value, Contract):
        return f"contract @{contract_text_name(value)}"
    if isinstance(value, Function):
        return "func " + function_ref(value)
    if isinstance(value, (Structure, Enum)):
        kind = "struct" if isinstance(value, Structure) else "enum"
        return f"{kind} @{_user_defined_name(value)}"
    if isinstance(value, Type):
        return "type " + format_type(value)
    return _format_signature_operand(value)


def _format_named_variable(value: object) -> str | None:
    """Local, state and top level variables, or None for other values."""
    if isinstance(value, LocalIRVariable):
        return _format_local(value, value.index)
    if isinstance(value, LocalVariable):
        return _format_local(value, None)
    if isinstance(value, StateVariable):
        return _format_state(value)
    if isinstance(value, TopLevelVariable):
        return "@" + quote_name(text_name(value))
    return None


def _format_variable_operand(value: object) -> str | None:
    if isinstance(value, Constant):
        return _format_constant(value)
    if isinstance(value, (TemporaryVariable, ReferenceVariable, TupleVariable)):
        return _format_ir_variable(value)
    if isinstance(value, SolidityVariable):
        return value.name
    return _format_named_variable(value)


def format_operand(value: object) -> str:
    if isinstance(value, list):
        return "[" + ", ".join(format_operand(v) for v in value) + "]"
    text = _format_variable_operand(value)
    if text is None:
        text = _format_declaration_operand(value)
    if text is None:
        raise IRTextPrintError(f"Unsupported operand {value!r} ({type(value).__name__})")
    return text


def _format_arguments(arguments: Sequence[object]) -> str:
    return "(" + ", ".join(format_operand(a) for a in arguments) + ")"


def _is_ir_variable(variable: object) -> bool:
    return isinstance(variable, (TemporaryVariable, ReferenceVariable, TupleVariable))


# endregion
###################################################################################
# region Operations
###################################################################################

# What follows the mnemonic, and the attributes of the operation
Formatted = tuple[str, list[str]]

BINARY_MNEMONICS = {
    "**": "pow",
    "*": "mul",
    "/": "div",
    "%": "mod",
    "+": "add",
    "-": "sub",
    "<<": "shl",
    ">>": "shr",
    "&": "and",
    "^": "xor",
    "|": "or",
    "<": "lt",
    ">": "gt",
    "<=": "le",
    ">=": "ge",
    "==": "eq",
    "!=": "ne",
    "&&": "land",
    "||": "lor",
}
UNARY_MNEMONICS = {"!": "not", "~": "bnot"}


def _attributes(op: Operation, names: Sequence[str]) -> list[str]:
    """Optional "key = value" attributes, printed only when the operation has them."""
    items = []
    for name in names:
        value = getattr(op, name)
        if value is None:
            continue
        key = name.removeprefix("call_") if name != "call_id" else name
        if name == "names":
            items.append("names = [" + ", ".join(json.dumps(n) for n in value) + "]")
        elif name == "call_id":
            items.append(f"call_id = {json.dumps(value)}")
        else:
            items.append(f"{key} = {format_operand(value)}")
    return items


def _nargs(nbr_arguments: int, arguments: Sequence[object]) -> list[str]:
    return [] if nbr_arguments == len(arguments) else [f"nargs = {nbr_arguments}"]


def _format_assignment(op: Assignment) -> Formatted:
    lvalue_type = format_type(op.lvalue.type) if op.lvalue else "none"
    return_type = format_type(op.variable_return_type)
    attributes = [f"rtype = {return_type}"] if return_type != lvalue_type else []
    return f"assign {format_operand(op.rvalue)}", attributes


def _format_binary(op: Binary) -> Formatted:
    left = format_operand(op.variable_left)
    right = format_operand(op.variable_right)
    return f"{BINARY_MNEMONICS[op.type.value]} {left}, {right}", []


def format_dispatch(site: DispatchSite) -> str:
    """kind @Target.f(types) from @Declarer"""
    declarer = contract_text_name(site.declarer)
    return f"{site.kind.value} {function_ref(site.target)} from @{declarer}"


def _dispatch_attribute(site: DispatchSite | None) -> list[str]:
    return [] if site is None else [f"dispatch = {format_dispatch(site)}"]


def _format_internal_call(op: InternalCall) -> Formatted:
    if op.function is None:
        raise IRTextPrintError(f"Unresolved internal call {op.function_name}")
    text = f"call {function_ref(op.function)}{_format_arguments(op.arguments)}"
    attributes = _nargs(op.nbr_arguments, op.arguments) + _attributes(op, ["names"])
    return text, attributes + _dispatch_attribute(op.dispatch)


def _format_high_level_call(op: HighLevelCall) -> Formatted:
    kind = "library" if isinstance(op, LibraryCall) else "external"
    text = f"call.{kind} {format_operand(op.destination)}, {json.dumps(op.function_name.value)}"
    attributes = _nargs(op.nbr_arguments, op.arguments)
    target = op.called_function or op.called_getter
    if target is not None:
        attributes.append(f"target = {format_operand(target)}")
    attributes += _attributes(op, ["call_value", "call_gas", "call_default", "call_id", "names"])
    if op.skip_contract_check:
        attributes.append("skip_contract_check")
    attributes += _dispatch_attribute(op.dispatch)
    return text + _format_arguments(op.arguments), attributes


def _format_low_level_call(op: LowLevelCall) -> Formatted:
    text = f"call.low_level {format_operand(op.destination)}, {json.dumps(op.function_name.value)}"
    attributes = _nargs(op.nbr_arguments, op.arguments)
    attributes += _attributes(op, ["call_value", "call_gas", "call_id"])
    return text + _format_arguments(op.arguments), attributes


def _format_solidity_call(op: SolidityCall) -> Formatted:
    """call.builtin of Solidity functions; revert_error and error_value of custom errors"""
    function = op.function
    if isinstance(function, (SolidityCustomRevert, SolidityCustomError)):
        kind = "revert_error" if isinstance(function, SolidityCustomRevert) else "error_value"
        callee = kind + " " + _error_ref(function.custom_error)
        default = function.return_type
    else:
        callee = "call.builtin " + json.dumps(function.name)
        default = SolidityFunction(function.name).return_type
    attributes = _nargs(op.nbr_arguments, op.arguments)
    if [str(t) for t in function.return_type] != [str(t) for t in default]:
        attributes.append(f"returns = {format_type(list(function.return_type))}")
    attributes += _attributes(op, ["names"])
    if not op.revert_on_failure:
        attributes.append("no_revert_on_failure")
    return callee + _format_arguments(op.arguments), attributes


def _format_dynamic_call(op: InternalDynamicCall) -> Formatted:
    text = f"call.indirect {format_operand(op.function)}{_format_arguments(op.arguments)}"
    attributes = [f"ftype = {format_type(op.function_type)}"]
    return text, attributes + _attributes(op, ["call_value", "call_gas", "call_id"])


def _format_new_contract(op: NewContract) -> Formatted:
    name = _user_defined_name(op.contract_name.type)
    text = f"new_contract @{name}{_format_arguments(op.arguments)}"
    return text, _attributes(op, ["call_value", "call_salt", "call_id", "names"])


def _incoming_operand(value: object) -> str:
    """A value from another function; IR variables carry their type, as they can come from a
    caller"""
    text = format_operand(value)
    if _is_ir_variable(value):
        text += f": {format_type(getattr(value, 'type', None))}"
    points_to = getattr(value, "points_to", None)
    if isinstance(value, ReferenceVariable) and points_to is not None:
        text += f" {{points_to = {format_operand(points_to)}}}"
    return text


def _value_list(values: list[Any]) -> str:
    """[v, ...]: values from other functions, sorted (they come from sets)"""
    return "[" + ", ".join(sorted(_incoming_operand(v) for v in values)) + "]"


def _format_result(result: SSAResult, links: SSALinks) -> str:
    """kind(previous, sources...): the sources come from sets, they are sorted"""
    values = [
        format_operand(result.previous),
        *sorted(_incoming_operand(v) for v in links.sources(result)),
    ]
    return f"{result.kind.value}({', '.join(values)})"


def _format_event_call(op: EventCall) -> Formatted:
    name = op.name.value if isinstance(op.name, Constant) else op.name
    return f"emit {json.dumps(name)}{_format_arguments(op.arguments)}", _attributes(op, ["names"])


def _format_member(op: Member) -> Formatted:
    left, right = format_operand(op.variable_left), format_operand(op.variable_right)
    return f"member {left}, {right}", _attributes(op, ["call_value", "call_gas"])


def _format_transfer(op: Send | Transfer) -> Formatted:
    mnemonic = "send" if isinstance(op, Send) else "transfer"
    return f"{mnemonic} {format_operand(op.destination)}", _attributes(op, ["call_value"])


def _format_return(op: Return) -> Formatted:
    values = ", ".join(format_operand(v) for v in op.values)
    return ("return " + values).rstrip(), []


def _plain(text: str) -> Formatted:
    return text, []


_OPERATION_FORMATTERS: dict[type, Callable[..., Formatted]] = {
    Assignment: _format_assignment,
    Binary: _format_binary,
    Unary: lambda op: _plain(f"{UNARY_MNEMONICS[op.type.value]} {format_operand(op.rvalue)}"),
    Index: lambda op: _plain(
        f"index {format_operand(op.variable_left)}[{format_operand(op.variable_right)}]"
    ),
    Member: _format_member,
    Length: lambda op: _plain(f"length {format_operand(op.value)}"),
    IndexRange: lambda op: (
        f"index_range {format_operand(op.base)}",
        _attributes(op, ["start", "end"]),
    ),
    CodeSize: lambda op: _plain(f"codesize {format_operand(op.value)}"),
    Delete: lambda op: _plain(f"delete {format_operand(op.variable)}"),
    Condition: lambda op: _plain(f"condition {format_operand(op.value)}"),
    Return: _format_return,
    EventCall: _format_event_call,
    InitArray: lambda op: _plain(f"init_array {format_operand(op.init_values)}"),
    InternalCall: _format_internal_call,
    InternalDynamicCall: _format_dynamic_call,
    HighLevelCall: _format_high_level_call,
    LibraryCall: _format_high_level_call,
    LowLevelCall: _format_low_level_call,
    SolidityCall: _format_solidity_call,
    Send: _format_transfer,
    Transfer: _format_transfer,
    TypeConversion: lambda op: _plain(
        f"convert {format_operand(op.variable)} to {format_type(op.type)}"
    ),
    Unpack: lambda op: _plain(f"unpack {format_operand(op.tuple)}[{op.index}]"),
    NewArray: lambda op: _plain(
        f"new_array {format_type(op.array_type)}{_format_arguments(op.arguments)}"
    ),
    NewContract: _format_new_contract,
    NewStructure: lambda op: (
        f"new_struct @{_user_defined_name(op.structure)}{_format_arguments(op.arguments)}",
        _attributes(op, ["names"]),
    ),
    NewElementaryType: lambda op: _plain(
        f"new_elementary {op.type}{_format_arguments(op.arguments)}"
    ),
    Placeholder: lambda _op: _plain("placeholder"),
    Nop: lambda _op: _plain("nop"),
    Catch: lambda op: _plain(f"catch {op.kind.value}"),
}


def format_operation(op: Operation, links: SSALinks) -> str:
    """The text of op; links: those of the binding printed, for the sources of its results"""
    formatter = _OPERATION_FORMATTERS.get(type(op))
    if formatter is None:
        raise IRTextPrintError(f"Unsupported operation {type(op).__name__}: {op}")
    text, attributes = formatter(op)
    text = DIALECT + text
    lvalue = op.lvalue
    results = op.ssa_results
    names = [format_operand(r.lvalue) for r in results]
    if lvalue is not None:
        names.insert(0, format_operand(lvalue))
        points_to = getattr(lvalue, "points_to", None)
        if isinstance(lvalue, ReferenceVariable) and points_to is not None:
            attributes.append(f"points_to = {format_operand(points_to)}")
    if results:
        formatted = ", ".join(_format_result(r, links) for r in results)
        attributes.append(f"results = [{formatted}]")
    text += attribute_dict(attributes)
    if names:
        text = f"{', '.join(names)} = {text}"
    if lvalue is not None and _is_ir_variable(lvalue):
        text += f" : {format_type(lvalue.type)}"
    return text


# endregion
###################################################################################
# region Control flow
###################################################################################

NODE_KINDS = {
    NodeType.ENTRYPOINT: "entry_point",
    NodeType.EXPRESSION: "expression",
    NodeType.RETURN: "return",
    NodeType.IF: "if",
    NodeType.VARIABLE: "variable",
    NodeType.ASSEMBLY: "assembly",
    NodeType.ENDASSEMBLY: "end_assembly",
    NodeType.IFLOOP: "if_loop",
    NodeType.ENDIF: "end_if",
    NodeType.STARTLOOP: "start_loop",
    NodeType.ENDLOOP: "end_loop",
    NodeType.THROW: "throw",
    NodeType.BREAK: "break",
    NodeType.CONTINUE: "continue",
    NodeType.PLACEHOLDER: "placeholder",
    NodeType.TRY: "try",
    NodeType.CATCH_NORMAL: "catch_normal",
    NodeType.CATCH_ERROR: "catch_error",
    NodeType.ENDTRY: "end_try",
    NodeType.OTHER_ENTRYPOINT: "other_entry_point",
}


def _successor(node: Node, son: Node, ssa: bool) -> str:
    """^bbN, with the arguments of the son's block parameters in SSA."""
    text = block_name(son)
    args = node.ssa_jump_args(son) if ssa else None
    if args is not None and len(args) > 0:
        text += "(" + ", ".join(format_operand(a) for a in args) + ")"
    return text


def _folds_condition(node: Node, operations: Sequence[Operation]) -> bool:
    """An if (or loop condition) whose last operation is its condition ends with cond_br."""
    return (
        node.type in (NodeType.IF, NodeType.IFLOOP)
        and len(node.sons) == 2
        and len(operations) > 0
        and isinstance(operations[-1], Condition)
    )


def terminator(
    node: Node, operations: Sequence[Operation], ssa: bool, links: SSALinks
) -> list[str]:
    """The lines ending the block of node, given the operations of its last printed section."""
    successors = [_successor(node, son, ssa) for son in node.sons]
    if _folds_condition(node, operations):
        condition = operations[-1]
        assert isinstance(condition, Condition)
        lines = [format_operation(op, links) for op in operations[:-1]]
        value = format_operand(condition.value)
        return [*lines, f"{DIALECT}cond_br {value}, " + ", ".join(successors)]
    lines = [format_operation(op, links) for op in operations]
    if successors:
        return [*lines, f"{DIALECT}br " + ", ".join(successors)]
    if operations and isinstance(operations[-1], Return):
        return lines
    return [*lines, f"{DIALECT}exit"]


def _scope_attributes(node: Node) -> list[str]:
    items = []
    scope = node.scope
    if scope.is_checked != node.function.is_checked:
        items.append("checked" if scope.is_checked else "unchecked")
    if isinstance(scope, Scope) and scope.is_yul:
        items.append("yul")
    if not node.is_reachable:
        items.append("dead")
    return items


def _clause(node: Node) -> list[str]:
    clause = node.try_catch_clause
    if clause is None:
        return []
    params = ", ".join("none" if p is None else format_operand(p) for p in clause.parameters)
    return [f"clause = {clause.kind.name.lower()}({params})"]


def _block_label(node: Node, ssa: bool, links: SSALinks) -> str:
    text = block_name(node)
    if ssa and node.ssa_block_params:
        params = [f"{format_operand(p)}: {format_type(p.type)}" for p in node.ssa_block_params]
        text += "(" + ", ".join(params) + ")"
    attributes = _scope_attributes(node)
    if ssa and node is links.entry and len(links.entry_args) > 0:
        values = ", ".join(_value_list(values) for values in links.entry_args)
        attributes.append(f"entry_args = [{values}]")
    values = _dispatch_values(node)
    if values:
        attributes.append(f"dispatch = [{', '.join(values)}]")
    if node.variable_declaration is not None:
        attributes.append(f"decl = {format_operand(node.variable_declaration)}")
    if node.inline_asm is not None:
        if not isinstance(node.inline_asm, str):
            raise IRTextPrintError(f"node {node.node_id}: inline assembly is not source text")
        attributes.append(f"asm = {json.dumps(node.inline_asm)}")
    attributes += _clause(node)
    return f"{text} {NODE_KINDS[node.type]}{attribute_dict(attributes)}:"


def _dispatch_values(node: Node) -> list[str]:
    """@F.f(types) -> site of each function value the IR refers to, sorted"""
    values = [
        f"{function_ref(value)} -> {'several' if site is None else format_dispatch(site)}"
        for value, site in node.dispatch_sites.items()
    ]
    return sorted(values)


def _modifier_statement(
    keyword: str,
    statement: ModifierStatements[Function] | ModifierStatements[Contract],
    invoked: Function | Contract,
) -> str:
    """invoked: the modifier the statement runs in the binding, or the base contract"""
    nodes = ", ".join(block_name(n) for n in statement.nodes)
    attributes = [f"entry = {block_name(statement.entry_point)}", f"nodes = [{nodes}]"]
    if statement.in_inheritance_list:
        attributes.append("inheritance_list")
    return f"{DIALECT}{keyword} {format_operand(invoked)}{attribute_dict(attributes)}"


# endregion
###################################################################################
# region Declarations
###################################################################################


def _language(function: Function) -> str:
    if function.function_language is FunctionLanguage.Solidity:
        return "solidity" if function.compilation_unit.is_solidity else "vyper"
    return function.function_language.name.lower()


def format_variable_declaration(variable: Variable, language: str = "") -> str:
    """[%name: ]type [location] [{attributes}]; the location is left out when implied."""
    text = ""
    names = _LOCAL_NAMES.get()
    name = (
        names.get(variable) if names is not None and isinstance(variable, LocalVariable) else None
    )
    name = name if name is not None else variable.name
    if name is not None and name != "":
        text = "%" + quote_name(name) + ": "
    text += format_type(variable.type)
    location = getattr(variable, "location", None)
    if location != implied_location(variable.type, language):
        text += f" {location or 'none'}"
    attributes = []
    if isinstance(variable, LocalVariableInitFromTuple):
        index = variable.tuple_index
        attributes.append(f"from_tuple = {'none' if index is None else index}")
    if getattr(variable, "indexed", False):
        attributes.append("indexed")
    return text + attribute_dict(attributes)


def _format_parameters(variables: Sequence[Variable], language: str) -> str:
    declarations = (format_variable_declaration(v, language) for v in variables)
    return "(" + ", ".join(declarations) + ")"


def _function_flags(function: Function) -> list[str]:
    flags = {
        "view": function.view,
        "pure": function.pure,
        "payable": function.payable,
        "virtual": function.is_virtual,
        "shadowed": function.is_shadowed,
        "shadows": function.shadows,
        "unimplemented": not function.is_implemented,
        "implicit": function.is_implicit_constructor,
    }
    return [name for name, value in flags.items() if value]


def _function_attributes(function: Function) -> list[str]:
    attributes = _function_flags(function)
    if function.function_type is None:
        attributes.append("kind = none")
    elif function.function_type is not FunctionKind.NORMAL:
        attributes.append(f"kind = {function.function_type.name.lower()}")
    if function.function_language is not FunctionLanguage.Solidity:
        attributes.append(f"language = {function.function_language.name.lower()}")
    if function.internal_scope:
        scope = ", ".join(json.dumps(s) for s in function.internal_scope)
        attributes.append(f"scope = [{scope}]")
    if (
        isinstance(function, FunctionContract)
        and function.contract_declarer is not function.contract
    ):
        attributes.append(f"from = @{contract_text_name(function.contract_declarer)}")
    if function.overrides:
        bases = ", ".join(sorted("func " + function_ref(f) for f in function.overrides))
        attributes.append(f"overrides = [{bases}]")
    entry = function.entry_point
    if function.nodes and entry is not function.nodes[0]:
        attributes.append("entry = " + ("none" if entry is None else block_name(entry)))
    return attributes


def _function_header(function: Function, unlisted: bool) -> str:
    keyword = "modifier" if isinstance(function, Modifier) else "func"
    language = _language(function)
    # Some Yul and top level functions never get a visibility; the property asserts it is set
    visibility = function._visibility
    header = DIALECT + keyword + ("" if visibility is None else " " + visibility)
    header += f" @{quote_name(function.name)}"
    header += _format_parameters(function.parameters, language)
    if function.returns:
        header += " -> " + _format_parameters(function.returns, language)
    attributes = _function_attributes(function) + (["unlisted"] if unlisted else [])
    if attributes:
        header += " attributes" + attribute_dict(attributes)
    return header


def _has_ssa(node: Node) -> bool:
    return bool(node.irs_ssa or node.ssa_block_params)


class IRPrinter:
    """Print the IR of compilation units, contracts and functions.

    irs: print the non-SSA IR of every block; ssa: print its SSA IR (after "ssa:" when both).
    """

    def __init__(self, irs: bool = True, ssa: bool = False) -> None:
        if not irs and not ssa:
            raise IRTextPrintError("Nothing to print: enable irs or ssa")
        self.irs = irs
        self.ssa = ssa
        # The locals the function being printed uses and does not list
        self._unlisted: list[LocalVariable] = []

    def _sections(self, node: Node) -> list[list[Operation]]:
        sections: list[list[Operation]] = [list(node.irs)] if self.irs else []
        if self.ssa and _has_ssa(node):
            sections.append(list(node.irs_ssa))
        return sections

    def _block(self, node: Node, indent: str, links: SSALinks) -> list[str]:
        lines: list[str] = [indent + _block_label(node, self.ssa, links)]
        sections = self._sections(node)
        last: list[Operation] = sections.pop() if sections else []
        for section in sections:
            lines += [indent + INDENT + format_operation(op, links) for op in section]
        if self.irs and self.ssa and _has_ssa(node):
            lines.append(indent + "ssa:")
        lines += [indent + INDENT + line for line in terminator(node, last, self.ssa, links)]
        return lines

    def _declaration_lines(self, function: Function) -> list[str]:
        """The locals of a function and its modifier and base constructor calls."""
        language = _language(function)
        declared = {id(v) for v in function.parameters + function.returns}
        lines = [
            f"{DIALECT}var " + format_variable_declaration(v, language)
            for v in function.variables
            if id(v) not in declared
        ]
        lines += [
            f"{DIALECT}local " + format_variable_declaration(v, language) for v in self._unlisted
        ]
        lines += [
            _modifier_statement("modifier_call", s, function.modifier_of(s))
            for s in function.modifiers_statements
        ]
        lines += [
            _modifier_statement("base_constructor_call", s, s.modifier)
            for s in function.explicit_base_constructor_calls_statements
        ]
        if self.ssa and (function.parameters_ssa or function.returns_ssa):
            params = ", ".join(format_operand(v) for v in function.parameters_ssa)
            returns = ", ".join(format_operand(v) for v in function.returns_ssa)
            lines.append(f"{DIALECT}ssa_signature({params}) -> ({returns})")
        return lines

    def function(self, function: Function, indent: int = 0, unlisted: bool = False) -> list[str]:
        """unlisted: a top level function the compilation unit does not list (nested Yul)."""
        prefix = INDENT * indent
        header = prefix + _function_header(function, unlisted)
        locals_ = _unlisted_locals(function, self.ssa)
        names = _local_text_names(function, locals_)
        own = [v for v in locals_ if v.function is function]
        foreign = [v for v in locals_ if v.function is not function]
        self._unlisted = own + sorted(foreign, key=lambda v: names[v])
        token = _LOCAL_NAMES.set(names)
        try:
            body = [prefix + INDENT + line for line in self._declaration_lines(function)]
            for node in function.nodes:
                body += self._block(node, prefix, function.ssa_links)
        finally:
            _LOCAL_NAMES.reset(token)
        if not body:
            return [header]
        return [header + " {", *body, prefix + "}"]

    def contract(self, contract: Contract) -> list[str]:
        lines = [_contract_header(contract)]
        lines += [INDENT + line for line in _contract_declarations(contract)]
        for function in contract.functions + list(contract.modifiers):
            lines += self.function(function, indent=1)
        lines.append("}")
        return lines

    def compilation_unit(self, compilation_unit: SlitherCompilationUnit) -> str:
        token = _TEXT_NAMES.set(_unique_names(_top_level_named(compilation_unit)))
        try:
            return self._compilation_unit(compilation_unit)
        finally:
            _TEXT_NAMES.reset(token)

    def _compilation_unit(self, compilation_unit: SlitherCompilationUnit) -> str:
        attributes = [
            f"version = {FORMAT_VERSION}",
            f"language = {compilation_unit.language.value}",
            f"compiler = {json.dumps(compilation_unit.solc_version)}",
        ]
        if compilation_unit.via_ir is not None:
            attributes.append(f"via_ir = {str(compilation_unit.via_ir).lower()}")
        if self.ssa:
            attributes.append("ssa")
        lines = [f"{DIALECT}module" + attribute_dict(attributes)]
        top_level = _top_level_declarations(compilation_unit)
        if top_level:
            lines += ["", *top_level]
        for contract in compilation_unit.contracts:
            lines.append("")
            lines += self.contract(contract)
        for function in _top_level_functions(compilation_unit):
            lines.append("")
            unlisted = function not in compilation_unit.functions_top_level
            lines += self.function(function, unlisted=unlisted)
        return "\n".join(lines) + "\n"


def _locals_in(value: object, found: dict[int, LocalVariable]) -> None:
    if isinstance(value, (list, tuple, set)):
        for item in value:
            _locals_in(item, found)
    elif isinstance(value, SSAResult):
        _locals_in([value.lvalue, value.previous, value.sources], found)
    elif isinstance(value, LocalIRVariable):
        found.setdefault(id(value.non_ssa_version), value.non_ssa_version)
        # The placeholders a storage pointer refers to name the parameter they stand for
        for target in pointer_targets(value):
            if isinstance(target, LocalIRVariable):
                found.setdefault(id(target.non_ssa_version), target.non_ssa_version)
    elif isinstance(value, LocalVariable):
        found.setdefault(id(value), value)
    elif isinstance(value, ReferenceVariable) and not isinstance(
        value.points_to, ReferenceVariable
    ):
        # A caller's reference among the values it passes names what it points to (only
        # that: a reference it points to is printed by name)
        _locals_in(value.points_to, found)


def _unlisted_locals(function: Function, ssa: bool) -> list[LocalVariable]:
    """Local variables the printed IR uses that the function does not list (e.g. Yul locals).

    The SSA of a function's entry also reads its callers' arguments: these locals of other
    functions follow the function's own, ordered by their text name (_local_text_names).
    """
    found: dict[int, LocalVariable] = {}
    links = function.ssa_links
    for node in function.nodes:
        _locals_in(node.variable_declaration, found)
        for op in node.irs + (node.irs_ssa if ssa else []):
            _locals_in([value for _, value in op.attributes()], found)
        if ssa and node is links.entry:
            _locals_in(links.entry_args, found)
    listed = function.variables + function.parameters + function.returns
    listed_ids = {id(v) for v in listed}
    unlisted = [v for key, v in found.items() if key not in listed_ids]
    own = [v for v in unlisted if v.function is function]
    return own + [v for v in unlisted if v.function is not function]


def _local_text_names(
    function: Function, unlisted: list[LocalVariable]
) -> dict[LocalVariable, str]:
    """Text names of the unlisted locals whose name does not identify them:

    - the locals of other functions, qualified by their function: %"C.g(uint256)::x";
    - a local sharing its name with another of the function (Yul variables of two blocks),
      numbered: %"i_f_asm_0::2".

    A further ::n tells apart locals of one function sharing a name.
    """
    names: dict[LocalVariable, str] = {}
    taken = {v.name or "" for v in function.variables + function.parameters + function.returns}
    for variable in [v for v in unlisted if v.function is function]:
        name = variable.name or ""
        if name in taken:
            names[variable] = name = _numbered(name, taken)
        taken.add(name)
    qualified_names = {
        v: function_ref(v.function)[1:] + FOREIGN_SEPARATOR + (v.name or "")
        for v in unlisted
        if v.function is not function
    }
    order = sorted(qualified_names, key=lambda v: (qualified_names[v], str(v.source_mapping)))
    for variable in order:
        qualified = qualified_names[variable]
        name = qualified if qualified not in taken else _numbered(qualified, taken)
        taken.add(name)
        names[variable] = name
    return names


def _numbered(name: str, taken: set[str]) -> str:
    count = 2
    while f"{name}{FOREIGN_SEPARATOR}{count}" in taken:
        count += 1
    return f"{name}{FOREIGN_SEPARATOR}{count}"


def _top_level_functions(compilation_unit: SlitherCompilationUnit) -> list[Function]:
    # Yul functions declared in top level functions are not part of functions_top_level
    functions: list[Function] = list(compilation_unit.functions_top_level)
    for function in compilation_unit.functions:
        if not isinstance(function, FunctionContract) and function not in functions:
            functions.append(function)
    return functions


def _contract_header(contract: Contract) -> str:
    # Vyper interfaces have no contract kind
    kind = contract.contract_kind or ("interface" if contract.is_interface else "contract")
    name = contract_text_name(contract)
    attributes = ["abstract"] if contract.is_abstract else []
    attributes += _real_name(contract)
    bases = [contract_text_name(c) for c in contract.immediate_inheritance]
    linearized = [contract_text_name(c) for c in contract.inheritance]
    if bases:
        attributes.append("bases = [" + ", ".join("@" + b for b in bases) + "]")
    if linearized != bases:
        attributes.append("linearized = [" + ", ".join("@" + b for b in linearized) + "]")
    if contract.explicit_base_constructor_contracts:
        names = ", ".join(
            "@" + contract_text_name(c) for c in contract.explicit_base_constructor_contracts
        )
        attributes.append(f"calls = [{names}]")
    if contract.custom_storage_layout is not None:
        attributes.append(f"layout = {contract.custom_storage_layout}")
    if _allocates_module_storage(contract):
        storage = ", ".join(_format_state(v) for v in contract.state_variables_ordered)
        attributes.append(f"storage = [{storage}]")
    return f"{DIALECT}{kind} @{quote_name(name)}{attribute_dict(attributes)} {{"


def _allocates_module_storage(contract: Contract) -> bool:
    """Whether a Vyper module allocates the storage of the modules it initializes
    (``initializes: lib``): its state variables are not only the ones it declares."""
    if not contract.compilation_unit.is_vyper:
        return False
    return contract.state_variables_ordered != contract.state_variables_declared


def _struct(structure: Structure) -> str:
    fields = ", ".join(
        f"%{quote_name(field.name or '')}: {format_type(field.type)}"
        for field in structure.elems_ordered
    )
    name = quote_name(text_name(structure))
    return f"{DIALECT}struct @{name}({fields})" + attribute_dict(_real_name(structure))


def _enum(enum: Enum) -> str:
    values = ", ".join(quote_name(v) for v in enum.values)
    name = quote_name(text_name(enum))
    return f"{DIALECT}enum @{name}({values})" + attribute_dict(_real_name(enum))


def _alias(alias: TypeAlias) -> str:
    text = f"{DIALECT}alias @{quote_name(text_name(alias))} = {format_type(alias.underlying_type)}"
    return text + attribute_dict(_real_name(alias))


def _event(event: Event) -> str:
    params = ", ".join(format_variable_declaration(e) for e in event.elems)
    anonymous = attribute_dict(["anonymous"] if event.anonymous else [])
    return f"{DIALECT}event @{quote_name(event.name)}({params}){anonymous}"


def _error(error: CustomError) -> str:
    params = _format_parameters(error.parameters, "solidity")
    return f"{DIALECT}error @{quote_name(error.name)}{params}"


def _constant_value(variable: StateVariable | TopLevelVariable) -> list[str]:
    """The value attribute of an integer constant, which analyses fold (storage slots of
    assembly, bounds)"""
    from slither.analyses.constant_value import folded_constant

    value = folded_constant(variable)
    return [f"value = {value}"] if value is not None and value >= 0 else []


def _state_variable(variable: StateVariable) -> str:
    name = quote_name(variable.name or "")
    attributes = [f"visibility = {variable.visibility}"]
    if variable.is_constant:
        attributes.append("constant")
        attributes += _constant_value(variable)
    if variable.is_immutable:
        attributes.append("immutable")
    if variable.location not in (None, "default"):
        attributes.append(f"location = {variable.location}")
    text = f"{DIALECT}state @{name} : {format_type(variable.type)}"
    return text + attribute_dict(attributes)


def _common_declarations(
    aliases: Sequence[TypeAlias],
    structures: Sequence[Structure],
    enums: Sequence[Enum],
    events: Sequence[Event],
    errors: Sequence[CustomError],
) -> list[str]:
    lines = [_alias(a) for a in aliases]
    lines += [_struct(s) for s in structures]
    lines += [_enum(e) for e in enums]
    lines += [_event(e) for e in events]
    lines += [_error(e) for e in errors]
    return lines


def _contract_declarations(contract: Contract) -> list[str]:
    lines = _common_declarations(
        list(contract.type_aliases_declared),
        contract.structures_declared,
        contract.enums_declared,
        contract.events_declared,
        contract.custom_errors_declared,
    )
    lines += [_state_variable(v) for v in contract.state_variables_declared]
    return lines


def _pragma(pragma: Pragma) -> str:
    return f"{DIALECT}pragma [" + ", ".join(json.dumps(p) for p in pragma.directive) + "]"


def _using_target(target: object) -> str:
    """A library (contract @L) or a function (func @f(T)) attached by a using for directive"""
    if isinstance(target, ContractType):
        return f"contract @{contract_text_name(target.type)}"
    if isinstance(target, Function):
        return "func " + function_ref(target)
    raise IRTextPrintError(f"Unsupported using for target {target!r}")


def _using_for(directive: UsingForTopLevel) -> list[str]:
    lines = []
    for for_type, targets in directive.using_for.items():
        type_text = "any" if for_type == "*" else format_type(for_type)
        listed = ", ".join(_using_target(t) for t in targets)
        lines.append(f"{DIALECT}using [{listed}] for {type_text}")
    return lines


def _top_level_declarations(compilation_unit: SlitherCompilationUnit) -> list[str]:
    # The pragma directives come first, as in a source file
    lines = [_pragma(pragma) for pragma in compilation_unit.pragma_directives]
    lines += _common_declarations(
        list(compilation_unit.type_aliases.values()),
        compilation_unit.structures_top_level,
        compilation_unit.enums_top_level,
        compilation_unit.events_top_level,
        compilation_unit.custom_errors,
    )
    for variable in compilation_unit.variables_top_level:
        text = f"{DIALECT}const @{quote_name(text_name(variable))} : {format_type(variable.type)}"
        lines.append(text + attribute_dict(_real_name(variable) + _constant_value(variable)))
    for directive in compilation_unit.using_for_top_level:
        lines += _using_for(directive)
    return lines


def print_compilation_unit(
    compilation_unit: SlitherCompilationUnit, irs: bool = True, ssa: bool = False
) -> str:
    return IRPrinter(irs=irs, ssa=ssa).compilation_unit(compilation_unit)


def print_function(function: Function, irs: bool = True, ssa: bool = False) -> str:
    return "\n".join(IRPrinter(irs=irs, ssa=ssa).function(function)) + "\n"
