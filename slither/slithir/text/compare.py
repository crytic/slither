"""Structural comparison of SlithIR, used to check that parse(print(ir)) rebuilds the same IR.

The description walks Slither objects directly (operations through their attributes), without
going through the text printer, so it catches information the printer would drop.
"""

from collections.abc import Mapping, Sequence
from enum import Enum as PyEnum
from typing import assert_never

from slither.core.cfg.node import Node
from slither.core.compilation_unit import SlitherCompilationUnit
from slither.core.declarations import (
    Contract,
    Enum,
    Event,
    Function,
    FunctionContract,
    SolidityFunction,
    SolidityVariable,
    Structure,
)
from slither.core.declarations.contract_level import ContractLevel
from slither.core.declarations.custom_error import CustomError
from slither.core.declarations.function import ModifierStatements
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
from slither.core.solidity_types.function_ref_type import FunctionRefType
from slither.core.solidity_types.solidity_type import SolidityType, as_solidity_type
from slither.core.solidity_types.tuple_type import TupleType
from slither.core.solidity_types.type import Type
from slither.core.variables.local_variable import LocalVariable
from slither.core.variables.state_variable import StateVariable
from slither.core.variables.variable import Variable
from slither.core.declarations.dispatch import DispatchSite
from slither.slithir.operations import Operation, SSAResult
from slither.slithir.utils.ssa_form import SSALinks, pointer_targets
from slither.slithir.variables import (
    Constant,
    LocalIRVariable,
    ReferenceVariable,
    StateIRVariable,
    TemporaryVariable,
    TupleVariable,
)

# A JSON-like description of the IR: nested dicts and lists of primitive values
# Sequence and Mapping are covariant, so a list[str] is a Description
Description = None | bool | int | str | Sequence["Description"] | Mapping[str, "Description"]

# Operation attributes that are not part of the IR's structure
# type_call is the compiler's type string of a call, which the text format does not keep
# The source span, text and origin of an operation, and a Binary's common type and compound
# assignment operator, describe the source it was lowered from, which the text format does not
# keep
_SKIPPED_ATTRIBUTES = {
    "_node",
    "_expression",
    "_source",
    "_source_text",
    "_origin",
    "common_type",
    "assignment_operator",
    "_context",
    "_type_call",
    "_ssa_results",
}


def _type_key(t: object) -> str:
    if t is None:
        return "none"
    if isinstance(t, list):
        return "(" + ",".join(_type_key(x) for x in t) + ")"
    if isinstance(t, Function):
        return "function:" + _function_key(t)
    if isinstance(t, Type):
        return _solidity_type_key(as_solidity_type(t))
    return f"{type(t).__name__}:{t}"


def _solidity_type_key(t: SolidityType) -> str:
    """The key of a type: its str(), with what str() leaves out (bounds, visibility)."""
    match t:
        case BoundedArrayType():
            return f"{_type_key(t.type)}[max {t.max_length}]"
        case ArrayType():
            return f"{_type_key(t.type)}[{'' if t.length_value is None else t.length_value}]"
        case MappingType():
            return f"mapping({_type_key(t.type_from)}=>{_type_key(t.type_to)})"
        case FunctionType():
            params = ",".join(_type_key(p.type) for p in t.params)
            returns = ",".join(_type_key(r.type) for r in t.return_values)
            return f"function({params}) {t.visibility} {t.state_mutability} returns({returns})"
        case TupleType():
            return "(" + ",".join(_type_key(x) for x in t.elements) + ")"
        case FunctionRefType():
            return "function:" + _function_key(t.function)
        case ElementaryType() | UserDefinedType() | TypeAlias() | TypeInformation():
            return f"{type(t).__name__}:{t}"
        case _:
            assert_never(t)


def _function_key(function: Function) -> str:
    if isinstance(function, FunctionContract):
        return f"{function.contract.name}/{function.canonical_name}"
    return function.canonical_name


def _variable_key(variable: Variable) -> str:
    name = f"{type(variable).__name__}:{variable.name}"
    if isinstance(variable, StateVariable):
        name = f"{type(variable).__name__}:{variable.canonical_name}"
    if isinstance(variable, (LocalIRVariable, StateIRVariable)):
        name += f"#{variable.index}"
    return name


def _describe_variable(variable: Variable) -> Description:
    description: dict[str, Description] = {"key": _variable_key(variable)}
    if isinstance(variable, (TemporaryVariable, ReferenceVariable, TupleVariable, LocalVariable)):
        description["type"] = _type_key(variable.type)
    if isinstance(variable, LocalVariable):
        description["location"] = variable.location
    if isinstance(variable, ReferenceVariable) and variable.points_to is not None:
        description["points_to"] = _shallow_key(variable.points_to)
    if isinstance(variable, LocalIRVariable):
        description["refers_to"] = sorted(_shallow_key(v) for v in pointer_targets(variable))
        description["non_ssa"] = _variable_key(variable.non_ssa_version)
    non_ssa = getattr(variable, "_non_ssa_version", None)
    if isinstance(non_ssa, Variable):
        description["non_ssa"] = _variable_key(non_ssa)
    return description


def _shallow_key(value: object) -> str:
    if isinstance(value, Variable) and not isinstance(value, Constant):
        return _variable_key(value)
    return str(_describe_value(value))


def _builtin_key(value: object) -> str | None:
    """Key of Solidity functions and variables, or None for other values."""
    if isinstance(value, SolidityFunction):
        returns = ",".join(_type_key(t) for t in value.return_type)
        return f"{type(value).__name__}:{value.name}->({returns})"
    if isinstance(value, SolidityVariable):
        return f"{type(value).__name__}:{value.name}"
    return None


def _declaration_key(value: object) -> str | None:
    if isinstance(value, Contract):
        return f"contract:{value.name}"
    if isinstance(value, Function):
        return "function:" + _function_key(value)
    if isinstance(value, (Structure, Enum)):
        return f"{type(value).__name__}:{value.canonical_name}"
    if isinstance(value, (Event, CustomError)):
        owner = value.contract.name + "." if isinstance(value, ContractLevel) else ""
        return f"{type(value).__name__}:{owner}{value.full_name}"
    if isinstance(value, Type):
        return _type_key(value)
    return _builtin_key(value)


def _describe_container(value: object) -> Description:
    """Description of None, primitive values, sequences, sets and enums."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, (list, tuple)):
        return [_describe_value(v) for v in value]
    if isinstance(value, set):
        return sorted(str(_describe_value(v)) for v in value)
    return str(value)


def _describe_ir_value(value: object) -> Description:
    """Description of nodes, operations and constants; None for other values."""
    if isinstance(value, Node):
        return f"node:{value.node_id}"
    if isinstance(value, Operation):
        return f"operation:{type(value).__name__}:{value.node.irs_ssa.index(value)}"
    if isinstance(value, Constant):
        return (
            f"constant:{value.value!r}:{value.type}:{value.original_value}:{value.subdenomination}"
        )
    return None


def _describe_dispatch(site: DispatchSite) -> Description:
    return [site.kind.value, _function_key(site.target), site.declarer.name]


def _describe_value(value: object) -> Description:
    if isinstance(value, DispatchSite):
        return _describe_dispatch(value)
    if value is None or isinstance(value, (bool, int, str, list, tuple, set, PyEnum)):
        return _describe_container(value)
    described = _describe_ir_value(value)
    if described is None:
        described = _declaration_key(value)
    if described is not None:
        return described
    if isinstance(value, Variable):
        return _describe_variable(value)
    return f"unknown:{type(value).__name__}"


def describe_operation(op: Operation, links: SSALinks) -> Description:
    description: dict[str, Description] = {"class": type(op).__name__}
    for name, value in sorted(op.attributes()):
        if name in _SKIPPED_ATTRIBUTES:
            continue
        described = _describe_value(value)
        description[name] = described
    if op.ssa_results:
        description["ssa_results"] = [_describe_result(r, links) for r in op.ssa_results]
    return description


def _describe_result(result: SSAResult, links: SSALinks) -> Description:
    """The sources come from sets: their order is not meaningful"""
    return [
        result.kind.value,
        _describe_value(result.lvalue),
        _describe_value(result.previous),
        sorted(str(_describe_value(v)) for v in links.sources(result)),
    ]


def _describe_node(node: Node, ssa: bool, links: SSALinks) -> Description:
    scope = node.scope
    return {
        "id": node.node_id,
        "type": str(node.type),
        "sons": [son.node_id for son in node.sons],
        "fathers": sorted(father.node_id for father in node.fathers),
        "checked": scope.is_checked,
        "yul": bool(getattr(scope, "is_yul", False)),
        "reachable": node.is_reachable,
        "declaration": _shallow_key(node.variable_declaration),
        "asm": str(node.inline_asm) if node.inline_asm is not None else None,
        "irs": [describe_operation(op, links) for op in node.irs],
        "irs_ssa": [describe_operation(op, links) for op in node.irs_ssa] if ssa else None,
        "clause": _describe_clause(node),
        "block_params": [_shallow_key(p) for p in node.ssa_block_params] if ssa else None,
        "jump_args": _describe_jump_args(node) if ssa else None,
        "entry_args": _describe_entry_args(node, links) if ssa else None,
        "dispatch": sorted(
            [_function_key(value), None if site is None else _describe_dispatch(site)]
            for value, site in node.dispatch_sites.items()
        ),
    }


def _describe_entry_args(node: Node, links: SSALinks) -> Description:
    """The values of each entry parameter come from sets: their order is not meaningful"""
    if node is not links.entry:
        return None
    return [sorted(str(_describe_value(v)) for v in values) for values in links.entry_args]


def _describe_clause(node: Node) -> Description:
    clause = node.try_catch_clause
    if clause is None:
        return None
    return [str(clause.kind), [_shallow_key(p) for p in clause.parameters]]


def _describe_jump_args(node: Node) -> Description:
    described: dict[str, Description] = {}
    for son in node.sons:
        args = node.ssa_jump_args(son)
        if args is not None:
            described[str(son.node_id)] = [_shallow_key(a) for a in args]
    return described


def _describe_modifier_statement(
    statement: ModifierStatements[Function] | ModifierStatements[Contract],
    invoked: Function | Contract,
) -> Description:
    """invoked: the modifier the statement runs in the binding, or the base contract"""
    return [
        _describe_value(invoked),
        statement.entry_point.node_id,
        [n.node_id for n in statement.nodes],
        statement.in_inheritance_list,
    ]


def _describe_local(variable: LocalVariable) -> Description:
    return [variable.name, _type_key(variable.type), variable.location]


def describe_function(function: Function, ssa: bool = True) -> Description:
    contract = function.contract.name if isinstance(function, FunctionContract) else None
    declarer = function.contract_declarer.name if isinstance(function, FunctionContract) else None
    entry = function.entry_point.node_id if function.entry_point is not None else None
    return {
        "class": type(function).__name__,
        "key": _function_key(function),
        "contract": contract,
        "declarer": declarer,
        "attributes": [
            function._visibility,
            function.view,
            function.pure,
            function.payable,
            function.is_virtual,
            function.is_shadowed,
            function.shadows,
            bool(function.is_implemented),
            function.is_implicit_constructor,
            str(function.function_type),
            str(function.function_language),
            list(function.internal_scope),
            function.is_checked,
        ],
        "parameters": [_describe_local(v) for v in function.parameters],
        "returns": [_describe_local(v) for v in function.returns],
        "variables": {
            name: _describe_local(v) for name, v in sorted(function.variables_as_dict.items())
        },
        "parameters_ssa": [_shallow_key(v) for v in function.parameters_ssa] if ssa else None,
        "returns_ssa": [_shallow_key(v) for v in function.returns_ssa] if ssa else None,
        "modifiers": [
            _describe_modifier_statement(m, function.modifier_of(m))
            for m in function.modifiers_statements
        ],
        "base_constructors": [
            _describe_modifier_statement(m, m.modifier)
            for m in function.explicit_base_constructor_calls_statements
        ],
        "entry": entry,
        "nodes": [_describe_node(node, ssa, function.ssa_links) for node in function.nodes],
    }


def _describe_state_variable(variable: StateVariable) -> Description:
    return [
        variable.canonical_name,
        _type_key(variable.type),
        variable.visibility,
        variable.is_constant,
        variable.is_immutable,
        variable.location,
    ]


def _describe_structure(structure: Structure) -> Description:
    fields = [[f.name, _type_key(f.type)] for f in structure.elems_ordered]
    return [structure.canonical_name, fields]


def describe_contract(contract: Contract, ssa: bool = True) -> Description:
    # Legacy ASTs of old compilers have no contract kind; the text format writes "contract"
    kind = contract.contract_kind or ("interface" if contract.is_interface else "contract")
    return {
        "name": contract.name,
        "kind": [kind, contract.is_interface, contract.is_library, contract.is_abstract],
        "inheritance": [c.name for c in contract.inheritance],
        "immediate_inheritance": [c.name for c in contract.immediate_inheritance],
        "base_constructors_called": [c.name for c in contract.explicit_base_constructor_contracts],
        "storage_layout": contract.custom_storage_layout,
        "structures": sorted(str(_describe_structure(s)) for s in contract.structures),
        "enums": sorted(f"{e.canonical_name}:{e.values}" for e in contract.enums),
        "events": sorted(
            f"{e.full_name}:{[x.indexed for x in e.elems]}:{e.anonymous}:{e.contract.name}"
            for e in contract.events
        ),
        "errors": sorted(
            f"{e.canonical_name}:{e.solidity_signature}" for e in contract.custom_errors
        ),
        "aliases": sorted(f"{a}:{a.underlying_type}" for a in contract.type_aliases),
        "state_variables": [_describe_state_variable(v) for v in contract.state_variables_ordered],
        "variables_as_dict": sorted(contract.variables_as_dict),
        "functions": [describe_function(f, ssa) for f in contract.functions],
        "modifiers": [describe_function(m, ssa) for m in contract.modifiers],
    }


def describe_compilation_unit(
    compilation_unit: SlitherCompilationUnit, ssa: bool = True
) -> Description:
    return {
        "language": str(compilation_unit.language),
        "version": compilation_unit.solc_version,
        "pragmas": [p.directive for p in compilation_unit.pragma_directives],
        "using_for": sorted(
            f"{for_type}:{sorted(str(t) for t in targets)}"
            for directive in compilation_unit.using_for_top_level
            for for_type, targets in directive.using_for.items()
        ),
        "contracts": [describe_contract(c, ssa) for c in compilation_unit.contracts],
        "structures": sorted(
            str(_describe_structure(s)) for s in compilation_unit.structures_top_level
        ),
        "enums": sorted(f"{e.canonical_name}:{e.values}" for e in compilation_unit.enums_top_level),
        "events": sorted(f"{e.full_name}:{e.anonymous}" for e in compilation_unit.events_top_level),
        "errors": sorted(e.solidity_signature for e in compilation_unit.custom_errors),
        "aliases": sorted(
            f"{n}:{a.underlying_type}" for n, a in compilation_unit.type_aliases.items()
        ),
        "variables": sorted(f"{v.name}:{v.type}" for v in compilation_unit.variables_top_level),
        "functions": [describe_function(f, ssa) for f in compilation_unit.functions_top_level],
        "listed": sorted(_function_key(f) for f in compilation_unit.functions_and_modifiers),
    }


def diff_descriptions(left: object, right: object, path: str = "") -> list[str]:
    """Paths where two descriptions (nested dicts and lists) differ, with both values."""
    differences: list[str] = []
    if isinstance(left, Mapping) and isinstance(right, Mapping):
        for key in sorted(set(left) | set(right), key=str):
            differences += diff_descriptions(left.get(key), right.get(key), f"{path}.{key}")
        return differences
    if isinstance(left, list) and isinstance(right, list) and len(left) == len(right):
        for index, (a, b) in enumerate(zip(left, right, strict=True)):
            differences += diff_descriptions(a, b, f"{path}[{index}]")
        return differences
    if left != right:
        return [f"{path}: {left!r} != {right!r}"]
    return []


def compare_compilation_units(
    left: SlitherCompilationUnit, right: SlitherCompilationUnit, ssa: bool = True
) -> list[str]:
    """Return the structural differences between the IR of two compilation units.

    ssa: also compare the SSA IR. Leave it out when one side regenerated its SSA: the SSA
    construction numbers versions in an order that depends on set iteration.
    """
    return diff_descriptions(
        describe_compilation_unit(left, ssa), describe_compilation_unit(right, ssa)
    )
