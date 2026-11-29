"""Print SlithIR as text.

The grammar is documented in docs/src/api/SlithIR-text.md. The printer and
slither.slithir.text.parser are inverses: parsing the printed text of a compilation unit and
printing the result yields the same text, and the rebuilt IR is structurally equal to the
original (see slither.slithir.text.compare).
"""

import json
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
from slither.core.declarations.custom_error_contract import CustomErrorContract
from slither.core.declarations.enum_contract import EnumContract
from slither.core.declarations.event_contract import EventContract
from slither.core.declarations.function import FunctionLanguage, FunctionType as FunctionKind
from slither.core.declarations.function import ModifierStatements
from slither.core.declarations.solidity_import_placeholder import SolidityImportPlaceHolder
from slither.core.declarations.solidity_variables import SolidityCustomError, SolidityCustomRevert
from slither.core.declarations.structure_contract import StructureContract
from slither.core.solidity_types import (
    ArrayType,
    ElementaryType,
    FunctionType,
    MappingType,
    TypeAlias,
    TypeInformation,
    UserDefinedType,
)
from slither.core.solidity_types.bounded_array_type import BoundedArrayType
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
    BlockArgumentPhi,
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
    OperationWithLValue,
    Phi,
    PhiCallback,
    Return,
    Send,
    SolidityCall,
    Transfer,
    TypeConversion,
    Unary,
    Unpack,
)
from slither.slithir.operations.codesize import CodeSize
from slither.slithir.text.lexer import is_plain_identifier, quote_name
from slither.slithir.variables import (
    Constant,
    LocalIRVariable,
    ReferenceVariable,
    StateIRVariable,
    TemporaryVariable,
    TupleVariable,
)

FORMAT_VERSION = 1
INDENT = "    "


class IRTextPrintError(SlithIRError):
    pass


# Contracts of one compilation unit can share a name (in different files). While printing a
# compilation unit, each contract gets a unique name in the text; the header keeps the real one.
_CONTRACT_NAMES: ContextVar[dict[Contract, str] | None] = ContextVar(
    "slithir_contract_names", default=None
)


def contract_text_name(contract: Contract) -> str:
    names = _CONTRACT_NAMES.get()
    return contract.name if names is None else names.get(contract, contract.name)


def _unique_contract_names(contracts: Sequence[Contract]) -> dict[Contract, str]:
    names: dict[Contract, str] = {}
    used = {c.name for c in contracts}
    seen: set[str] = set()
    for contract in contracts:
        name = contract.name
        if name in seen:
            suffix = 1
            while contract.name + "$" + str(suffix) in used:
                suffix += 1
            name = contract.name + "$" + str(suffix)
            used.add(name)
        seen.add(name)
        names[contract] = name
    return names


###################################################################################
# region Types and references
###################################################################################


def _user_defined_name(declaration: object) -> str:
    if isinstance(declaration, Contract):
        return contract_text_name(declaration)
    if isinstance(declaration, (StructureContract, EnumContract)):
        return f"{contract_text_name(declaration.contract)}.{declaration.name}"
    if isinstance(declaration, (Structure, Enum)):
        return declaration.name
    raise IRTextPrintError(f"Unsupported user defined type {declaration!r}")


def _alias_name(alias: TypeAlias) -> str:
    if isinstance(alias, TypeAliasContract):
        return f"{contract_text_name(alias.contract)}.{alias.name}"
    return alias.name


def format_type(t: object) -> str:
    """Format a variable type: a Type, a tuple of types (list), None or a function."""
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
        return _format_solidity_type(t)
    raise IRTextPrintError(f"Unsupported type {t!r} ({type(t).__name__})")


def _format_function_type(t: FunctionType) -> str:
    params = ",".join(format_type(p.type) for p in t.params)
    returns = ",".join(format_type(r.type) for r in t.return_values)
    text = f"function({params})" + (" external" if t.is_external else "")
    if t.return_values:
        return f"{text} returns({returns})"
    return text


def _format_composite_type(t: Type) -> str | None:
    """Arrays, mappings and function types, or None for other types."""
    if isinstance(t, BoundedArrayType):
        return f"{format_type(t.type)}[max {t.max_length}]"
    if isinstance(t, ArrayType):
        length = "" if t.length_value is None else str(t.length_value)
        return f"{format_type(t.type)}[{length}]"
    if isinstance(t, MappingType):
        return f"mapping({format_type(t.type_from)} => {format_type(t.type_to)})"
    if isinstance(t, FunctionType):
        return _format_function_type(t)
    return None


def _format_type_information(t: TypeInformation) -> str:
    inner = t.type
    if isinstance(inner, ElementaryType):
        return f"type({inner})"
    return f"type({_user_defined_name(inner)})"


def _format_solidity_type(t: Type) -> str:
    if isinstance(t, ElementaryType):
        return str(t)
    composite = _format_composite_type(t)
    if composite is not None:
        return composite
    if isinstance(t, UserDefinedType):
        return _user_defined_name(t.type)
    if isinstance(t, TypeAlias):
        return _alias_name(t)
    if isinstance(t, TypeInformation):
        return _format_type_information(t)
    raise IRTextPrintError(f"Unsupported type {t} ({type(t).__name__})")


def _parameter_types(parameters: Sequence[Variable]) -> str:
    return "(" + ",".join(format_type(p.type) for p in parameters) + ")"


def _dotted_part(name: str) -> str:
    """A part of a dotted reference (C.f, @C.x), which cannot be quoted."""
    if not is_plain_identifier(name):
        raise IRTextPrintError(f"{name!r} cannot be written in a dotted reference")
    return name


def function_ref(function: Function) -> str:
    """Reference to a function: [Contract[:Declarer].]scope.name(param types)."""
    path = [_dotted_part(part) for part in [*function.internal_scope, function.name]]
    if isinstance(function, FunctionContract):
        owner = contract_text_name(function.contract)
        if function.contract_declarer is not function.contract:
            owner += ":" + contract_text_name(function.contract_declarer)
        path.insert(0, owner)
    return ".".join(path) + _parameter_types(function.parameters)


def _event_ref(event: Event) -> str:
    prefix = f"{contract_text_name(event.contract)}." if isinstance(event, EventContract) else ""
    return prefix + event.name + _parameter_types(event.elems)


def _error_ref(error: CustomError) -> str:
    prefix = (
        f"{contract_text_name(error.contract)}." if isinstance(error, CustomErrorContract) else ""
    )
    return prefix + error.name + _parameter_types(error.parameters)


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


def _format_local(variable: LocalVariable, ssa_index: int | None) -> str:
    name = "%" + quote_name(variable.name or "")
    if ssa_index is None:
        return name
    name += f"#{ssa_index}"
    assert isinstance(variable, LocalIRVariable)
    if variable.refers_to:
        targets = sorted(_shallow_operand(v) for v in variable.refers_to)
        name += "{" + ", ".join(targets) + "}"
    return name


def _format_state(variable: StateVariable) -> str:
    name = f"@{contract_text_name(variable.contract)}.{_dotted_part(variable.name or '')}"
    if isinstance(variable, StateIRVariable):
        name += f"#{variable.index}"
    return name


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
        return "errorvalue " + _error_ref(value.custom_error)
    if isinstance(value, SolidityFunction):
        return f"solfn {json.dumps(value.name)}"
    return None


def _format_declaration_operand(value: object) -> str | None:
    if isinstance(value, Contract):
        return f"contract {contract_text_name(value)}"
    if isinstance(value, Function):
        return "func " + function_ref(value)
    if isinstance(value, (Structure, Enum)):
        kind = "struct" if isinstance(value, Structure) else "enum"
        return f"{kind} {_user_defined_name(value)}"
    if isinstance(value, SolidityImportPlaceHolder):
        return f"import {json.dumps(value.name)}"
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
        return "@" + quote_name(value.name or "")
    return None


def _format_variable_operand(value: object) -> str | None:
    if isinstance(value, Constant):
        return _format_constant(value)
    if isinstance(value, (TemporaryVariable, ReferenceVariable, TupleVariable)):
        return "$" + value.name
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


def format_lvalue(variable: Variable) -> str:
    text = format_operand(variable)
    if isinstance(variable, (TemporaryVariable, ReferenceVariable, TupleVariable)):
        text += f": {format_type(variable.type)}"
    if isinstance(variable, ReferenceVariable) and variable.points_to is not None:
        text += f" -> {format_operand(variable.points_to)}"
    return text


# endregion
###################################################################################
# region Operations
###################################################################################


def _options(op: Operation, names: Sequence[str]) -> str:
    """Optional trailing "key value" pairs, printed only when the attribute is set."""
    parts = []
    for name in names:
        value = getattr(op, name)
        if value is None:
            continue
        if name == "names":
            parts.append("names(" + ", ".join(json.dumps(n) for n in value) + ")")
        elif name == "call_id":
            parts.append(f"call_id {json.dumps(value)}")
        else:
            parts.append(f"{name.removeprefix('call_')} {format_operand(value)}")
    return "".join(" " + p for p in parts)


def _type_call(type_call: object) -> str:
    if isinstance(type_call, str):
        return json.dumps(type_call)
    return format_type(type_call)


def _nargs(nbr_arguments: int, arguments: Sequence[object]) -> str:
    return "" if nbr_arguments == len(arguments) else f" nargs {nbr_arguments}"


def _format_assignment(op: Assignment) -> str:
    text = f"ASSIGN {format_operand(op.rvalue)}"
    lvalue_type = format_type(op.lvalue.type) if op.lvalue else "none"
    return_type = format_type(op.variable_return_type)
    if return_type != lvalue_type:
        text += f" rtype {return_type}"
    return text


def _format_binary(op: Binary) -> str:
    left = format_operand(op.variable_left)
    right = format_operand(op.variable_right)
    return f"{left} {op.type.value} {right}"


def _format_unary(op: Unary) -> str:
    return f"{op.type.value} {format_operand(op.rvalue)}"


def _format_internal_call(op: InternalCall) -> str:
    if op.function is None:
        raise IRTextPrintError(f"Unresolved internal call {op.function_name}")
    text = f"INTERNAL_CALL {function_ref(op.function)}{_format_arguments(op.arguments)}"
    text += _nargs(op.nbr_arguments, op.arguments)
    return text + f" type_call {_type_call(op.type_call)}" + _options(op, ["names"])


def _format_high_level_call(op: HighLevelCall) -> str:
    keyword = "LIBRARY_CALL" if isinstance(op, LibraryCall) else "HIGH_LEVEL_CALL"
    text = f"{keyword} {format_operand(op.destination)} {json.dumps(op.function_name.value)}"
    text += _format_arguments(op.arguments) + _nargs(op.nbr_arguments, op.arguments)
    target = op.called_function or op.called_getter
    if target is not None:
        text += f" target {format_operand(target)}"
    text += f" type_call {_type_call(op.type_call)}"
    return text + _options(op, ["call_value", "call_gas", "call_id", "names"])


def _format_low_level_call(op: LowLevelCall) -> str:
    text = f"LOW_LEVEL_CALL {format_operand(op.destination)} {json.dumps(op.function_name.value)}"
    text += _format_arguments(op.arguments) + _nargs(op.nbr_arguments, op.arguments)
    text += f" type_call {_type_call(op.type_call)}"
    return text + _options(op, ["call_value", "call_gas", "call_id"])


def _format_solidity_call(op: SolidityCall) -> str:
    function = op.function
    text = f"SOLIDITY_CALL {format_operand(function)}{_format_arguments(op.arguments)}"
    text += _nargs(op.nbr_arguments, op.arguments)
    default = (
        function.return_type
        if isinstance(function, (SolidityCustomRevert, SolidityCustomError))
        else SolidityFunction(function.name).return_type
    )
    if [str(t) for t in function.return_type] != [str(t) for t in default]:
        text += f" returns {format_type(list(function.return_type))}"
    return text + f" type_call {_type_call(op.type_call)}"


def _format_dynamic_call(op: InternalDynamicCall) -> str:
    text = f"INTERNAL_DYNAMIC_CALL {format_operand(op.function)}{_format_arguments(op.arguments)}"
    text += f" ftype {format_type(op.function_type)}"
    return text + _options(op, ["call_value", "call_gas", "call_id"])


def _format_new_contract(op: NewContract) -> str:
    text = (
        f"NEW_CONTRACT {_user_defined_name(op.contract_name.type)}{_format_arguments(op.arguments)}"
    )
    return text + _options(op, ["call_value", "call_salt", "call_id", "names"])


def _phi_operand(value: object) -> str:
    """A phi operand; IR variables carry their type, as they can come from a caller"""
    text = format_operand(value)
    if isinstance(value, (TemporaryVariable, ReferenceVariable, TupleVariable)):
        text += f": {format_type(value.type)}"
    return text


def _format_phi(op: Phi) -> str:
    values = ", ".join(sorted(_phi_operand(v) for v in op.rvalues))
    nodes = ", ".join(str(n) for n in sorted(n.node_id for n in op.nodes))
    if not isinstance(op, PhiCallback):
        return f"PHI({values}) nodes({nodes})"
    # A modifier's placeholder has no call: the modified function's body runs there
    callee = "none" if op.callee_ir is None else op.node.irs_ssa.index(op.callee_ir)
    base = format_operand(op.rvalue_no_callback)
    return f"PHI_CALLBACK({values}) nodes({nodes}) callee {callee} base {base}"


def _format_nop(op: Nop) -> str:
    return "NOP"


def _format_catch(op: Catch) -> str:
    return f"CATCH {op.kind.value}"


def _format_event_call(op: EventCall) -> str:
    name = op.name.value if isinstance(op.name, Constant) else op.name
    return f"EMIT {json.dumps(name)}{_format_arguments(op.arguments)}"


def _format_operand_pair(operation: Index | Member) -> str:
    return f"{format_operand(operation.variable_left)}, {format_operand(operation.variable_right)}"


def _format_transfer(operation: Send | Transfer) -> str:
    return f"{format_operand(operation.destination)} value {format_operand(operation.call_value)}"


_OPERATION_FORMATTERS: dict[type, Callable[..., str]] = {
    Assignment: _format_assignment,
    Binary: _format_binary,
    Unary: _format_unary,
    Index: lambda op: f"INDEX {_format_operand_pair(op)}",
    Member: lambda op: f"MEMBER {_format_operand_pair(op)}"
    + _options(op, ["call_value", "call_gas"]),
    Length: lambda op: f"LENGTH {format_operand(op.value)}",
    IndexRange: lambda op: f"INDEX_RANGE {format_operand(op.base)}"
    + _options(op, ["start", "end"]),
    CodeSize: lambda op: f"CODESIZE {format_operand(op.value)}",
    Delete: lambda op: f"DELETE {format_operand(op.variable)}",
    Condition: lambda op: f"CONDITION {format_operand(op.value)}",
    Return: lambda op: "RETURN"
    + "".join((" " if i == 0 else ", ") + format_operand(v) for i, v in enumerate(op.values)),
    EventCall: _format_event_call,
    InitArray: lambda op: f"INIT_ARRAY {format_operand(op.init_values)}",
    InternalCall: _format_internal_call,
    InternalDynamicCall: _format_dynamic_call,
    HighLevelCall: _format_high_level_call,
    LibraryCall: _format_high_level_call,
    LowLevelCall: _format_low_level_call,
    SolidityCall: _format_solidity_call,
    Send: lambda op: f"SEND {_format_transfer(op)}",
    Transfer: lambda op: f"TRANSFER {_format_transfer(op)}",
    TypeConversion: lambda op: f"CONVERT {format_operand(op.variable)} to {format_type(op.type)}",
    Unpack: lambda op: f"UNPACK {format_operand(op.tuple)} index {op.index}",
    NewArray: lambda op: f"NEW_ARRAY {format_type(op.array_type)}{_format_arguments(op.arguments)}",
    NewContract: _format_new_contract,
    NewStructure: lambda op: f"NEW_STRUCT {_user_defined_name(op.structure)}"
    f"{_format_arguments(op.arguments)}" + _options(op, ["names"]),
    NewElementaryType: lambda op: f"NEW_ELEMENTARY {op.type}{_format_arguments(op.arguments)}",
    Phi: _format_phi,
    PhiCallback: _format_phi,
    Nop: _format_nop,
    Catch: _format_catch,
}


def format_operation(op: Operation) -> str:
    formatter = _OPERATION_FORMATTERS.get(type(op))
    if formatter is None:
        raise IRTextPrintError(f"Unsupported operation {type(op).__name__}: {op}")
    text = formatter(op)
    if isinstance(op, OperationWithLValue) and op.lvalue is not None:
        return f"{format_lvalue(op.lvalue)} = {text}"
    return text


# endregion
###################################################################################
# region Declarations
###################################################################################


def format_variable_declaration(variable: Variable) -> str:
    text = ""
    if variable.name is not None and variable.name != "":
        text = "%" + quote_name(variable.name) + ": "
    text += format_type(variable.type)
    location = getattr(variable, "location", None)
    if location is not None:
        text += f" {location}"
    if isinstance(variable, LocalVariableInitFromTuple):
        index = variable.tuple_index
        text += f" from_tuple {'none' if index is None else index}"
    return text


def _format_parameters(variables: Sequence[Variable]) -> str:
    return "(" + ", ".join(format_variable_declaration(v) for v in variables) + ")"


def _function_attributes(function: Function) -> list[str]:
    # Some Yul and top level functions never get a visibility; the property asserts it is set
    visibility = function._visibility
    attributes = [] if visibility is None else [visibility]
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
    attributes += [name for name, value in flags.items() if value]
    if function.function_type is None:
        attributes.append("kind none")
    elif function.function_type is not FunctionKind.NORMAL:
        attributes.append(f"kind {function.function_type.name.lower()}")
    if function.function_language is not FunctionLanguage.Solidity:
        attributes.append(f"language {function.function_language.name.lower()}")
    if function.internal_scope:
        attributes.append(
            "scope(" + ", ".join(json.dumps(s) for s in function.internal_scope) + ")"
        )
    if (
        isinstance(function, FunctionContract)
        and function.contract_declarer is not function.contract
    ):
        attributes.append(f"from {contract_text_name(function.contract_declarer)}")
    return attributes


def _clause(node: Node) -> str:
    clause = node.try_catch_clause
    if clause is None:
        return ""
    params = ", ".join("none" if p is None else format_operand(p) for p in clause.parameters)
    return f" clause {clause.kind.name.lower()}({params})"


def _sons(node: Node, ssa: bool) -> str:
    sons = []
    for son in node.sons:
        text = str(son.node_id)
        args = node.ssa_jump_args(son) if ssa else None
        if args is not None and len(args) > 0:
            text += " args(" + ", ".join(format_operand(a) for a in args) + ")"
        sons.append(text)
    return " -> " + ", ".join(sons)


def _scope_attributes(node: Node) -> str:
    text = ""
    scope = node.scope
    if scope.is_checked != node.function.is_checked:
        text += " checked" if scope.is_checked else " unchecked"
    if isinstance(scope, Scope) and scope.is_yul:
        text += " yul"
    if not node.is_reachable:
        text += " dead"
    return text


def _node_header(node: Node, ssa: bool) -> str:
    text = f"node {node.node_id} {node.type.name}" + _scope_attributes(node)
    if node.variable_declaration is not None:
        text += f" decl {format_operand(node.variable_declaration)}"
    if node.inline_asm is not None:
        if not isinstance(node.inline_asm, str):
            raise IRTextPrintError(f"node {node.node_id}: inline assembly is not source text")
        text += f" asm {json.dumps(node.inline_asm)}"
    text += _clause(node)
    if ssa and node.ssa_block_params:
        text += " params(" + ", ".join(format_operand(p) for p in node.ssa_block_params) + ")"
    if node.sons:
        text += _sons(node, ssa)
    return text


def _modifier_statement(
    keyword: str, statement: ModifierStatements[Function] | ModifierStatements[Contract]
) -> str:
    nodes = ", ".join(str(n.node_id) for n in statement.nodes)
    target = format_operand(statement.modifier)
    text = f"{keyword} {target} entry {statement.entry_point.node_id} nodes({nodes})"
    return text + (" inheritance_list" if statement.in_inheritance_list else "")


class IRPrinter:
    """Print the IR of compilation units, contracts and functions.

    irs: print the non-SSA IR of every node; ssa: print the SSA IR (after an "ssa" line).
    """

    def __init__(self, irs: bool = True, ssa: bool = False) -> None:
        if not irs and not ssa:
            raise IRTextPrintError("Nothing to print: enable irs or ssa")
        self.irs = irs
        self.ssa = ssa

    def _node(self, node: Node) -> list[str]:
        lines = [INDENT * 2 + _node_header(node, self.ssa)]
        if self.irs:
            lines += [INDENT * 3 + format_operation(op) for op in node.irs]
        if self.ssa and node.irs_ssa:
            # The phis of the block parameters are restated by the node header
            lines.append(INDENT * 2 + "ssa")
            lines += [
                INDENT * 3 + format_operation(op)
                for op in node.irs_ssa
                if not isinstance(op, BlockArgumentPhi)
            ]
        return lines

    def _declaration_lines(self, function: Function) -> list[str]:
        """The locals of a function and its modifier and base constructor calls."""
        declared = {id(v) for v in function.parameters + function.returns}
        lines = [
            "var " + format_variable_declaration(v)
            for v in function.variables
            if id(v) not in declared
        ]
        lines += [
            "local " + format_variable_declaration(v) for v in _unlisted_locals(function, self.ssa)
        ]
        lines += [_modifier_statement("modifier_call", s) for s in function.modifiers_statements]
        lines += [
            _modifier_statement("base_constructor_call", s)
            for s in function.explicit_base_constructor_calls_statements
        ]
        return [INDENT * 2 + line for line in lines]

    def _function_body(self, function: Function) -> list[str]:
        lines = self._declaration_lines(function)
        if self.ssa and (function.parameters_ssa or function.returns_ssa):
            params = ", ".join(format_operand(v) for v in function.parameters_ssa)
            returns = ", ".join(format_operand(v) for v in function.returns_ssa)
            lines.append(INDENT * 2 + f"ssa_params({params}) returns({returns})")
        if function.entry_point is not None:
            lines.append(INDENT * 2 + f"entry {function.entry_point.node_id}")
        for node in function.nodes:
            lines += self._node(node)
        return lines

    def function(self, function: Function, indent: int = 1, unlisted: bool = False) -> list[str]:
        """unlisted: a top level function the compilation unit does not list (nested Yul)."""
        keyword = "modifier" if isinstance(function, Modifier) else "function"
        header = f"{keyword} {quote_name(function.name)}{_format_parameters(function.parameters)}"
        if function.returns:
            header += f" returns {_format_parameters(function.returns)}"
        attributes = _function_attributes(function) + (["unlisted"] if unlisted else [])
        header += " " + " ".join(attributes)
        body = self._function_body(function)
        lines = [INDENT * indent + header + " {"]
        lines += [INDENT * (indent - 1) + line for line in body]
        lines.append(INDENT * indent + "}")
        return lines

    def contract(self, contract: Contract) -> list[str]:
        lines = [_contract_header(contract)]
        lines += [INDENT + line for line in _contract_declarations(contract)]
        for function in contract.functions + list(contract.modifiers):
            lines += self.function(function)
        lines.append("}")
        return lines

    def compilation_unit(self, compilation_unit: SlitherCompilationUnit) -> str:
        token = _CONTRACT_NAMES.set(_unique_contract_names(compilation_unit.contracts))
        try:
            return self._compilation_unit(compilation_unit)
        finally:
            _CONTRACT_NAMES.reset(token)

    def _compilation_unit(self, compilation_unit: SlitherCompilationUnit) -> str:
        lines = [f"slithir {FORMAT_VERSION}" + (" ssa" if self.ssa else "")]
        version = json.dumps(compilation_unit.solc_version)
        lines.append(f"compiler {compilation_unit.language.value} {version}")
        lines += _top_level_declarations(compilation_unit)
        for contract in compilation_unit.contracts:
            lines.append("")
            lines += self.contract(contract)
        for function in _top_level_functions(compilation_unit):
            lines.append("")
            unlisted = function not in compilation_unit.functions_top_level
            lines += self.function(function, indent=0, unlisted=unlisted)
        return "\n".join(lines) + "\n"


def _locals_in(value: object, found: dict[int, LocalVariable]) -> None:
    if isinstance(value, (list, tuple, set)):
        for item in value:
            _locals_in(item, found)
    elif isinstance(value, LocalIRVariable):
        found.setdefault(id(value.non_ssa_version), value.non_ssa_version)
    elif isinstance(value, LocalVariable):
        found.setdefault(id(value), value)


def _unlisted_locals(function: Function, ssa: bool) -> list[LocalVariable]:
    """Local variables the printed IR uses that the function does not list (e.g. Yul locals).

    The SSA of a function's entry also reads its callers' arguments: these locals of other
    functions are declared once per name, unless the function has a local of that name.
    """
    found: dict[int, LocalVariable] = {}
    for node in function.nodes:
        _locals_in(node.variable_declaration, found)
        for op in node.irs + (node.irs_ssa if ssa else []):
            _locals_in(list(vars(op).values()), found)
    listed = function.variables + function.parameters + function.returns
    listed_ids = {id(v) for v in listed}
    unlisted = [v for key, v in found.items() if key not in listed_ids]
    own = [v for v in unlisted if v.function is function]
    names = {v.name for v in listed + own}
    foreign: dict[str | None, LocalVariable] = {}
    for variable in unlisted:
        if variable.function is not function and variable.name not in names:
            foreign.setdefault(variable.name, variable)
    return own + list(foreign.values())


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
    text = ("abstract " if contract.is_abstract else "") + f"{kind} {name}"
    if name != contract.name:
        text += f" named {json.dumps(contract.name)}"
    bases = [contract_text_name(c) for c in contract.immediate_inheritance]
    linearized = [contract_text_name(c) for c in contract.inheritance]
    if bases:
        text += " is " + ", ".join(bases)
    if linearized != bases:
        text += " linearized " + ", ".join(linearized)
    if contract.explicit_base_constructor_contracts:
        names = ", ".join(
            contract_text_name(c) for c in contract.explicit_base_constructor_contracts
        )
        text += f" calls({names})"
    return text + " {"


def _struct(structure: Structure) -> str:
    fields = ", ".join(
        f"%{quote_name(field.name or '')}: {format_type(field.type)}"
        for field in structure.elems_ordered
    )
    return f"struct {quote_name(structure.name)} {{ {fields} }}"


def _enum(enum: Enum) -> str:
    values = ", ".join(quote_name(v) for v in enum.values)
    return f"enum {quote_name(enum.name)} {{ {values} }}"


def _event(event: Event) -> str:
    params = ", ".join(
        format_variable_declaration(e) + (" indexed" if e.indexed else "") for e in event.elems
    )
    anonymous = " anonymous" if event.anonymous else ""
    return f"event {quote_name(event.name)}({params}){anonymous}"


def _state_variable(variable: StateVariable) -> str:
    name = quote_name(variable.name or "")
    text = f"state {name}: {format_type(variable.type)} {variable.visibility}"
    if variable.is_constant:
        text += " constant"
    if variable.is_immutable:
        text += " immutable"
    if variable.location not in (None, "default"):
        text += f" {variable.location}"
    return text


def _common_declarations(
    aliases: Sequence[TypeAlias],
    structures: Sequence[Structure],
    enums: Sequence[Enum],
    events: Sequence[Event],
    errors: Sequence[CustomError],
) -> list[str]:
    lines = [f"type {quote_name(a.name)} is {format_type(a.underlying_type)}" for a in aliases]
    lines += [_struct(s) for s in structures]
    lines += [_enum(e) for e in enums]
    lines += [_event(e) for e in events]
    lines += [f"error {quote_name(e.name)}{_format_parameters(e.parameters)}" for e in errors]
    return lines


def _contract_declarations(contract: Contract) -> list[str]:
    lines = _common_declarations(
        list(contract.type_aliases_declared),
        contract.structures_declared,
        contract.enums_declared,
        contract.events_declared,
        contract.custom_errors_declared,
    )
    if contract.custom_storage_layout is not None:
        lines.append(f"layout {contract.custom_storage_layout}")
    lines += [_state_variable(v) for v in contract.state_variables_declared]
    return lines


def _top_level_declarations(compilation_unit: SlitherCompilationUnit) -> list[str]:
    lines = _common_declarations(
        list(compilation_unit.type_aliases.values()),
        compilation_unit.structures_top_level,
        compilation_unit.enums_top_level,
        compilation_unit.events_top_level,
        compilation_unit.custom_errors,
    )
    for variable in compilation_unit.variables_top_level:
        text = f"const {quote_name(variable.name or '')}: {format_type(variable.type)}"
        lines.append(text)
    return lines


def print_compilation_unit(
    compilation_unit: SlitherCompilationUnit, irs: bool = True, ssa: bool = False
) -> str:
    return IRPrinter(irs=irs, ssa=ssa).compilation_unit(compilation_unit)


def print_function(function: Function, irs: bool = True, ssa: bool = False) -> str:
    return "\n".join(IRPrinter(irs=irs, ssa=ssa).function(function, indent=0)) + "\n"
