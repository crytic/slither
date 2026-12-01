from typing import Any, NamedTuple
from collections.abc import Callable, Mapping, Sequence

from slither.core.declarations import (
    Contract,
    Enum,
    Function,
    SolidityFunction,
    SolidityVariable,
    Structure,
)
from slither.core.declarations.function_contract import FunctionContract
from slither.core.declarations.function_top_level import FunctionTopLevel
from slither.core.declarations.modifier import Modifier
from slither.core.solidity_types.type import Type
from slither.core.variables.local_variable import LocalVariable
from slither.core.variables.state_variable import StateVariable
from slither.core.variables.top_level_variable import TopLevelVariable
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
    Return,
    Send,
    SolidityCall,
    Transfer,
    TypeConversion,
    Unary,
    Unpack,
    Nop,
)
from slither.slithir.operations.codesize import CodeSize
from slither.slithir.operations.operation import Operation
from slither.slithir.variables import (
    Constant,
    LocalIRVariable,
    ReferenceVariable,
    ReferenceVariableSSA,
    StateIRVariable,
    TemporaryVariable,
    TemporaryVariableSSA,
    TupleVariable,
    TupleVariableSSA,
)

###################################################################################
###################################################################################
# region SlihtIR variables to SSA
###################################################################################
###################################################################################


def transform_slithir_vars_to_ssa(function: Function) -> None:
    """
    Transform slithIR vars to SSA (TemporaryVariable, ReferenceVariable, TupleVariable)
    """
    variables = []
    for node in function.nodes:
        for ir in node.irs_ssa:
            lvalue = ir.lvalue
            if lvalue is not None and lvalue not in variables:
                variables += [lvalue]

    for kind in (TemporaryVariable, ReferenceVariable, TupleVariable):
        for idx, variable in enumerate(v for v in variables if isinstance(v, kind)):
            variable.index = idx


###################################################################################
###################################################################################
# region SSA conversion
###################################################################################
###################################################################################


def add_ssa_ir(
    function: FunctionContract | Modifier | FunctionTopLevel,
    all_state_variables_instances: dict[str, StateIRVariable],
) -> None:
    """
    Add the SSA version of the IR (node.irs_ssa, block parameters and jump arguments)

    Args:
        function
        all_state_variables_instances: latest version of each state variable, shared by
            the functions of the contract (updated in place)
    """
    add_ssa_ir_to_functions([function], all_state_variables_instances)


def add_ssa_ir_to_functions(
    functions: Sequence[FunctionContract | Modifier | FunctionTopLevel],
    all_state_variables_instances: dict[str, StateIRVariable],
) -> None:
    """Add the SSA of functions, in order, given the state variables they see."""
    states = list(all_state_variables_instances)
    _build_ssa([(f, states) for f in functions], all_state_variables_instances, {})


def add_ssa_ir_to_contracts(contracts: Sequence[Contract]) -> None:
    """Add the SSA of every function and modifier declared in contracts, once per declaration.

    The body of a declaration runs in every contract inheriting it, so its SSA sees the state
    variables of all of them, and a call defines what the call may write in any of them (the
    callees of its bindings). The versions of a state variable are numbered across the unit.
    """
    bindings: dict[Function, list[Function]] = {}
    for contract in contracts:
        for binding in [*contract.functions, *contract.modifiers]:
            bindings.setdefault(binding.body_function, []).append(binding)
    latest: dict[str, StateIRVariable] = {}
    functions: list[tuple[Function, list[str]]] = []
    for contract in contracts:
        visible = contract.ssa_state_variables(contracts)
        for variable in visible:
            latest.setdefault(variable.canonical_name, StateIRVariable(variable))
        declared = contract.functions_and_modifiers_with_body
        for function in declared:
            function.prepare_slithir_ssa()
        if not contract.is_incorrectly_constructed:
            states = [v.canonical_name for v in visible]
            functions += [(function, states) for function in declared]
    _build_ssa(functions, latest, bindings)


def _build_ssa(
    functions: Sequence[tuple[Function, list[str]]],
    latest: dict[str, StateIRVariable],
    bindings: Mapping[Function, Sequence[Function]],
) -> None:
    """Build the SSA of each function, given the state variables it sees, the latest version
    of every state variable (updated in place) and the bindings of each function.

    A call defines the state variables the callee may write, through its own calls too: what
    each function writes is computed for all of them before any SSA is built.
    """
    from slither.slithir.utils.ssa_builder import SSABuilder, state_write_summaries

    builders: dict[Function, SSABuilder] = {}
    for function, states in functions:
        is_implemented = function.is_implemented or function.is_constructor_variables
        if is_implemented and function.entry_point is not None:
            own = bindings.get(function, [function])
            builders[function] = SSABuilder(function, latest, own, states)
    for builder in builders.values():
        builder.analyze()
    summaries = state_write_summaries(builders)
    for builder in builders.values():
        builder.build(summaries)


# endregion
###################################################################################
###################################################################################
# region IR copy
###################################################################################
###################################################################################


def local_key(variable: LocalVariable) -> tuple[LocalVariable, str]:
    """Key of the SSA versions of a local variable: its non-SSA variable and its name

    The name tells apart the placeholder of a storage parameter (STORAGE_x) from the parameter.
    Shadowing variables with the same name are distinct variables.
    """
    base = variable.non_ssa_version
    return (base, variable.name or "")


class SSAInstances(NamedTuple):
    """SSA instances of the variables while the operations of a node are copied

    The local and state entries are the current versions; the temporary, reference and
    tuple entries map the index of a non-SSA variable to its SSA copy.
    """

    locals_: dict[tuple[LocalVariable, str], LocalIRVariable]
    states: dict[str, StateIRVariable]
    temporaries: dict[int, TemporaryVariableSSA]
    references: dict[int, ReferenceVariableSSA]
    tuples: dict[int, TupleVariableSSA]


def get(variable, instances: SSAInstances):
    """The SSA instance of variable (None stays None, e.g. a LowLevelCall without lvalue)"""
    if isinstance(variable, LocalVariable):
        key = local_key(variable)
        if key not in instances.locals_:
            instances.locals_[key] = LocalIRVariable(variable)
        return instances.locals_[key]
    if isinstance(variable, StateVariable) and variable.canonical_name in instances.states:
        return instances.states[variable.canonical_name]
    if isinstance(variable, ReferenceVariable):
        return _get_reference(variable, instances)
    if isinstance(variable, TemporaryVariable):
        return _get_temporary(variable, instances)
    if isinstance(variable, TupleVariable):
        return _get_tuple(variable, instances)
    assert variable is None or isinstance(
        variable,
        (
            Constant,
            SolidityVariable,
            Contract,
            Enum,
            SolidityFunction,
            Structure,
            Function,
            Type,
            TopLevelVariable,
        ),
    )  # type for abi.decode(.., t)
    return variable


def _get_reference(variable: ReferenceVariable, instances: SSAInstances) -> ReferenceVariableSSA:
    if variable.index not in instances.references:
        new_variable = ReferenceVariableSSA(variable)
        if variable.points_to:
            new_variable.points_to = get(variable.points_to, instances)
        new_variable.set_type(variable.type)
        instances.references[variable.index] = new_variable
    return instances.references[variable.index]


def _get_temporary(variable: TemporaryVariable, instances: SSAInstances) -> TemporaryVariableSSA:
    if variable.index not in instances.temporaries:
        new_variable = TemporaryVariableSSA(variable)
        new_variable.set_type(variable.type)
        instances.temporaries[variable.index] = new_variable
    return instances.temporaries[variable.index]


def _get_tuple(variable: TupleVariable, instances: SSAInstances) -> TupleVariableSSA:
    if variable.index not in instances.tuples:
        new_variable = TupleVariableSSA(variable)
        new_variable.set_type(variable.type)
        instances.tuples[variable.index] = new_variable
    return instances.tuples[variable.index]


def _get_traversal(values: list[Any], instances: SSAInstances) -> list[Any]:
    """The SSA instances of values, nested lists included"""
    return [
        _get_traversal(v, instances) if isinstance(v, list) else get(v, instances) for v in values
    ]


def _copy_assignment(ir: Assignment, instances: SSAInstances) -> Operation:
    lvalue = get(ir.lvalue, instances)
    return Assignment(lvalue, get(ir.rvalue, instances), ir.variable_return_type)


def _copy_catch(ir: Catch, instances: SSAInstances) -> Operation:
    return Catch(get(ir.lvalue, instances), ir.kind)


def _copy_binary(ir: Binary, instances: SSAInstances) -> Operation:
    lvalue = get(ir.lvalue, instances)
    left = get(ir.variable_left, instances)
    copy = Binary(lvalue, left, get(ir.variable_right, instances), ir.type)
    # The result keeps the type of the original, which the operands alone do not give (a word
    # in Yul)
    original = ir.lvalue
    if lvalue is not None:
        lvalue.set_type(original.type)
    return copy


def _copy_code_size(ir: CodeSize, instances: SSAInstances) -> Operation:
    lvalue = get(ir.lvalue, instances)
    return CodeSize(get(ir.value, instances), lvalue)


def _copy_condition(ir: Condition, instances: SSAInstances) -> Operation:
    return Condition(get(ir.value, instances))


def _copy_delete(ir: Delete, instances: SSAInstances) -> Operation:
    lvalue = get(ir.lvalue, instances)
    return Delete(lvalue, get(ir.variable, instances))


def _copy_event_call(ir: EventCall, instances: SSAInstances) -> Operation:
    new_ir = EventCall(ir.name)
    new_ir.arguments = _get_traversal(ir.arguments, instances)
    return new_ir


def _copy_high_level_call(ir: HighLevelCall, instances: SSAInstances) -> Operation:
    """Copy a HighLevelCall or a LibraryCall"""
    destination = get(ir.destination, instances)
    lvalue = get(ir.lvalue, instances)
    call_type = LibraryCall if isinstance(ir, LibraryCall) else HighLevelCall
    new_ir = call_type(
        destination, ir.function_name, ir.nbr_arguments, lvalue, ir.type_call, names=ir.names
    )
    new_ir.call_id = ir.call_id
    new_ir.call_value = get(ir.call_value, instances)
    new_ir.call_gas = get(ir.call_gas, instances)
    new_ir.call_default = get(ir.call_default, instances)
    new_ir.skip_contract_check = ir.skip_contract_check
    new_ir.arguments = _get_traversal(ir.arguments, instances)
    new_ir.set_target(ir.called_function or ir.called_getter)
    new_ir.dispatch = ir.dispatch
    return new_ir


def _copy_index(ir: Index, instances: SSAInstances) -> Operation:
    lvalue = get(ir.lvalue, instances)
    left = get(ir.variable_left, instances)
    return Index(lvalue, left, get(ir.variable_right, instances))


def _copy_init_array(ir: InitArray, instances: SSAInstances) -> Operation:
    lvalue = get(ir.lvalue, instances)
    return InitArray(_get_traversal(ir.init_values, instances), lvalue)


def _copy_internal_call(ir: InternalCall, instances: SSAInstances) -> Operation:
    function = ir.function
    if function is None:
        # Unresolved target: keep its names
        function = (ir.function_name, ir.contract_name)
    lvalue = get(ir.lvalue, instances)
    new_ir = InternalCall(function, ir.nbr_arguments, lvalue, ir.type_call, names=ir.names)
    new_ir.arguments = _get_traversal(ir.arguments, instances)
    new_ir.dispatch = ir.dispatch
    return new_ir


def _copy_internal_dynamic_call(ir: InternalDynamicCall, instances: SSAInstances) -> Operation:
    lvalue = get(ir.lvalue, instances)
    function = get(ir.function, instances)
    new_ir = InternalDynamicCall(lvalue, function, ir.function_type)
    new_ir.arguments = _get_traversal(ir.arguments, instances)
    new_ir.call_value = get(ir.call_value, instances)
    new_ir.call_gas = get(ir.call_gas, instances)
    return new_ir


def _copy_low_level_call(ir: LowLevelCall, instances: SSAInstances) -> Operation:
    destination = get(ir.destination, instances)
    lvalue = get(ir.lvalue, instances)
    new_ir = LowLevelCall(destination, ir.function_name, ir.nbr_arguments, lvalue, ir.type_call)
    new_ir.call_id = ir.call_id
    new_ir.call_value = get(ir.call_value, instances)
    new_ir.call_gas = get(ir.call_gas, instances)
    new_ir.arguments = _get_traversal(ir.arguments, instances)
    return new_ir


def _copy_member(ir: Member, instances: SSAInstances) -> Operation:
    lvalue = get(ir.lvalue, instances)
    left = get(ir.variable_left, instances)
    return Member(left, get(ir.variable_right, instances), lvalue)


def _copy_new_array(ir: NewArray, instances: SSAInstances) -> Operation:
    new_ir = NewArray(ir.array_type, get(ir.lvalue, instances))
    new_ir.arguments = _get_traversal(ir.arguments, instances)
    return new_ir


def _copy_new_elementary_type(ir: NewElementaryType, instances: SSAInstances) -> Operation:
    new_ir = NewElementaryType(ir.type, get(ir.lvalue, instances))
    new_ir.arguments = _get_traversal(ir.arguments, instances)
    return new_ir


def _copy_new_contract(ir: NewContract, instances: SSAInstances) -> Operation:
    new_ir = NewContract(ir.contract_name, get(ir.lvalue, instances))
    new_ir.arguments = _get_traversal(ir.arguments, instances)
    new_ir.call_value = get(ir.call_value, instances)
    new_ir.call_salt = get(ir.call_salt, instances)
    return new_ir


def _copy_new_structure(ir: NewStructure, instances: SSAInstances) -> Operation:
    new_ir = NewStructure(ir.structure, get(ir.lvalue, instances), names=ir.names)
    new_ir.arguments = _get_traversal(ir.arguments, instances)
    return new_ir


def _copy_nop(_ir: Nop, _instances: SSAInstances) -> Operation:
    return Nop()


def _copy_return(ir: Return, instances: SSAInstances) -> Operation:
    return Return(_get_traversal(ir.values, instances))


def _copy_send(ir: Send, instances: SSAInstances) -> Operation:
    destination = get(ir.destination, instances)
    value = get(ir.call_value, instances)
    return Send(destination, value, get(ir.lvalue, instances))


def _copy_solidity_call(ir: SolidityCall, instances: SSAInstances) -> Operation:
    lvalue = get(ir.lvalue, instances)
    new_ir = SolidityCall(ir.function, ir.nbr_arguments, lvalue, ir.type_call, ir.names)
    new_ir.arguments = _get_traversal(ir.arguments, instances)
    new_ir.call_value = get(ir.call_value, instances)
    new_ir.call_salt = get(ir.call_salt, instances)
    new_ir.revert_on_failure = ir.revert_on_failure
    return new_ir


def _copy_transfer(ir: Transfer, instances: SSAInstances) -> Operation:
    destination = get(ir.destination, instances)
    return Transfer(destination, get(ir.call_value, instances))


def _copy_type_conversion(ir: TypeConversion, instances: SSAInstances) -> Operation:
    lvalue = get(ir.lvalue, instances)
    return TypeConversion(lvalue, get(ir.variable, instances), ir.type)


def _copy_unary(ir: Unary, instances: SSAInstances) -> Operation:
    lvalue = get(ir.lvalue, instances)
    return Unary(lvalue, get(ir.rvalue, instances), ir.type)


def _copy_unpack(ir: Unpack, instances: SSAInstances) -> Operation:
    lvalue = get(ir.lvalue, instances)
    return Unpack(lvalue, get(ir.tuple, instances), ir.index)


def _copy_length(ir: Length, instances: SSAInstances) -> Operation:
    lvalue = get(ir.lvalue, instances)
    return Length(get(ir.value, instances), lvalue)


def _copy_index_range(ir: IndexRange, instances: SSAInstances) -> Operation:
    lvalue = get(ir.lvalue, instances)
    base = get(ir.base, instances)
    start = get(ir.start, instances)
    return IndexRange(lvalue, base, start, get(ir.end, instances))


# Checked in order: a subclass must come before its base class
_COPIERS: list[tuple[type[Operation], Callable[[Any, SSAInstances], Operation]]] = [
    (Assignment, _copy_assignment),
    (Catch, _copy_catch),
    (Binary, _copy_binary),
    (CodeSize, _copy_code_size),
    (Condition, _copy_condition),
    (Delete, _copy_delete),
    (EventCall, _copy_event_call),
    (HighLevelCall, _copy_high_level_call),
    (Index, _copy_index),
    (InitArray, _copy_init_array),
    (InternalCall, _copy_internal_call),
    (InternalDynamicCall, _copy_internal_dynamic_call),
    (LowLevelCall, _copy_low_level_call),
    (Member, _copy_member),
    (NewArray, _copy_new_array),
    (NewElementaryType, _copy_new_elementary_type),
    (NewContract, _copy_new_contract),
    (NewStructure, _copy_new_structure),
    (Nop, _copy_nop),
    (Return, _copy_return),
    (Send, _copy_send),
    (SolidityCall, _copy_solidity_call),
    (Transfer, _copy_transfer),
    (TypeConversion, _copy_type_conversion),
    (Unary, _copy_unary),
    (Unpack, _copy_unpack),
    (Length, _copy_length),
    (IndexRange, _copy_index_range),
]


def copy_ir(ir: Operation, instances: SSAInstances) -> Operation:
    """Copy ir, replacing its variables by their SSA instances (see get)

    Temporaries, references and tuples are indexed by their index: they are defined once
    and need no merge.
    """
    for operation_type, copier in _COPIERS:
        if isinstance(ir, operation_type):
            return copier(ir, instances)
    raise SlithIRError(f"Impossible ir copy on {ir} ({type(ir)})")


# endregion
