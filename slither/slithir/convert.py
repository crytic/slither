import logging
from collections.abc import Container, Sequence
from itertools import pairwise
from typing import TYPE_CHECKING


from slither.core.cfg.scope import Scope
from slither.core.declarations import (
    Contract,
    Enum,
    Event,
    Function,
    SolidityFunction,
    SolidityVariable,
    SolidityVariableComposed,
    Structure,
)
from slither.core.declarations.custom_error import CustomError
from slither.core.declarations.function_contract import FunctionContract
from slither.core.declarations.function_top_level import FunctionTopLevel
from slither.core.declarations.solidity_variables import (
    SolidityCustomError,
    SolidityCustomRevert,
)
from slither.core.expressions import CallExpression, Identifier, Literal
from slither.core.expressions.expression import Expression
from slither.core.solidity_types import (
    ArrayType,
    ElementaryType,
    FunctionType,
    MappingType,
    UserDefinedType,
    TypeInformation,
)
from slither.core.solidity_types.elementary_type import (
    Int as ElementaryTypeInt,
    Uint,
    Byte,
    MaxValues,
)
from slither.core.solidity_types.type import Type
from slither.core.solidity_types.type_alias import TypeAlias
from slither.core.variables.function_type_variable import FunctionTypeVariable
from slither.core.variables.local_variable import LocalVariable
from slither.core.variables.state_variable import StateVariable
from slither.core.variables.variable import Variable
from slither.slithir.exceptions import SlithIRError
from slither.slithir.operations import (
    Assignment,
    Binary,
    BinaryType,
    Call,
    Condition,
    Delete,
    EventCall,
    HighLevelCall,
    Index,
    IndexRange,
    InitArray,
    InternalCall,
    InternalDynamicCall,
    Length,
    LibraryCall,
    LowLevelCall,
    Member,
    NewArray,
    NewContract,
    NewElementaryType,
    NewStructure,
    OperationWithLValue,
    Return,
    Send,
    SolidityCall,
    Transfer,
    TypeConversion,
    Unary,
    Unpack,
    Nop,
    Operation,
)
from slither.slithir.operations.codesize import CodeSize
from slither.slithir.operations.member import MemberLeft
from slither.slithir.tmp_operations.argument import Argument, ArgumentType
from slither.slithir.tmp_operations.tmp_call import TmpCall
from slither.slithir.tmp_operations.tmp_new_array import TmpNewArray
from slither.slithir.tmp_operations.tmp_new_contract import TmpNewContract
from slither.slithir.tmp_operations.tmp_new_elementary_type import TmpNewElementaryType
from slither.slithir.tmp_operations.tmp_new_structure import TmpNewStructure
from slither.slithir.utils.implicit_conversion import insert_implicit_conversions
from slither.slithir.variables import Constant, ReferenceVariable, TemporaryVariable
from slither.slithir.variables import TupleVariable
from slither.slithir.operations.binary import binary_type_operand
from slither.slithir.utils.utils import CallArgument, LVALUE, RVALUE
from slither.utils.function import get_function_id, get_event_id
from slither.utils.type import export_nested_types_from_variable
from slither.utils.using_for import (
    USING_FOR,
    USING_FOR_KEY,
    global_using_for,
    merge_using_for,
)
from slither.visitors.slithir.expression_to_slithir import ExpressionToSlithIR

if TYPE_CHECKING:
    from slither.core.cfg.node import Node

logger = logging.getLogger("ConvertToIR")


def _type_in_using_for(t: object, using_for: Container[object]) -> bool:
    """Check if type t is in using_for dict, handling unhashable types.

    Some types like lists (used for tuple return types) are unhashable
    and cannot be used as dictionary keys. This safely returns False
    for such types instead of raising TypeError.
    """
    try:
        return t in using_for
    except TypeError:
        logger.debug("Skipping using_for lookup for unhashable type: %s", type(t).__name__)
        return False


def convert_expression(expression: Expression, node: "Node") -> list[Operation]:
    # handle standlone expression
    # such as return true;
    from slither.core.cfg.node import NodeType

    if isinstance(expression, Literal) and node.type in [NodeType.IF, NodeType.IFLOOP]:
        literal_value = expression.value
        literal_type = expression.type
        # Constant only supports str values with an elementary type
        assert isinstance(literal_value, str) and isinstance(literal_type, ElementaryType)
        cst = Constant(literal_value, literal_type)
        cond = Condition(cst)
        cond.set_expression(expression)
        cond.set_node(node)
        return [cond]
    if isinstance(expression, Identifier) and node.type in [
        NodeType.IF,
        NodeType.IFLOOP,
    ]:
        identifier_value = expression.value
        assert isinstance(identifier_value, RVALUE)
        cond = Condition(identifier_value)
        cond.set_expression(expression)
        cond.set_node(node)
        return [cond]

    visitor = ExpressionToSlithIR(expression, node)
    result = visitor.result()
    is_solidity = node.compilation_unit.is_solidity
    result = apply_ir_heuristics(result, node, is_solidity)

    if result:
        if node.type in [NodeType.IF, NodeType.IFLOOP]:
            prev = result[-1]
            assert isinstance(prev, (OperationWithLValue))
            prev_lvalue = prev.lvalue
            assert isinstance(prev_lvalue, RVALUE)
            cond = Condition(prev_lvalue)
            cond.set_expression(expression)
            cond.set_node(node)
            result.append(cond)
        elif node.type == NodeType.RETURN:
            # May return None
            prev = result[-1]
            if isinstance(prev, (OperationWithLValue)):
                prev_lvalue = prev.lvalue
                assert prev_lvalue is None or isinstance(prev_lvalue, RVALUE | TupleVariable)
                r = Return(prev_lvalue)
                r.set_expression(expression)
                r.set_node(node)
                result.append(r)

    if is_solidity:
        result = insert_implicit_conversions(result, node)
    return result


###################################################################################
###################################################################################
# region Helpers
###################################################################################
###################################################################################


def is_value(ins: Operation) -> bool:
    if isinstance(ins, TmpCall):
        if isinstance(ins.ori, Member):
            if ins.ori.variable_right == "value":
                return True
    return False


def is_gas(ins: Operation) -> bool:
    if isinstance(ins, TmpCall):
        if isinstance(ins.ori, Member):
            if ins.ori.variable_right == "gas":
                return True
    return False


def _fits_under_integer(val: int, can_be_int: bool, can_be_uint: bool) -> list[str]:
    """
    Return the list of uint/int that can contain val

    :param val:
    :return:
    """
    ret: list[str] = []
    n = 8
    assert can_be_int | can_be_uint
    while n <= 256:
        if can_be_uint:
            if val <= 2**n - 1:
                ret.append(f"uint{n}")
        if can_be_int:
            if val <= (2**n) / 2 - 1:
                ret.append(f"int{n}")
        n = n + 8
    return ret


def _fits_under_byte(val: int | str) -> list[str]:
    """
    Return the list of byte that can contain val

    :param val:
    :return:
    """

    # If the value is written as an int, it can only be saved in one byte size
    # If its a string, it can be fitted under multiple values

    if isinstance(val, int):
        hex_val = hex(val)[2:]
        size = len(hex_val) // 2
        return [f"bytes{size}"]
    # val is a str
    length = len(val.encode("utf8"))
    return [f"bytes{f}" for f in range(length, 33)] + ["bytes"]


def _argument_type_candidates(arg: CallArgument) -> list[str]:
    """
    Return the list of types (as str) under which arg can be passed as a parameter

    Constant values can be both uint/int, while variables stick to their base type,
    but can changed the size.
    An inline array (e.g. f([1, 2])) is a list of values, its candidates are the ones of its
    first element.
    """
    if isinstance(arg, Function):
        return [arg.signature_str]
    if isinstance(arg, (Contract, Enum, Structure, Type)):
        # Types, contracts, enums and structures (e.g. abi.decode(...), type(...))
        return [str(arg)]
    if not isinstance(arg, (Variable, SolidityVariable)):
        # Inline array
        return [f"{t}[{len(arg)}]" for t in _argument_type_candidates(arg[0])]

    arg_type = arg.type
    if isinstance(arg_type, ElementaryType) and arg_type.type in ElementaryTypeInt + Uint + Byte + [
        "string"
    ]:
        return _elementary_argument_type_candidates(arg, arg_type)
    return [get_type(arg_type)]


def _elementary_argument_type_candidates(
    arg: Variable | SolidityVariable, arg_type: ElementaryType
) -> list[str]:
    """The int, uint, bytes or string types an argument of an elementary type converts to"""
    value: bool | int | str | None
    if isinstance(arg, Constant):
        value = arg.value
        can_be_uint = True
        can_be_int = True
    else:
        value = MaxValues[arg_type.type]
        can_be_int = arg_type.type in ElementaryTypeInt
        can_be_uint = arg_type.type in Uint

    if arg_type.type in ElementaryTypeInt + Uint:
        # Integer constants and integer max values are int
        assert isinstance(value, int)
        return _fits_under_integer(value, can_be_int, can_be_uint)
    if value is None and arg_type.type in ["bytes", "string"]:
        return ["bytes", "string"]
    assert value is not None
    type_args = _fits_under_byte(value)
    if arg_type.type == "string":
        type_args += ["string"]
    return type_args


def _find_function_from_parameter(
    arguments: Sequence[CallArgument],
    candidates: Sequence[Function],
    full_comparison: bool,
) -> Function | None:
    """
    Look for a function in candidates that can be the target based on the ir's call arguments

    Try the implicit type conversion for uint/int/bytes. Constant values can be both uint/int
    While variables stick to their base type, but can changed the size.
    If full_comparison is True it will do a comparison of all the arguments regardless if
    the candidate remained is one.

    :param arguments:
    :param candidates:
    :param full_comparison:
    :return:
    """
    for idx, arg in enumerate(arguments):
        type_args = _argument_type_candidates(arg)

        not_found = True
        candidates_kept: list[Function] = []
        for type_arg in type_args:
            if not not_found:
                break
            candidates_kept = []
            for candidate in candidates:
                param = get_type(candidate.parameters[idx].type)
                if param == type_arg:
                    not_found = False
                    candidates_kept.append(candidate)

            if len(candidates_kept) == 1 and not full_comparison:
                return candidates_kept[0]
        candidates = candidates_kept
    if len(candidates) == 1:
        return candidates[0]
    return None


def is_temporary(ins: Operation) -> bool:
    return isinstance(
        ins,
        (Argument, TmpNewElementaryType, TmpNewContract, TmpNewArray, TmpNewStructure),
    )


# endregion
###################################################################################
###################################################################################
# region Calls modification
###################################################################################
###################################################################################


def integrate_value_gas(result: list[Operation]) -> list[Operation]:
    """
    Integrate value and gas temporary arguments to call instruction
    """
    was_changed = True
    while was_changed:
        # We loop until we do not find any call to value or gas
        _set_call_origins(result)
        to_remove, variable_to_replace = _fold_value_and_gas(result)
        was_changed = len(to_remove) > 0
        # Remove the call to value/gas instruction
        result = [i for i in result if i not in to_remove]
        if _redirect_value_and_gas_calls(result, variable_to_replace):
            was_changed = True
    return result


def _set_call_origins(result: list[Operation]) -> None:
    """Link each temporary call to the operation that produced what it calls"""
    assigments: dict[str | None, OperationWithLValue] = {}
    for i in result:
        if isinstance(i, OperationWithLValue) and i.lvalue:
            assigments[i.lvalue.name] = i
        if isinstance(i, TmpCall):
            if isinstance(i.called, Variable) and i.called.name in assigments:
                i.set_ori(assigments[i.called.name])


def _value_or_gas(ins: Operation) -> ArgumentType | None:
    if is_value(ins):
        return ArgumentType.VALUE
    if is_gas(ins):
        return ArgumentType.GAS
    return None


def _fold_value_and_gas(
    result: list[Operation],
) -> tuple[list[Operation], dict[str | None, MemberLeft]]:
    """
    Turn the argument of each call to value or gas into a value or gas argument of the call.
    Return the calls to value or gas, and the call each of their results stands for
    """
    to_remove: list[Operation] = []
    variable_to_replace: dict[str | None, MemberLeft] = {}
    for prev_ins, ins in pairwise(result):
        # value can be shadowed, so we check that the prev ins
        # is an Argument
        argument_type = _value_or_gas(ins)
        if not isinstance(prev_ins, Argument) or argument_type is None:
            continue
        # Types checked by is_value / is_gas
        assert isinstance(ins, TmpCall)
        ori = ins.ori
        call_lvalue = ins.lvalue
        assert isinstance(ori, Member) and call_lvalue is not None
        prev_ins.set_type(argument_type)
        prev_ins.call_id = ori.variable_left.name
        to_remove.append(ins)
        variable_to_replace[call_lvalue.name] = ori.variable_left
    return to_remove, variable_to_replace


def _redirect_value_and_gas_calls(
    result: list[Operation], variable_to_replace: dict[str | None, MemberLeft]
) -> bool:
    """Make the calls (and their arguments) on the result of value or gas target the call"""
    was_changed = False
    for ins in result:
        if isinstance(ins, TmpCall):
            # use of while if there redirections
            while ins.called.name in variable_to_replace:
                was_changed = True
                ins.call_id = variable_to_replace[ins.called.name].name
                ins.called = variable_to_replace[ins.called.name]
        if isinstance(ins, Argument):
            while ins.call_id in variable_to_replace:
                was_changed = True
                ins.call_id = variable_to_replace[ins.call_id].name
    return was_changed


# endregion
###################################################################################
###################################################################################
# region Calls modification and Type propagation
###################################################################################
###################################################################################


def get_declared_param_names(
    ins: (
        NewStructure
        | NewContract
        | InternalCall
        | LibraryCall
        | HighLevelCall
        | InternalDynamicCall
        | EventCall
        | SolidityCall
    ),
) -> list[list[str | None]] | None:
    """
    Given a call operation, return the list of parameter names, in the order
    listed in the function declaration.
    #### Parameters
    ins -
        The call instruction
    #### Possible Returns
    List[List[str]] -
        A list of list of parameters in declaration order. Note only if it's a Function there can be multiple list
    None -
        Workaround: Unable to obtain list of parameters in declaration order
    """
    if isinstance(ins, NewStructure):
        return [
            [x.name for x in ins.structure.elems_ordered if not isinstance(x.type, MappingType)]
        ]
    if isinstance(ins, (InternalCall, LibraryCall, HighLevelCall)):
        if isinstance(ins.function, Function):
            res: list[list[str | None]] = [[p.name for p in ins.function.parameters]]
            for f in ins.function.overrides:
                res.append([p.name for p in f.parameters])
            return res
        return None
    if isinstance(ins, InternalDynamicCall):
        return [[p.name for p in ins.function_type.params]]
    if isinstance(ins, SolidityCall):
        if isinstance(ins.function, SolidityCustomRevert):
            return [[p.name for p in ins.function.custom_error.parameters]]
        return None
    if isinstance(ins, EventCall):
        # Events may be overloaded: named arguments select the declaration whose parameters
        # have exactly those names, as solc does
        names = set(ins.names or [])
        candidates = [[p.name for p in event.elems] for event in _events_named(ins)]
        return [c for c in candidates if not names or set(c) == names] or None

    assert isinstance(ins, NewContract)
    return None


def _events_named(ins: EventCall) -> list[Event]:
    """The events that `emit Name(...)` may refer to: those of the emitting contract and the
    top-level ones."""
    function = ins.node.function
    events: list[Event] = list(function.compilation_unit.events_top_level)
    if isinstance(function, FunctionContract):
        events += function.contract.events
    return [event for event in events if event.name == ins.name]


def reorder_arguments(
    args: list[CallArgument], call_names: list[str], decl_names: list[list[str | None]]
) -> list[CallArgument]:
    """
    Reorder named struct constructor arguments so that they match struct declaration ordering rather
    than call ordering
    E.g. for `struct S { int x; int y; }` we reorder `S({y : 2, x : 3})` to `S(3, 2)`
    #### Parameters
    args -
        Arguments to constructor call, in call order
    names -
        Parameter names in call order
    decl_names -
        List of list of parameter names in declaration order
    #### Returns
    Reordered arguments to constructor call, now in declaration order
    """
    assert len(args) == len(call_names)
    for names in decl_names:
        assert len(call_names) == len(names)

    args_ret = []
    index_seen = []  # Will have the correct index order

    # We search for declaration of parameters that is fully compatible with the call arguments
    # that is why if a arg name is not present in the call name we break and clear index_seen
    # Known issue if the overridden function reuse the same parameters' name but in different positions
    for names in decl_names:
        if len(index_seen) == len(args):
            break

        for n in names:
            # A declared name absent from the call (or an unnamed parameter) is not compatible
            if n is None or n not in call_names:
                index_seen.clear()
                break
            ind = call_names.index(n)
            if ind in index_seen:
                continue
            index_seen.append(ind)

    for ind in index_seen:
        args_ret.append(args[ind])

    return args_ret


def propagate_type_and_convert_call(result: list[Operation], node: "Node") -> list[Operation]:
    """
    Propagate the types variables and convert tmp call to real call operation
    """
    pending = _PendingArguments()
    # If the node.function is a FunctionTopLevel, then it does not have a contract
    node_function = node.function
    contract = node_function.contract if isinstance(node_function, FunctionContract) else None

    # The results of the calls found to return nothing
    voided: list[Variable] = []
    idx = 0
    # use of while len() as result can be modified during the iteration
    while idx < len(result):
        ins = result[idx]

        if isinstance(ins, TmpCall):
            new_ins = extract_tmp_call(ins, contract)
            new_ins.set_node(ins.node)
            ins = new_ins
            result[idx] = ins

        pending.read(ins)
        pending.attach(ins)

        if is_temporary(ins):
            del result[idx]
            continue

        lvalue = ins.lvalue if isinstance(ins, OperationWithLValue) else None
        idx = _replace_by_propagated(result, idx, node)
        replaced = result[idx]
        if (
            lvalue is not None
            and isinstance(replaced, OperationWithLValue)
            and replaced.lvalue is None
        ):
            voided.append(lvalue)
        idx = idx + 1
    _drop_void_returned_values(result, voided)
    return result


def _drop_void_returned_values(irs: list[Operation], voided: list[Variable]) -> None:
    """
    ``return f();`` with f returning nothing returns no value: the Return built for the result
    of the call (before the call was found to return nothing) does not read it
    """
    for idx, ir in enumerate(irs):
        if not isinstance(ir, Return):
            continue
        values: list[RVALUE | TupleVariable | Function | None] = [
            v for v in ir.values if not any(v is result for result in voided)
        ]
        if len(values) == len(ir.values):
            continue
        new_return = Return(values)
        new_return.set_expression(ir.expression)
        new_return.set_node(ir.node)
        irs[idx] = new_return


class _PendingArguments:
    """The arguments (ARG_ operations) read so far, waiting for the call they belong to"""

    def __init__(self) -> None:
        self.values: dict[str | None, CallArgument] = {}
        self.gas: dict[str | None, CallArgument] = {}
        self.data: list[CallArgument] = []

    def read(self, ins: Operation) -> None:
        # If there's two consecutive type conversions, keep only the last
        # ARG_CALL x                             call_data = [x]
        # TMP_4 = CONVERT x to Fix               call_data = []
        # TMP_5 = CONVERT TMP_4 to uint192       call_data = [TMP_5]
        if isinstance(ins, TypeConversion):
            converted = ins.variable
            if isinstance(converted, (Variable, SolidityVariable)) and converted in self.data:
                self.data.remove(converted)

        if isinstance(ins, Argument):
            # In case of duplicate arguments we overwrite the value
            # This can happen because of addr.call.value(1).value(2)
            if ins.get_type() in [ArgumentType.GAS]:
                self.gas[ins.call_id] = ins.argument
            elif ins.get_type() in [ArgumentType.VALUE]:
                self.values[ins.call_id] = ins.argument
            else:
                assert ins.get_type() == ArgumentType.CALL
                self.data.append(ins.argument)

    def attach(self, ins: Operation) -> None:
        """Give a call the arguments, value and gas read for it"""
        if isinstance(ins, (HighLevelCall, NewContract, InternalDynamicCall)):
            self._attach_value_and_gas(ins)

        if isinstance(ins, Call) and (ins.names is not None):
            assert isinstance(
                ins,
                (
                    NewStructure,
                    NewContract,
                    InternalCall,
                    LibraryCall,
                    HighLevelCall,
                    InternalDynamicCall,
                    EventCall,
                    SolidityCall,
                ),
            )
            decl_param_names = get_declared_param_names(ins)
            if decl_param_names is not None:
                self.data = reorder_arguments(self.data, ins.names, decl_param_names)

        if isinstance(ins, (Call, NewContract, NewStructure)):
            # We might have stored some arguments for libraries
            if ins.arguments:
                self.data = ins.arguments + self.data
            ins.arguments = self.data
            self.data = []

    def _attach_value_and_gas(self, ins: HighLevelCall | NewContract | InternalDynamicCall) -> None:
        if ins.call_id in self.values:
            call_value = self.values[ins.call_id]
            # value(x) is called with a variable
            assert isinstance(call_value, (Variable, SolidityVariable))
            ins.call_value = call_value
        if ins.call_id in self.gas and isinstance(ins, (HighLevelCall, InternalDynamicCall)):
            call_gas = self.gas[ins.call_id]
            # gas(x) is called with a variable
            assert isinstance(call_gas, (Variable, SolidityVariable))
            ins.call_gas = call_gas


def _replace_by_propagated(result: list[Operation], idx: int, node: "Node") -> int:
    """
    Propagate the types of result[idx], replacing it by the operation(s) it converts to.
    Return the index of the last operation replacing it
    """
    ins = result[idx]
    propagated = propagate_types(ins, node)
    if isinstance(propagated, Operation):
        propagated.set_node(ins.node)
        result[idx] = propagated
        return idx
    if propagated is None or len(propagated) == 0:
        return idx
    for new_ins in propagated:
        new_ins.set_node(ins.node)
    result[idx : idx + 1] = propagated
    _forward_push_value(ins, propagated, result[idx + len(propagated) :])
    return idx + len(propagated) - 1


def _forward_push_value(call: Operation, lowered: list[Operation], later: list[Operation]) -> None:
    """Use the value of a lowered array push wherever the result of the call is used.

    ``push()`` evaluates to a reference to the new element (the lvalue of the Index of the
    lowering), so that ``arr.push() = v`` writes into the array. Before solc 0.6,
    ``push(v)`` evaluates to the new length (the lvalue of the Binary of the lowering).
    """
    if not isinstance(call, HighLevelCall) or call.function_name != "push":
        return
    result = call.lvalue
    if result is None:
        return
    value_kind = Binary if call.arguments else Index
    value = next(ir.lvalue for ir in lowered if isinstance(ir, value_kind))
    assert value is not None
    for ir in later:
        _replace_in_operation(ir, result, value)


def _code_member(ir: Member, bytecode: str | None) -> Assignment | None:
    """Replace type(C).creationCode/runtimeCode by the code the compiler gave, in hex.

    Without bytecode (an AST-only compilation), the value is unknown: the member access stays,
    typed bytes.
    """
    if bytecode is None:
        _member_lvalue(ir).set_type(ElementaryType("bytes"))
        return None
    value = Constant("0x" + bytecode, ElementaryType("bytes"), original_value=f'hex"{bytecode}"')
    return _constant_member(ir, value, "bytes")


def _convert_type_contract(ir: Member) -> Assignment | None:
    """Replace a member of type(C) (creationCode, runtimeCode, interfaceId, name) by its value"""
    variable_left = ir.variable_left
    assert isinstance(variable_left, TemporaryVariable)
    assert isinstance(variable_left.type, TypeInformation)
    contract = variable_left.type.type
    scope = ir.node.file_scope
    crytic_unit = ir.node.compilation_unit.crytic_compile_compilation_unit

    if ir.variable_right == "creationCode":
        return _code_member(ir, scope.bytecode_init(crytic_unit, contract.name))
    if ir.variable_right == "runtimeCode":
        return _code_member(ir, scope.bytecode_runtime(crytic_unit, contract.name))
    if ir.variable_right == "interfaceId":
        if not isinstance(contract, Contract):
            raise SlithIRError(f"type({contract.name}).interfaceId requires a contract")
        interface_id = 0
        for entry_point in contract.functions_entry_points:
            interface_id = interface_id ^ get_function_id(entry_point.full_name)
        value = Constant(str(interface_id), constant_type=ElementaryType("bytes4"))
        return _constant_member(ir, value, "bytes4")
    if ir.variable_right == "name":
        return _constant_member(ir, Constant(contract.name), "string")

    raise SlithIRError(f"type({contract.name}).{ir.variable_right} is unknown")


def _member_lvalue(ir: Member) -> ReferenceVariable:
    """Return the lvalue of a Member, which is always a reference (checked by Member)"""
    lvalue = ir.lvalue
    assert isinstance(lvalue, ReferenceVariable)
    return lvalue


def propagate_types(ir: Operation, node: "Node") -> Operation | list[Operation] | None:
    """
    Type the lvalue of ir if it has no type yet, from its operands or its target.
    Return the operation(s) replacing ir, if any (e.g. a call converted to a library call)
    """
    lvalue = ir.lvalue if isinstance(ir, OperationWithLValue) else None
    if lvalue is None:
        return None
    _retype_binary_with_literal_left(ir, lvalue)
    lvalue_type = lvalue.type
    # Force assignment in case of missing previous correct type
    if lvalue_type is not None and not (isinstance(lvalue_type, list) and len(lvalue_type) == 0):
        return None
    if isinstance(ir, (HighLevelCall, InternalCall, InternalDynamicCall, LowLevelCall, Member)):
        return _propagate_call_types(ir, node)
    if _propagate_value_types(ir, lvalue) or _propagate_new_types(ir, lvalue):
        return None
    if not isinstance(ir, (Delete, Argument, TmpCall, *_TMP_NEW_OPERATIONS)):
        raise SlithIRError(f"Not handling {type(ir)} during type propagation")
    # Nothing to propagate, or a temporary operation that is removed later
    return None


_TMP_NEW_OPERATIONS = (TmpNewArray, TmpNewContract, TmpNewStructure, TmpNewElementaryType)


def _retype_binary_with_literal_left(ir: Operation, lvalue: Variable) -> None:
    if (
        isinstance(ir, Binary)
        and isinstance(ir.variable_left, Constant)
        and not BinaryType.return_bool(ir.type)
    ):
        # The other operand (e.g. the reference of `-a[0]`) is only typed now
        operand = binary_type_operand(ir.variable_left, ir.variable_right, ir.type)
        lvalue.set_type(operand.type)


def _propagate_call_types(
    ir: HighLevelCall | InternalCall | InternalDynamicCall | LowLevelCall | Member, node: "Node"
) -> Operation | list[Operation] | None:
    """Type the lvalue of a call or of a member access, or return the operations replacing it"""
    if isinstance(ir, LibraryCall):
        lib_contract = ir.destination
        # The destination of a library call is always the library (see LibraryCall)
        assert isinstance(lib_contract, Contract)
        return convert_type_library_call(ir, lib_contract)
    if isinstance(ir, HighLevelCall):
        return _propagate_high_level_call(ir, node)
    if isinstance(ir, Member):
        return _propagate_types_member(ir, _member_lvalue(ir))
    if isinstance(ir, LowLevelCall):
        raise SlithIRError(f"Low level call {ir} converted before its type propagation")
    if isinstance(ir, InternalCall):
        _resolve_internal_call(ir, node)
        function = ir.function
        assert function is not None
        _set_return_type(ir, function.return_type)
    else:
        _set_return_type(ir, ir.function_type.return_type)
    return None


def _set_return_type(ir: OperationWithLValue, return_type: list[Type] | None) -> None:
    """
    Type the lvalue of a call with the types the target returns (not a list for a single one),
    or remove the lvalue of a call returning nothing
    """
    if return_type is None or len(return_type) == 0:
        ir.lvalue = None
        return
    lvalue = ir.lvalue
    assert lvalue is not None
    if len(return_type) == 1:
        lvalue.set_type(return_type[0])
    else:
        lvalue.set_type(return_type)


def _resolve_internal_call(ir: InternalCall, node: "Node") -> None:
    if ir.function is not None:
        return
    func = node.function
    # the target contract might be None if its a top level function
    function_contract = func.contract if isinstance(func, FunctionContract) else None
    convert_type_of_high_and_internal_level_call(ir, function_contract)


def _propagate_value_types(ir: Operation, lvalue: Variable) -> bool:
    """
    Type the lvalue of an operation computing a value from its operands.
    Return False if ir is not such an operation
    """
    if isinstance(ir, Assignment):
        lvalue.set_type(_assigned_type(ir))
    elif isinstance(ir, Binary):
        if BinaryType.return_bool(ir.type):
            lvalue.set_type(ElementaryType("bool"))
        else:
            operand = binary_type_operand(ir.variable_left, ir.variable_right, ir.type)
            lvalue.set_type(operand.type)
    elif isinstance(ir, Index):
        left_type = ir.variable_left.type
        if isinstance(left_type, MappingType):
            lvalue.set_type(left_type.type_to)
        elif isinstance(left_type, ArrayType):
            lvalue.set_type(left_type.type)
    elif isinstance(ir, IndexRange):
        # A slice has the type of its base, typed only now when the base is a call result
        lvalue.set_type(ir.base.type)
    elif isinstance(ir, (TypeConversion, Unary, Unpack, SolidityCall)):
        _propagate_typed_operation_types(ir, lvalue)
    else:
        return False
    return True


def _assigned_type(ir: Assignment) -> Type | list[Type] | Function | None:
    """The type of the value an assignment copies.

    A function, or a reference to one (this.f), is typed with its function type: the type of
    a Function is its list of return types. solc's type string tells whether it is external.
    """
    value = ir.rvalue
    function = value.type if isinstance(value, ReferenceVariable) else value
    if not isinstance(function, Function):
        return value.type
    type_string = ir.variable_return_type
    is_external = isinstance(type_string, str) and "external" in type_string.split()

    def variables(declared: list[LocalVariable]) -> list[FunctionTypeVariable]:
        result = []
        for variable in declared:
            typed = FunctionTypeVariable()
            typed.set_type(variable.type)
            result.append(typed)
        return result

    return FunctionType(
        variables(function.parameters),
        variables(function.returns),
        "external" if is_external else "internal",
    )


def _propagate_typed_operation_types(
    ir: TypeConversion | Unary | Unpack | SolidityCall, lvalue: Variable
) -> None:
    if isinstance(ir, TypeConversion):
        lvalue.set_type(ir.type)
    elif isinstance(ir, Unary):
        lvalue.set_type(ir.rvalue.type)
    elif isinstance(ir, Unpack):
        tuple_type = ir.tuple.type
        # The type of a tuple is the list of the types of its elements
        assert tuple_type is not None and not isinstance(tuple_type, (Type, Function))
        lvalue.set_type(tuple_type[ir.index])
    else:
        if ir.function.name in ["type(address)", "type()"]:
            type_arg = ir.arguments[0]
            # type(X) is only valid on contracts, elementary types and enums
            assert isinstance(type_arg, (Contract, ElementaryType, Enum))
            ir.function.return_type = [TypeInformation(type_arg)]
        sol_return_type = ir.function.return_type
        if len(sol_return_type) == 1:
            lvalue.set_type(sol_return_type[0])
        elif len(sol_return_type) > 1:
            lvalue.set_type(list(sol_return_type))


def _propagate_new_types(ir: Operation, lvalue: Variable) -> bool:
    """
    Type the lvalue of an operation creating a value (or of send).
    Return False if ir is not such an operation
    """
    if isinstance(ir, InitArray):
        first_value = ir.init_values[0]
        assert isinstance(first_value, (Variable, SolidityVariable))
        element_type = first_value.type
        # ArrayType requires a Type
        assert isinstance(element_type, Type)
        lvalue.set_type(ArrayType(element_type, len(ir.init_values)))
    elif isinstance(ir, NewArray):
        lvalue.set_type(ir.array_type)
    elif isinstance(ir, NewContract):
        lvalue.set_type(ir.contract_name)
    elif isinstance(ir, NewElementaryType):
        lvalue.set_type(ir.type)
    elif isinstance(ir, NewStructure):
        lvalue.set_type(UserDefinedType(ir.structure))
    elif isinstance(ir, Send):
        lvalue.set_type(ElementaryType("bool"))
    else:
        return False
    return True


def _using_for_of(node: "Node", t: object) -> USING_FOR:
    """The `using for` directives a call on a value of type t in node can use"""
    node_function = node.function
    if isinstance(node_function, FunctionTopLevel):
        using_for = node_function.using_for_complete
    else:
        assert isinstance(node_function, FunctionContract)
        # A body resolves `using for` where it is written, not in the contracts inheriting it
        using_for = node_function.contract_declarer.using_for_complete
    global_directives = global_using_for(t)
    return merge_using_for(using_for, global_directives) if global_directives else using_for


def _is_address(t: object) -> bool:
    return isinstance(t, ElementaryType) and t.name == "address"


def _propagate_high_level_call(
    ir: HighLevelCall, node: "Node"
) -> Operation | list[Operation] | None:
    """Convert a high level call to the operation(s) it is, based on the type of its destination"""
    destination = ir.destination
    # Only library calls (handled before) have a contract as destination
    assert not isinstance(destination, Contract)
    t = destination.type
    # Temporary operation (they are removed later)
    if t is None:
        return None
    if _is_address(t) and can_be_solidity_func(ir):
        return convert_to_solidity_func(ir)
    new_ir = _convert_using_for_call(ir, node, t)
    if new_ir is not None:
        return new_ir
    if isinstance(t, UserDefinedType) and isinstance(t.type, Contract):
        # the target contract of the IR is the t_type (the destination of the call)
        return convert_type_of_high_and_internal_level_call(ir, t.type)
    if _is_address(t) or (isinstance(t, TypeAlias) and _is_address(t.underlying_type)):
        return _convert_call_to_address(ir, node)
    return _convert_array_member_call(ir, node, t)


def _convert_using_for_call(
    ir: HighLevelCall, node: "Node", t: Type | list[Type] | Function
) -> LibraryCall | InternalCall | None:
    """Convert a call to a function attached by `using for` (to the type, or to `this`)"""
    using_for = _using_for_of(node, t)
    if _type_in_using_for(t, using_for) or "*" in using_for:
        new_ir = convert_to_library_or_top_level(ir, node, using_for)
        if new_ir is not None:
            return new_ir
    node_function = node.function
    if (
        _is_address(t)
        and ir.destination.name == "this"
        and isinstance(node_function, FunctionContract)
        and UserDefinedType(node_function.contract) in using_for
    ):
        return convert_to_library_or_top_level(ir, node, using_for)
    return None


def _convert_call_to_address(ir: HighLevelCall, node: "Node") -> Operation | None:
    """Convert a call on an address: a call to the contract itself, or a low level call"""
    if ir.destination.name == "this":
        node_function = node.function
        # Cannot be a top level function with this.
        assert isinstance(node_function, FunctionContract)
        # the target contract is the contract itself
        return convert_type_of_high_and_internal_level_call(ir, node_function.contract)
    if can_be_low_level(ir):
        return convert_to_low_level(ir)
    return None


def _convert_array_member_call(
    ir: HighLevelCall, node: "Node", t: Type | list[Type] | Function
) -> list[Operation] | None:
    """Convert push (append in Vyper) and pop of an array or bytes into several operations"""
    if not isinstance(t, ArrayType) and not (isinstance(t, ElementaryType) and t.type == "bytes"):
        return None
    if ir.function_name in ["push", "append"] and len(ir.arguments) <= 1:
        return convert_to_push(ir, node)
    if ir.function_name == "pop" and len(ir.arguments) == 0:
        return convert_to_pop(ir, node)
    return None


def _propagate_types_member(ir: Member, lvalue: ReferenceVariable) -> Operation | None:
    """
    Propagate the type of a Member operation, whose lvalue has no type yet.
    Return the operation replacing the Member, if any
    """
    left = ir.variable_left
    # Only variables have a type here
    # Contracts, enums, events, errors, functions, import placeholders or elementary types
    # (e.g. bytes.concat) are handled below.
    left_type = left.type if isinstance(left, (Variable, SolidityVariable)) else None
    if _is_yul_offset(ir):
        # `x.offset` of a state variable in assembly: its byte offset in its slot
        lvalue.set_type(ElementaryType("uint256"))
        return None
    if isinstance(left, (Variable, SolidityVariable)):
        new_ir = _convert_member_of_value(ir, lvalue, left)
        if new_ir is not None:
            return new_ir
    if ir.variable_right == "selector":
        selector = _selector_member(ir, left, left_type)
        if selector is not None:
            return selector
    if isinstance(left, TemporaryVariable) and isinstance(left_type, TypeInformation):
        return _convert_type_contract(ir)
    member_type = _FUNCTION_VALUE_MEMBERS.get(str(ir.variable_right))
    if isinstance(left_type, FunctionType) and left_type.is_external and member_type is not None:
        # The selector and address of a function value known only at run time
        lvalue.set_type(ElementaryType(member_type))
        return None
    _type_member(ir, lvalue)
    return None


_FUNCTION_VALUE_MEMBERS = {"selector": "bytes4", "address": "address"}


def _is_yul_offset(ir: Member) -> bool:
    scope = ir.node.scope
    return (
        isinstance(scope, Scope)
        and scope.is_yul
        and isinstance(ir.variable_left, StateVariable)
        and ir.variable_right == "offset"
    )


def _convert_member_of_value(
    ir: Member, lvalue: ReferenceVariable, left: Variable | SolidityVariable
) -> Length | SolidityCall | CodeSize | None:
    """Convert the members of an array or address that are computed (length, balance...)"""
    left_type = left.type
    if ir.variable_right == "length" and isinstance(left_type, (ElementaryType, ArrayType)):
        new_length = Length(left, lvalue)
        assert ir.expression
        new_length.set_expression(ir.expression)
        lvalue.points_to = left
        new_length.set_node(ir.node)
        return new_length
    if not isinstance(left_type, ElementaryType):
        return None
    # This only happen for .balance/code/codehash access on a variable for which we dont know at
    # early parsing time the type
    # Like
    # function return_addr() internal returns(addresss)
    #
    # return_addr().balance
    # The REF variable created for the member is turned into a temporary by
    # convert_value_references
    if ir.variable_right.name in ["balance", "code", "codehash"]:
        sol_func = SolidityFunction(ir.variable_right.name + "(address)")
        s = SolidityCall(sol_func, 1, lvalue, sol_func.return_type)
        s.arguments.append(left)
        s.set_expression(ir.expression)
        (return_type,) = sol_func.return_type
        lvalue.set_type(return_type)
        s.set_node(ir.node)
        return s
    if ir.variable_right == "codesize":
        b = CodeSize(left, lvalue)
        b.set_expression(ir.expression)
        b.set_node(ir.node)
        return b
    return None


def _selector_member(
    ir: Member, left: object, left_type: Type | list[Type] | Function | None
) -> Assignment | None:
    """Replace the selector of an error, an event or a function by its value"""
    if isinstance(left, CustomError):
        selector = get_function_id(left.solidity_signature)
        return _constant_member(ir, Constant(str(selector), ElementaryType("bytes4")), "bytes4")
    if isinstance(left, Event):
        # the event selector returns a bytes32, which is different from the error/function
        # selector which returns a bytes4
        selector = get_event_id(left.full_name)
        return _constant_member(ir, Constant(str(selector), ElementaryType("bytes32")), "bytes32")
    # A function, as in `f.selector`, or a function value, as in `this.f.selector`
    function = left if isinstance(left, Function) else left_type
    if isinstance(function, Function):
        selector = get_function_id(function.solidity_signature)
        return _constant_member(ir, Constant(str(selector), ElementaryType("bytes4")), "bytes4")
    return None


def _constant_member(ir: Member, value: Constant, value_type: str) -> Assignment:
    """Replace a member access by the assignment of its constant value"""
    lvalue = _member_lvalue(ir)
    assignment = Assignment(lvalue, value, ElementaryType(value_type))
    assignment.set_expression(ir.expression)
    assignment.set_node(ir.node)
    lvalue.set_type(ElementaryType(value_type))
    return assignment


def _type_member(ir: Member, lvalue: ReferenceVariable) -> None:
    """Type the lvalue of a member that is not computed: a function, field, or state variable"""
    left = ir.variable_left
    ir_func = ir.node.function
    # Handling of this.function_name usage
    if (
        left == SolidityVariable("this")
        and isinstance(ir_func, FunctionContract)
        and str(ir.variable_right) in [x.name for x in ir_func.contract.functions]
    ):
        # Assumption that this.function_name can only compile if
        # And the contract does not have two functions starting with function_name
        # Otherwise solc raises:
        # Error: Member "f" not unique after argument-dependent lookup in contract
        targeted_function = next(
            x for x in ir_func.contract.functions if x.name == str(ir.variable_right)
        )
        lvalue.set_type(targeted_function)
        return
    t: Type | list[Type] | Function | None = None
    if isinstance(left, (Variable, SolidityVariable)):
        t = left.type
    elif isinstance(left, (Contract, Enum, Structure)):
        t = UserDefinedType(left)
    # can be None due to temporary operation
    if isinstance(t, UserDefinedType):
        _type_member_of_user_defined_type(ir, lvalue, t)


def _type_member_of_user_defined_type(
    ir: Member, lvalue: ReferenceVariable, t: UserDefinedType
) -> None:
    type_t = t.type
    if isinstance(type_t, Enum):
        lvalue.set_type(t)
        return
    if isinstance(type_t, Structure):
        elems = type_t.elems
        for elem in elems:
            if elem == ir.variable_right:
                lvalue.set_type(elems[elem].type)
        return
    assert isinstance(type_t, Contract)
    # Allow type propagation as a Function
    # Only for reference variables
    # This allows to track the selector keyword
    # We don't need to check for function collision, as solc prevents the use of selector
    # if there are multiple functions with the same name
    f = next((f for f in type_t.functions if f.name == ir.variable_right), None)
    if f is not None:
        lvalue.set_type(f)
        return
    # Allow propagation for variable access through contract's name
    # like Base_contract.my_variable
    v = next((v for v in type_t.state_variables if v.name == ir.variable_right), None)
    if v is not None:
        lvalue.set_type(v.type)


def extract_tmp_call(ins: TmpCall, contract: Contract | None) -> Call | Nop:
    """Convert a temporary call to the call (or creation) it is, from what is called"""
    assert isinstance(ins, TmpCall)
    lvalue = ins.lvalue
    # The result of a call is a temporary, a tuple, or the assigned variable
    # (vyper struct initialization from a tuple)
    assert isinstance(lvalue, LVALUE)
    ori = ins.ori
    dynamic_call = _extract_internal_dynamic_call(ins, lvalue)
    if dynamic_call is not None:
        return dynamic_call
    if isinstance(ori, Member):
        return _extract_member_call(ins, ori, lvalue, contract)
    if isinstance(ori, TmpCall):
        r = extract_tmp_call(ori, contract)
        r.set_node(ins.node)
        return r
    solidity_call = _extract_solidity_call(ins, lvalue)
    if solidity_call is not None:
        return solidity_call
    creation = _extract_creation(ins, lvalue)
    if creation is not None:
        return creation
    return _extract_call_to_declaration(ins, lvalue)


def _extract_internal_dynamic_call(ins: TmpCall, lvalue: LVALUE) -> InternalDynamicCall | None:
    """A call to a variable of function type"""
    called = ins.called
    if not isinstance(called, Variable):
        return None
    called_type = called.type
    if not isinstance(called_type, FunctionType):
        return None
    # If the call is made to a variable member, where the member is this
    # We need to convert it to a HighLelelCall and not an internal dynamic call
    ori = ins.ori
    if isinstance(ori, Member) and ori.variable_left == SolidityVariable("this"):
        return None
    call = InternalDynamicCall(lvalue, called, called_type)
    call.set_expression(ins.expression)
    call.call_id = ins.call_id
    # The options of `fs[i]{value: v, gas: g}()`, an external function value
    call.call_value = ins.call_value
    call.call_gas = ins.call_gas
    return call


def _extract_member_call(
    ins: TmpCall, ori: Member, lvalue: LVALUE, contract: Contract | None
) -> Call:
    """A call to a member: ``x.f()``, where x is a contract, a function, a variable..."""
    ori_left = ori.variable_left
    ori_right = ori.variable_right
    # If there is a call on an inherited contract, it is an internal call or an event
    if contract is not None and ori_left in contract.inheritance + [contract]:
        call = _extract_call_to_inherited(ins, ori, lvalue, contract)
        if call is not None:
            return call
    if isinstance(ori_left, Contract):
        return _extract_call_to_contract_member(ins, ori_left, ori_right, lvalue)
    if isinstance(ori_left, Function):
        return _extract_library_call_on_function(ins, ori_left, ori_right, lvalue)
    if isinstance(ori_left, Variable) and isinstance(ori_left.type, Function):
        # An external function value, as in `this.f.g()` with `using L for function() external`
        return _extract_library_call_on_function(ins, ori_left, ori_right, lvalue)
    concat = _extract_concat(ins, ori, lvalue)
    if concat is not None:
        return concat
    return _extract_high_level_call(ins, ori, lvalue)


def _event_call(ins: TmpCall, name: Constant | str) -> EventCall:
    eventcall = EventCall(name, ins.names)
    eventcall.set_expression(ins.expression)
    eventcall.call_id = ins.call_id
    return eventcall


def _extract_call_to_inherited(
    ins: TmpCall, ori: Member, lvalue: LVALUE, contract: Contract
) -> InternalCall | EventCall | None:
    """``Base.f()`` or ``emit Base.E()`` with Base the contract or one it inherits"""
    ori_right = ori.variable_right
    if str(ori_right) in [f.name for f in contract.functions]:
        contract_name = ori.variable_left.name
        # ori_left is one of the contracts, which are always named
        assert contract_name is not None
        internalcall = InternalCall(
            (ori_right, contract_name),
            ins.nbr_arguments,
            lvalue,
            ins.type_call,
            names=ins.names,
        )
        internalcall.set_expression(ins.expression)
        internalcall.call_id = ins.call_id
        return internalcall
    if str(ori_right) in [f.name for f in contract.events]:
        return _event_call(ins, ori_right)
    return None


def _extract_call_to_contract_member(
    ins: TmpCall, ori_left: Contract, ori_right: Constant, lvalue: LVALUE
) -> NewStructure | EventCall | SolidityCall | LibraryCall:
    """``C.S(...)``, ``emit L.E()``, ``revert L.Error()`` or a library call ``L.f()``"""
    st = ori_left.get_structure_from_name(str(ori_right))
    if st is not None:
        op = NewStructure(st, lvalue, names=ins.names)
        op.set_expression(ins.expression)
        op.call_id = ins.call_id
        return op

    # For event emit through library
    # lib L { event E()}
    # ...
    # emit L.E();
    if str(ori_right) in [f.name for f in ori_left.events]:
        return _event_call(ins, ori_right)

    # lib Lib { error Error()} ... revert Lib.Error()
    custom_error = ori_left.custom_errors_as_dict.get(str(ori_right))
    if custom_error is not None:
        assert isinstance(custom_error, CustomError)
        sol_function = SolidityCustomRevert(custom_error)
        solidity_call = SolidityCall(
            sol_function, ins.nbr_arguments, lvalue, ins.type_call, ins.names
        )
        solidity_call.set_expression(ins.expression)
        return solidity_call

    libcall = LibraryCall(
        ori_left,
        ori_right,
        ins.nbr_arguments,
        lvalue,
        ins.type_call,
        names=ins.names,
    )
    libcall.set_expression(ins.expression)
    libcall.call_id = ins.call_id
    return libcall


def _extract_library_call_on_function(
    ins: TmpCall, ori_left: Function | Variable, ori_right: Constant, lvalue: LVALUE
) -> LibraryCall:
    """
    Support for library call where the parameter is a function
    We could merge this with the standard library handling
    Except that we will have some troubles with using_for
    As the type of the function will not match function()
    Additionally we do not have a correct view on the parameters of the tmpcall
    At this level

    library FunctionExtensions {
        function h(function() internal _t, uint8) internal {  }
    }
    contract FunctionMembers {
        using FunctionExtensions for function();

        function f() public {
            f.h(1);
        }
    }
    """
    candidates = _function_library_candidates(ins, ori_right, ori_left)
    if len(candidates) != 1:
        # We do not support several functions of the same name, such as
        # function h(function() internal _t, uint8) internal {  }
        # function h(function() internal _t, bool) internal {  }
        names = [candidate.full_name for candidate in candidates]
        raise SlithIRError(
            "Slither does not support dynamic functions to libraries if functions have the same "
            f"name: {names}"
        )
    lib_func = candidates[0]
    # Library must be from a contract
    assert isinstance(lib_func, FunctionContract)
    lib_call = LibraryCall(
        lib_func.contract,
        Constant(lib_func.name),
        len(lib_func.parameters),
        lvalue,
        "d",
        names=ins.names,
    )
    lib_call.set_expression(ins.expression)
    lib_call.set_node(ins.node)
    lib_call.call_gas = ins.call_gas
    lib_call.call_id = ins.call_id
    lib_call.function = lib_func
    lib_call.arguments.append(ori_left)
    return lib_call


def _function_type_signature(value: Function | Variable) -> tuple[str, str]:
    """The visibility and signature of the function type of a function value, as in
    FunctionType.signature: an internal function, or an external one (`this.f`)"""
    if isinstance(value, Function):
        function, visibility = value, "internal"
    else:
        assert isinstance(value.type, Function)
        function, visibility = value.type, "external"
    params = ",".join(str(p.type) for p in function.parameters)
    returns = ",".join(str(r.type) for r in function.returns)
    return visibility, f"({params}) returns({returns})" if returns else f"({params})"


def _function_library_candidates(
    ins: TmpCall, name: Constant, value: Function | Variable
) -> list[Function]:
    """The functions named name attached by `using for` to the function type of value"""
    node_func = ins.node.function
    using_for: USING_FOR = (
        node_func.contract_declarer.using_for_complete
        if isinstance(node_func, FunctionContract)
        else {}
    )
    visibility, signature = _function_type_signature(value)
    targeted_libraries = list(using_for.get("*", []))
    for key, attached in using_for.items():
        if (
            isinstance(key, FunctionType)
            and key.visibility == visibility
            and key.signature == signature
        ):
            targeted_libraries += attached
    candidates: list[Function] = []
    for lib_contract_type in targeted_libraries:
        if isinstance(lib_contract_type, FunctionContract):
            # Using for with list of functions, this is the function called
            if lib_contract_type.name == name:
                candidates.append(lib_contract_type)
        elif isinstance(lib_contract_type, UserDefinedType) and isinstance(
            lib_contract_type.type, Contract
        ):
            lib_contract = lib_contract_type.type
            candidates += [f for f in lib_contract.functions if f.name == name]
    return candidates


def _extract_concat(ins: TmpCall, ori: Member, lvalue: LVALUE) -> SolidityCall | None:
    """``bytes.concat(...)`` and ``string.concat(...)``"""
    for concatenated in ("bytes", "string"):
        if ori.variable_left == ElementaryType(concatenated) and ori.variable_right == Constant(
            "concat"
        ):
            s = SolidityCall(
                SolidityFunction(f"{concatenated}.concat()"),
                ins.nbr_arguments,
                lvalue,
                ins.type_call,
            )
            s.set_expression(ins.expression)
            return s
    return None


def _extract_high_level_call(ins: TmpCall, ori: Member, lvalue: LVALUE) -> HighLevelCall:
    ori_left = ori.variable_left
    # Checked by HighLevelCall
    assert isinstance(ori_left, (Variable, SolidityVariable))
    msgcall = HighLevelCall(
        ori_left,
        ori.variable_right,
        ins.nbr_arguments,
        lvalue,
        ins.type_call,
        names=ins.names,
    )
    msgcall.call_id = ins.call_id

    if ins.call_gas:
        msgcall.call_gas = ins.call_gas
    if ins.call_value:
        msgcall.call_value = ins.call_value
    msgcall.call_default = ins.call_default
    msgcall.skip_contract_check = ins.skip_contract_check
    msgcall.set_expression(ins.expression)

    return msgcall


def _extract_solidity_call(ins: TmpCall, lvalue: LVALUE) -> SolidityCall | None:
    """A call to a builtin function or a custom error (revert E())"""
    called = ins.called
    if isinstance(called, SolidityVariableComposed) and str(called) == "block.blockhash":
        called = SolidityFunction("blockhash(uint256)")
        ins.called = called

    if isinstance(called, SolidityFunction):
        s = SolidityCall(called, ins.nbr_arguments, lvalue, ins.type_call)
        s.set_expression(ins.expression)
        s.call_value = ins.call_value
        s.call_salt = ins.call_salt
        s.revert_on_failure = ins.revert_on_failure
        return s

    if isinstance(called, CustomError):
        sol_function = SolidityCustomRevert(called)
        s = SolidityCall(sol_function, ins.nbr_arguments, lvalue, ins.type_call, ins.names)
        s.set_expression(ins.expression)
        return s
    return None


def _extract_creation(
    ins: TmpCall, lvalue: LVALUE
) -> NewElementaryType | NewContract | NewArray | None:
    """``new bytes(n)``, ``new C()`` or ``new T[](n)``"""
    ori = ins.ori
    if isinstance(ori, TmpNewElementaryType):
        n = NewElementaryType(ori.type, lvalue)
        n.set_expression(ins.expression)
        return n

    if isinstance(ori, TmpNewContract):
        new_contract = NewContract(ori.contract_type, lvalue)
        new_contract.set_expression(ins.expression)
        new_contract.call_id = ins.call_id
        # The wei bound to a creation function held by a local (see _callable_value)
        call_value = ins.call_value or ori.call_value
        if call_value:
            new_contract.call_value = call_value
        if ins.call_salt:
            new_contract.call_salt = ins.call_salt
        return new_contract

    if isinstance(ori, TmpNewArray):
        array_type = ori.array_type
        # Checked by NewArray
        assert isinstance(array_type, ArrayType)
        new_array = NewArray(array_type, lvalue)
        new_array.set_expression(ins.expression)
        return new_array
    return None


def _extract_call_to_declaration(ins: TmpCall, lvalue: LVALUE) -> Call | Nop:
    """A structure constructor, an event, or a base constructor"""
    called = ins.called
    if isinstance(called, Structure):
        new_structure = NewStructure(called, lvalue, names=ins.names)
        new_structure.set_expression(ins.expression)
        new_structure.call_id = ins.call_id
        return new_structure

    if isinstance(called, Event):
        e = EventCall(called.name, ins.names)
        e.set_expression(ins.expression)
        return e

    if isinstance(called, Contract):
        return _extract_base_constructor_call(ins, called, lvalue)

    raise SlithIRError(f"Not extracted {type(called)} {ins}")


def _extract_base_constructor_call(
    ins: TmpCall, called: Contract, lvalue: LVALUE
) -> InternalCall | Nop:
    constructor = called.constructor
    # Called a base constructor, where there is no constructor
    if constructor is None:
        return Nop()
    # Case where:
    # contract A{ constructor(uint) }
    # contract B is A {}
    # contract C is B{ constructor() A(10) B() {}
    # C calls B(), which does not exist
    # Ideally we should compare here for the parameters types too
    if len(constructor.parameters) != ins.nbr_arguments:
        return Nop()
    internalcall = InternalCall(
        constructor,
        ins.nbr_arguments,
        lvalue,
        ins.type_call,
        ins.names,
    )
    internalcall.call_id = ins.call_id
    internalcall.set_expression(ins.expression)
    return internalcall


# endregion
###################################################################################
###################################################################################
# region Conversion operations
###################################################################################
###################################################################################


def can_be_low_level(ir: HighLevelCall) -> bool:
    return ir.function_name in [
        "transfer",
        "send",
        "call",
        "delegatecall",
        "callcode",
        "staticcall",
        "raw_call",
    ]


def convert_to_low_level(
    ir: HighLevelCall,
) -> Send | LowLevelCall | Transfer:
    """
    Convert to a transfer/send/or low level call
    The function assume to receive a correct IR
    The checks must be done by the caller

    Must be called after can_be_low_level
    """
    destination = ir.destination
    # Only library calls have a contract as destination
    assert isinstance(destination, (Variable, SolidityVariable))
    if ir.function_name == "transfer":
        assert len(ir.arguments) == 1
        transfer_value = ir.arguments[0]
        assert isinstance(transfer_value, (Variable, SolidityVariable))
        transfer = Transfer(destination, transfer_value)
        transfer.set_expression(ir.expression)
        transfer.set_node(ir.node)
        return transfer
    if ir.function_name == "send":
        assert len(ir.arguments) == 1
        send_value = ir.arguments[0]
        assert isinstance(send_value, (Variable, SolidityVariable))
        send_lvalue = ir.lvalue
        assert isinstance(send_lvalue, LVALUE)
        send = Send(destination, send_value, send_lvalue)
        send.set_expression(ir.expression)
        send.set_node(ir.node)
        send_lvalue.set_type(ElementaryType("bool"))
        return send
    if ir.function_name in [
        "call",
        "delegatecall",
        "callcode",
        "staticcall",
        "raw_call",
    ]:
        call_lvalue = ir.lvalue
        assert isinstance(call_lvalue, LVALUE)
        new_ir = LowLevelCall(
            destination, ir.function_name, ir.nbr_arguments, call_lvalue, ir.type_call
        )
        new_ir.call_gas = ir.call_gas
        new_ir.call_value = ir.call_value
        new_ir.arguments = ir.arguments
        if ir.node.compilation_unit.is_vyper:
            # The value of Vyper's raw_call depends on its options (see vyper_parsing): the
            # data is bounded by max_outsize
            expression = ir.expression
            outsize = expression.max_outsize if isinstance(expression, CallExpression) else None
            data_type = ElementaryType("bytes", outsize)
            vyper_types: dict[str, list[Type]] = {
                "tuple(bool,bytes)": [ElementaryType("bool"), data_type],
                "bytes": [data_type],
            }
            types = vyper_types.get(str(ir.type_call), [ElementaryType("bool")])
            call_lvalue.set_type(types if len(types) > 1 else types[0])
        elif ir.node.compilation_unit.solc_version >= "0.5":
            call_lvalue.set_type([ElementaryType("bool"), ElementaryType("bytes")])
        else:
            call_lvalue.set_type(ElementaryType("bool"))
        new_ir.set_expression(ir.expression)
        new_ir.set_node(ir.node)
        return new_ir
    raise SlithIRError(f"Incorrect conversion to low level {ir}")


def can_be_solidity_func(ir: HighLevelCall) -> bool:
    return ir.destination.name == "abi" and ir.function_name in [
        "encode",
        "encodePacked",
        "encodeWithSelector",
        "encodeWithSignature",
        "encodeCall",
        "decode",
    ]


def _as_list(arg: CallArgument) -> list[CallArgument] | None:
    """
    Return arg if it is a list of arguments (inline array, or tuple of types for abi.decode)
    """
    if isinstance(arg, (Variable, SolidityVariable, Function, Contract, Enum, Structure, Type)):
        return None
    return arg


def _decode_type(decode_type: CallArgument) -> CallArgument:
    """
    Return the type of a value decoded by abi.decode, from the type argument of abi.decode
    """
    if isinstance(decode_type, (Structure, Enum, Contract)):
        return UserDefinedType(decode_type)
    return decode_type


def convert_to_solidity_func(
    ir: HighLevelCall,
) -> SolidityCall:
    """
    Must be called after can_be_solidity_func
    :param ir:
    :return:
    """
    call = SolidityFunction(f"abi.{ir.function_name}()")
    lvalue = ir.lvalue
    assert lvalue is None or isinstance(lvalue, LVALUE)
    new_ir = SolidityCall(call, ir.nbr_arguments, lvalue, ir.type_call)
    new_ir.arguments = ir.arguments
    new_ir.set_expression(ir.expression)
    new_ir.set_node(ir.node)
    if lvalue is None:
        return new_ir
    if len(call.return_type) == 1:
        lvalue.set_type(call.return_type[0])
    elif call == SolidityFunction("abi.decode()") and len(new_ir.arguments) == 2:
        decoded = _abi_decoded_type(new_ir.arguments[1], isinstance(lvalue, TupleVariable))
        if decoded is not None:
            lvalue.set_type(decoded)
    else:
        lvalue.set_type(list(call.return_type))
    return new_ir


def _abi_decoded_type(decode_types: CallArgument, into_tuple: bool) -> Type | list[Type] | None:
    """The type of abi.decode(data, decode_types), None if it cannot be resolved here"""
    type_list = _as_list(decode_types)
    if into_tuple and type_list is not None:
        types: list[Type] = []
        for arg_type in type_list:
            decode_type = _decode_type(arg_type)
            if not isinstance(decode_type, Type):
                # A type we cannot resolve here, such as a reference variable for L.S
                # See https://github.com/crytic/slither/issues/566
                return None
            types.append(decode_type)
        return types if types else None
    # abi.decode where the type to decode is a singleton
    # abi.decode(a, (uint))
    # If the variable is a referenceVariable, we are lost
    # See https://github.com/crytic/slither/issues/566 for potential solutions
    if isinstance(decode_types, ReferenceVariable):
        return None
    decode_type = _decode_type(decode_types)
    assert isinstance(decode_type, Type)
    return decode_type


def convert_to_push_expand_arr(
    ir: HighLevelCall, node: "Node", ret: list[Operation]
) -> TemporaryVariable:
    arr = ir.destination
    # Checked by Length / Index: push is called on an array variable
    assert isinstance(arr, Variable)

    length = ReferenceVariable(node)
    length.set_type(ElementaryType("uint256"))

    ir_length = Length(arr, length)
    ir_length.set_expression(ir.expression)
    ir_length.set_node(ir.node)
    length.points_to = arr
    ret.append(ir_length)

    length_val = TemporaryVariable(node)
    length_val.set_type(ElementaryType("uint256"))
    ir_get_length = Assignment(length_val, length, ElementaryType("uint256"))
    ir_get_length.set_expression(ir.expression)
    ir_get_length.set_node(ir.node)
    ret.append(ir_get_length)

    new_length_val = TemporaryVariable(node)
    ir_add_1 = Binary(
        new_length_val,
        length_val,
        Constant("1", ElementaryType("uint256")),
        BinaryType.ADDITION,
    )
    ir_add_1.set_expression(ir.expression)
    ir_add_1.set_node(ir.node)
    ret.append(ir_add_1)

    ir_assign_length = Assignment(length, new_length_val, ElementaryType("uint256"))
    ir_assign_length.set_expression(ir.expression)
    ir_assign_length.set_node(ir.node)
    ret.append(ir_assign_length)

    return length_val


def _array_element_type(array_type: ArrayType | ElementaryType) -> Type:
    """
    Return the type of the elements of an array or of bytes
    Note bytes is an ElementaryType not ArrayType and bytes1 should be returned
    since bytes is bytes1[] without padding between the elements
    """
    if isinstance(array_type, ElementaryType):
        return ElementaryType("bytes1")
    return array_type.type


def convert_to_push_set_val(
    ir: HighLevelCall,
    node: "Node",
    length_val: TemporaryVariable,
    ret: list[Operation],
) -> None:
    arr = ir.destination
    # Checked by Index: push is called on an array variable
    assert isinstance(arr, Variable)
    arr_type = arr.type
    # Checked by propagate_types: push is called on an array or bytes
    assert isinstance(arr_type, (ArrayType, ElementaryType))

    new_type = _array_element_type(arr_type)

    element_to_add = ReferenceVariable(node)
    element_to_add.set_type(new_type)
    ir_assign_element_to_add = Index(element_to_add, arr, length_val)
    ir_assign_element_to_add.set_expression(ir.expression)
    ir_assign_element_to_add.set_node(ir.node)
    ret.append(ir_assign_element_to_add)

    if len(ir.arguments) > 0:
        pushed_value = ir.arguments[0]
        pushed_values = _as_list(pushed_value)
        if pushed_values is not None:
            assign_value = TemporaryVariable(node)
            assign_value.set_type(element_to_add.type)
            ir_init_array = InitArray(pushed_values, assign_value)
            ir_init_array.set_expression(ir.expression)
            ir_init_array.set_node(ir.node)
            ret.append(ir_init_array)
        else:
            # Checked by Assignment
            assert isinstance(pushed_value, RVALUE | Function | TupleVariable)
            assign_value = pushed_value

        ir_assign_value = Assignment(element_to_add, assign_value, assign_value.type)
        ir_assign_value.set_expression(ir.expression)
        ir_assign_value.set_node(ir.node)
        ret.append(ir_assign_value)


def convert_to_push(ir: HighLevelCall, node: "Node") -> list[Operation]:
    """
    Convert a call to a series of operations to push a new value onto the array

    The function assume to receive a correct IR
    The checks must be done by the caller

    May necessitate to create an intermediate operation (InitArray)
    Necessitate to return the length (see push documentation)
    As a result, the function return may return a list
    """

    ret: list[Operation] = []

    _read_pushed_reference(ir, node, ret)
    length_val = convert_to_push_expand_arr(ir, node, ret)
    convert_to_push_set_val(ir, node, length_val, ret)

    return ret


def _may_read_pushed_array(pushed: ReferenceVariable, array: object) -> bool:
    """Whether the pushed reference is a length that may be the one of the pushed array.

    Only a Length points somewhere this early (Index and Member references point to their
    variable once find_references_origin runs), so a reference chain ending at an unresolved
    reference (``s.a.push(s.a.length)``) may be the pushed array, reached by another path.
    """
    origin = pushed.points_to
    if origin is None:
        return False
    while isinstance(origin, ReferenceVariable) and origin.points_to is not None:
        origin = origin.points_to
    return isinstance(origin, ReferenceVariable) or origin is array


def _read_pushed_reference(ir: HighLevelCall, node: "Node", ret: list[Operation]) -> None:
    """Read a pushed value that refers into the array itself before the array grows.

    A reference is read when it is used: ``arr.push(arr.length)`` must push the length from
    before the push.
    """
    if not ir.arguments:
        return
    pushed = ir.arguments[0]
    if not isinstance(pushed, ReferenceVariable) or not _may_read_pushed_array(
        pushed, ir.destination
    ):
        return
    value = TemporaryVariable(node)
    value.set_type(pushed.type)
    read = Assignment(value, pushed, pushed.type)
    read.set_expression(ir.expression)
    read.set_node(ir.node)
    ret.append(read)
    ir.arguments[0] = value


def convert_to_pop(ir: HighLevelCall, node: "Node") -> list[Operation]:
    """
    Convert pop operators
    Return a list of 6 operations
    """

    ret: list[Operation] = []

    arr = ir.destination
    # Checked by Length / Index: pop is called on an array variable
    assert isinstance(arr, Variable)
    arr_type = arr.type
    # Checked by propagate_types: pop is called on an array or bytes
    assert isinstance(arr_type, (ArrayType, ElementaryType))
    length = ReferenceVariable(node)
    length.set_type(ElementaryType("uint256"))

    ir_length = Length(arr, length)
    assert ir.expression
    ir_length.set_expression(ir.expression)
    ir_length.set_node(ir.node)
    length.points_to = arr
    ret.append(ir_length)

    val = TemporaryVariable(node)

    ir_sub_1 = Binary(val, length, Constant("1", ElementaryType("uint256")), BinaryType.SUBTRACTION)
    ir_sub_1.set_expression(ir.expression)
    ir_sub_1.set_node(ir.node)
    ret.append(ir_sub_1)

    element_to_delete = ReferenceVariable(node)
    ir_assign_element_to_delete = Index(element_to_delete, arr, val)
    element_to_delete.set_type(_array_element_type(arr_type))
    ir_assign_element_to_delete.set_expression(ir.expression)
    ir_assign_element_to_delete.set_node(ir.node)
    ret.append(ir_assign_element_to_delete)

    # Vyper's pop returns the removed element
    popped = ir.lvalue
    if node.compilation_unit.is_vyper and popped is not None:
        # The call result is a temporary (or tuple) variable created by the IR generation
        assert isinstance(popped, LVALUE)
        popped.set_type(element_to_delete.type)
        ir_popped = Assignment(popped, element_to_delete, element_to_delete.type)
        ir_popped.set_expression(ir.expression)
        ir_popped.set_node(ir.node)
        ret.append(ir_popped)

    if not node.compilation_unit.is_vyper:
        # solc clears the popped element; Vyper only decreases the length
        ir_delete = Delete(element_to_delete, element_to_delete)
        ir_delete.set_expression(ir.expression)
        ir_delete.set_node(ir.node)
        ret.append(ir_delete)

    length_to_assign = ReferenceVariable(node)
    length_to_assign.set_type(ElementaryType("uint256"))
    ir_length = Length(arr, length_to_assign)
    ir_length.set_expression(ir.expression)
    length_to_assign.points_to = arr
    ir_length.set_node(ir.node)
    ret.append(ir_length)

    ir_assign_length = Assignment(length_to_assign, val, ElementaryType("uint256"))
    ir_assign_length.set_expression(ir.expression)
    ir_assign_length.set_node(ir.node)
    ret.append(ir_assign_length)

    return ret


def look_for_library_or_top_level(
    ir: HighLevelCall,
    using_for: USING_FOR,
    t: USING_FOR_KEY,
) -> LibraryCall | InternalCall | None:
    """Convert ir to a call of a function attached to t with `using for`, if one matches"""
    for destination in using_for[t]:
        if isinstance(destination, FunctionTopLevel) and destination.name == ir.function_name:
            internalcall = _top_level_using_for_call(ir, destination)
            if internalcall is not None:
                return internalcall

        lib_contract = _library_of(destination)
        if lib_contract is not None:
            lib_call = _library_using_for_call(ir, lib_contract)
            if lib_call is not None:
                return lib_call
    return None


def _top_level_using_for_call(
    ir: HighLevelCall, destination: FunctionTopLevel
) -> InternalCall | None:
    arguments: list[CallArgument] = [ir.destination, *ir.arguments]
    if (
        len(destination.parameters) != len(arguments)
        or _find_function_from_parameter(arguments, [destination], True) is None
    ):
        return None
    lvalue = ir.lvalue
    assert lvalue is None or isinstance(lvalue, LVALUE)
    internalcall = InternalCall(destination, ir.nbr_arguments, lvalue, ir.type_call)
    internalcall.set_expression(ir.expression)
    internalcall.set_node(ir.node)
    internalcall.arguments = [ir.destination, *ir.arguments]
    if ir.names is not None:
        # The target was unknown when the arguments were attached, in call order
        internalcall.arguments = _named_in_declaration_order(
            internalcall.arguments, ir.names, destination
        )
    _set_return_type(internalcall, destination.return_type)
    return internalcall


def _library_of(destination: object) -> Contract | None:
    """The library of a `using for` target: a library function or a library type"""
    if isinstance(destination, FunctionContract) and destination.contract.is_library:
        return destination.contract
    if isinstance(destination, UserDefinedType) and isinstance(destination.type, Contract):
        return destination.type
    return None


def _library_using_for_call(ir: HighLevelCall, lib_contract: Contract) -> LibraryCall | None:
    lvalue = ir.lvalue
    assert lvalue is None or isinstance(lvalue, LVALUE)
    lib_call = LibraryCall(
        lib_contract,
        ir.function_name,
        ir.nbr_arguments,
        lvalue,
        ir.type_call,
        names=ir.names,
    )
    lib_call.set_expression(ir.expression)
    lib_call.set_node(ir.node)
    lib_call.call_gas = ir.call_gas
    lib_call.arguments = [ir.destination, *ir.arguments]
    new_ir = convert_type_library_call(lib_call, lib_contract)
    if new_ir is not None:
        new_ir.set_node(ir.node)
    return new_ir


def convert_to_library_or_top_level(
    ir: HighLevelCall, node: "Node", using_for: USING_FOR
) -> LibraryCall | InternalCall | None:
    destination = ir.destination
    # Only library calls have a contract as destination
    assert not isinstance(destination, Contract)
    t = destination.type
    if isinstance(t, Type) and _type_in_using_for(t, using_for):
        new_ir = look_for_library_or_top_level(ir, using_for, t)
        if new_ir:
            return new_ir

    if "*" in using_for:
        new_ir = look_for_library_or_top_level(ir, using_for, "*")
        if new_ir:
            return new_ir

    node_function = node.function
    if (
        isinstance(t, ElementaryType)
        and t.name == "address"
        and destination.name == "this"
        and isinstance(node_function, FunctionContract)
        and UserDefinedType(node_function.contract) in using_for
    ):
        new_ir = look_for_library_or_top_level(
            ir, using_for, UserDefinedType(node_function.contract)
        )
        if new_ir:
            return new_ir

    return None


def get_type(
    t: Type | list[Type] | Function | None,
) -> str:
    """
    Convert a type to a str
    If the instance is a Contract, return 'address' instead
    """
    if isinstance(t, UserDefinedType):
        if isinstance(t.type, Contract):
            return "address"
    return str(t)


def convert_type_library_call(ir: LibraryCall, lib_contract: Contract) -> LibraryCall | None:
    """Resolve the target of a library call and type its lvalue; None if there is no target"""
    func = _find_library_call_target(ir, lib_contract)
    if func is None:
        return None
    ir.function = func
    if isinstance(func, Function) and ir.names is not None:
        # The target was unknown when the arguments were attached, in call order
        ir.arguments = _named_in_declaration_order(ir.arguments, ir.names, func)
    # otherwise its a variable (getter)
    t = _value_type_of_function(func) if isinstance(func, Function) else func.type
    if t is not None and not (isinstance(t, list) and len(t) == 0):
        lvalue = ir.lvalue
        assert lvalue is not None
        lvalue.set_type(t)
    else:
        ir.lvalue = None
    return ir


def _named_in_declaration_order(
    arguments: list[CallArgument], names: list[str], function: Function
) -> list[CallArgument]:
    """The arguments of `f({b: x, a: y})` in the order of f's parameters; the object of
    `x.f({...})` (attached with `using for`) stays first."""
    bound = len(arguments) - len(names)
    declared: list[list[str | None]] = [[p.name for p in function.parameters[bound:]]]
    return arguments[:bound] + reorder_arguments(arguments[bound:], names, declared)


def _value_type_of_function(func: Function) -> Type | list[Type] | None:
    """The types a function returns, a single type not being a tuple"""
    return_type = func.return_type
    if return_type is not None and len(return_type) == 1:
        return return_type[0]
    return return_type


def _find_library_call_target(
    ir: LibraryCall, lib_contract: Contract
) -> Function | StateVariable | None:
    candidates = [
        f
        for f in lib_contract.functions
        if f.name == ir.function_name
        and not f.is_shadowed
        and len(f.parameters) == len(ir.arguments)
    ]
    if len(candidates) == 1:
        return candidates[0]
    # We can discard if there are arguments here because libraries only support constant variables
    # And constant variables cannot have non-value type
    # i.e. "uint[2] constant arr = [1,2];" is not possible in Solidity
    # If this were to change, the following condition might be broken
    if not ir.arguments:
        # TODO: handle collision with multiple state variables/functions
        variable = lib_contract.get_state_variable_from_name(str(ir.function_name))
        if variable is not None:
            return variable
    if candidates:
        func = _find_function_from_parameter(ir.arguments, candidates, False)
        if func is not None:
            return func
    # In case of multiple binding to the same type
    # TODO: this part might not be needed with _find_function_from_parameter
    # specific lookup when the compiler does implicit conversion
    # for example
    # myFunc(uint)
    # can be called with an uint8
    return next(
        (
            function
            for function in lib_contract.functions
            if function.name == ir.function_name and len(function.parameters) == len(ir.arguments)
        ),
        None,
    )


def _convert_to_structure_to_list(return_type: Type) -> list[Type]:
    """
    Convert structure elements types to a list of types
    Recursive function

    :param return_type:
    :return:
    """
    if isinstance(return_type, UserDefinedType) and isinstance(return_type.type, Structure):
        ret: list[Type] = []
        for v in return_type.type.elems_ordered:
            elem_type = v.type
            # The members of a structure have a type
            assert isinstance(elem_type, Type)
            ret += _convert_to_structure_to_list(elem_type)
        return ret
    # Mapping and arrays are not included in external call
    #
    # contract A{
    #
    #     struct St{
    #         uint a;
    #         uint b;
    #         mapping(uint => uint) map;
    #         uint[] array;
    #     }
    #
    #     mapping (uint => St) public st;
    #
    # }
    #
    # contract B{
    #
    #     function f(A a) public{
    #         (uint a, uint b) = a.st(0);
    #     }
    # }
    if isinstance(return_type, (MappingType, ArrayType)):
        return []

    assert isinstance(return_type, (ElementaryType, UserDefinedType, TypeAlias))
    return [return_type]


def convert_type_of_high_and_internal_level_call(
    ir: HighLevelCall | InternalCall, contract: Contract | None
) -> Operation | None:
    """
    Convert the IR type based on heuristic

    Args:
        ir: target
        contract: optional contract. This should be the target of the IR. It will be used to look up potential functions

    Returns:
        Potential new IR
    """
    func: Function | StateVariable | None
    # The arguments of a call without target were attached in call order
    in_call_order = ir.function is None and ir.names is not None
    if isinstance(ir, InternalCall):
        func = _find_internal_call_target(ir, contract)
    else:
        assert contract
        func = _find_high_level_call_target(ir, contract)
        # low level lookup needs to be done as last step
        if func is None and can_be_low_level(ir):
            return convert_to_low_level(ir)
        if func is None and can_be_solidity_func(ir):
            return convert_to_solidity_func(ir)
    if func is None:
        to_log = f"Function not found {ir.function_name}"
        logger.error(to_log)
        # The caller reports the function as impossible to convert, as it always did
        raise AttributeError(to_log)
    if isinstance(ir, InternalCall):
        assert isinstance(func, Function), "internal calls only target functions"
        ir.function = func
    else:
        ir.function = func
    if in_call_order and isinstance(func, Function):
        assert ir.names is not None
        ir.arguments = _named_in_declaration_order(ir.arguments, ir.names, func)
    _type_call_result(ir, _value_type_of_target(func))
    return None


def _find_internal_call_target(ir: InternalCall, contract: Contract | None) -> Function | None:
    # An internal call always targets a function: a state variable is never called
    # internally (function-typed variables are InternalDynamicCall)
    if contract is None:
        raise SlithIRError(f"Function not found {ir.function_name}: no contract to look it up")
    candidates = [
        f
        for f in contract.functions
        if f.name == ir.function_name
        and f.contract_declarer.name == ir.contract_name
        and len(f.parameters) == len(ir.arguments)
    ]
    return _find_function_from_parameter(ir.arguments, candidates, False)


def _is_member_callable(function: Function, contract: Contract) -> bool:
    """Whether `contract.function(...)` can reach function: the external interface of a
    contract, or the non-private functions of a library (internal ones are inlined)"""
    if contract.is_library:
        return function.visibility != "private"
    return function.visibility in ("public", "external")


def _find_high_level_call_target(
    ir: HighLevelCall, contract: Contract
) -> Function | StateVariable | None:
    candidates = [
        f
        for f in contract.functions
        if f.name == ir.function_name
        and not f.is_shadowed
        and len(f.parameters) == len(ir.arguments)
        and _is_member_callable(f, contract)
    ]
    if len(candidates) == 1:
        return candidates[0]
    # TODO: handle collision with multiple state variables/functions
    func = contract.get_state_variable_from_name(str(ir.function_name))
    if func is None and candidates:
        return _find_function_from_parameter(ir.arguments, candidates, False)
    return func


def _value_type_of_target(
    func: Function | StateVariable,
) -> Type | list[Type] | Function | None:
    """The type of the value returned by a call to a function or to a getter"""
    if isinstance(func, Function):
        return _value_type_of_function(func)
    # otherwise its a variable (getter)
    # If its a mapping or a array
    # we iterate until we find the final type
    # mapping and array can be mixed together
    # ex:
    #    mapping ( uint => mapping ( uint => uint)) my_var
    #    mapping(uint => uint)[] test;p
    value_type = func.type
    while isinstance(value_type, (MappingType, ArrayType)):
        if isinstance(value_type, MappingType):
            value_type = value_type.type_to
        else:
            value_type = value_type.type
    return value_type


def _type_call_result(
    ir: HighLevelCall | InternalCall, return_type: Type | list[Type] | Function | None
) -> None:
    lvalue = ir.lvalue
    if return_type is None or (isinstance(return_type, list) and len(return_type) == 0):
        ir.lvalue = None
        return
    # If the return type is a structure, but the lvalue is a tuple
    # We convert the type of the structure to a list of element
    # TODO: explore to replace all tuple variables by structures
    if (
        isinstance(lvalue, TupleVariable)
        and isinstance(return_type, UserDefinedType)
        and isinstance(return_type.type, Structure)
    ):
        return_type = _convert_to_structure_to_list(return_type)
    assert lvalue is not None
    lvalue.set_type(return_type)


# endregion
###################################################################################
###################################################################################
# region Points to operation
###################################################################################
###################################################################################


def find_references_origin(irs: list[Operation]) -> None:
    """
    Make lvalue of each Index, Member operation
    points to the left variable
    """
    for ir in irs:
        if isinstance(ir, (Index, Member)):
            lvalue = ir.lvalue
            # Index and Member always write into a reference
            assert isinstance(lvalue, ReferenceVariable)
            lvalue.points_to = ir.variable_left


# endregion
###################################################################################
###################################################################################
# region Operation filtering
###################################################################################
###################################################################################


def remove_unused(result: list[Operation]) -> list[Operation]:
    """Remove the member accesses whose value is not used, and type(X) of elementary types"""
    removed = True

    if not result:
        return result

    # dont remove the last elem, as it may be used by RETURN
    last_elem = result[-1]

    while removed:
        to_keep = _used_names(result)
        to_remove = [ins for ins in result if _is_unused(ins, to_keep, last_elem)]
        removed = any(isinstance(ins, Member) for ins in to_remove)
        result = [i for i in result if i not in to_remove]
    return result


def _used_names(result: list[Operation]) -> list[str]:
    # keep variables that are read
    # and reference that are written
    to_keep: list[str] = []
    for ins in result:
        to_keep += [str(x) for x in ins.read]
        if isinstance(ins, OperationWithLValue) and not isinstance(ins, (Index, Member)):
            if isinstance(ins.lvalue, ReferenceVariable):
                to_keep += [str(ins.lvalue)]
    return to_keep


def _is_unused(ins: Operation, to_keep: list[str], last_elem: Operation) -> bool:
    if isinstance(ins, Member):
        return _member_lvalue(ins).name not in to_keep and ins != last_elem
    # Remove type(X) if X is an elementary type
    # This assume that type(X) is only used with min/max
    # If Solidity introduces other operation, we might remove this removal
    return (
        isinstance(ins, SolidityCall)
        and ins.function == SolidityFunction("type()")
        and isinstance(ins.arguments[0], ElementaryType)
    )


# endregion
###################################################################################
###################################################################################
# region Constant type conversion
###################################################################################
###################################################################################


def _is_shift_amount_or_exponent(ir: Operation, operand: object) -> bool:
    return (
        isinstance(ir, Binary)
        and operand is ir.variable_right
        and BinaryType.keeps_left_type(ir.type)
    )


def convert_constant_types(irs: list[Operation]) -> None:
    """
    late conversion of uint -> type for constant (Literal)
    :param irs:
    :return:
    """
    # TODO: implement instances lookup for events, NewContract
    was_changed = True
    while was_changed:
        was_changed = False
        for ir in irs:
            if _retype_constants(ir):
                was_changed = True


def _retype_constants(ir: Operation) -> bool:
    """Give the literals used as int values an int type. Return True if a type changed"""
    if isinstance(ir, (Assignment, Binary)):
        return _retype_operands(ir)
    if isinstance(ir, (HighLevelCall, InternalCall)):
        return _retype_call_arguments(ir)
    if isinstance(ir, NewStructure):
        field_types = [elem.type for elem in ir.structure.elems_ordered]
        return _retype_arguments(ir.arguments, field_types)
    if isinstance(ir, InitArray):
        return _retype_init_array(ir)
    return False


def _retype_to_int(value: object, int_type: str) -> bool:
    """Give a literal of a non-int elementary type the type int_type"""
    if not isinstance(value, Constant):
        return False
    value_type = value.type
    if not isinstance(value_type, ElementaryType) or value_type.type in ElementaryTypeInt:
        return False
    value.set_type(ElementaryType(int_type))
    return True


def _retype_operands(ir: Assignment | Binary) -> bool:
    lvalue = ir.lvalue
    lvalue_type = lvalue.type if lvalue is not None else None
    if not isinstance(lvalue_type, ElementaryType) or lvalue_type.type not in ElementaryTypeInt:
        return False
    changed = False
    for r in ir.read:
        # A shift amount or an exponent is unsigned, whatever the type of the operation
        if not _is_shift_amount_or_exponent(ir, r) and _retype_to_int(r, lvalue_type.type):
            changed = True
    return changed


def _retype_call_arguments(ir: HighLevelCall | InternalCall) -> bool:
    func = ir.function
    types: list[Type] | list[Type | list[Type] | Function | None]
    if isinstance(func, StateVariable):
        types = export_nested_types_from_variable(func)
    elif isinstance(func, Function):
        types = [p.type for p in func.parameters]
    else:
        # The target of the call was not resolved
        return False
    assert len(types) == len(ir.arguments)
    return _retype_arguments(ir.arguments, types)


def _retype_arguments(arguments: Sequence[CallArgument], types: Sequence[object]) -> bool:
    """Retype the literal arguments passed as int parameters (variables keep their type)"""
    changed = False
    # Before solc 0.5, a structure constructor omits the mapping fields
    for arg, t in zip(arguments, types, strict=False):
        if isinstance(t, ElementaryType) and t.type in ElementaryTypeInt:
            if _retype_to_int(arg, t.type):
                changed = True
    return changed


def _retype_init_array(ir: InitArray) -> bool:
    lvalue = ir.lvalue
    lvalue_type = lvalue.type if lvalue is not None else None
    if not isinstance(lvalue_type, ArrayType) or not isinstance(lvalue_type.type, ElementaryType):
        return False
    elem_type = lvalue_type.type
    if elem_type.type not in ElementaryTypeInt:
        return False
    changed = False
    for r in ir.read:
        if not isinstance(r, Constant):
            continue
        r_type = r.type
        if (
            isinstance(r_type, ArrayType)
            and isinstance(r_type.type, ElementaryType)
            and r_type.type.type not in ElementaryTypeInt
        ):
            r.set_type(ElementaryType(elem_type.type))
            changed = True
    return changed


# endregion
###################################################################################
###################################################################################
# region Delete handling
###################################################################################
###################################################################################


def convert_delete(irs: list[Operation]) -> None:
    """
    Convert the lvalue of the Delete to point to the variable removed
    This can only be done after find_references_origin is called
    :param irs:
    :return:
    """
    for ir in irs:
        if isinstance(ir, Delete):
            lvalue = ir.lvalue
            # A temporary is defined once: `delete bytes(s)[i]` writes through the reference,
            # like `bytes(s)[i] = 0`
            if isinstance(lvalue, ReferenceVariable) and not isinstance(
                lvalue.points_to, TemporaryVariable
            ):
                ir.lvalue = lvalue.points_to


# endregion
###################################################################################
###################################################################################
# region Source Mapping
###################################################################################
###################################################################################


def _find_source_mapping_references(irs: list[Operation]) -> None:
    for ir in irs:
        expression = ir.expression
        if expression is None or expression.source_mapping is None:
            continue
        if isinstance(ir, NewContract):
            ir.contract_created.references.append(expression.source_mapping)

        if isinstance(ir, HighLevelCall):
            function = ir.function
            # None if the target of the call was not resolved
            if function is not None:
                function.references.append(expression.source_mapping)


# endregion
###################################################################################
###################################################################################
# region Heuristics selection
###################################################################################
###################################################################################


def _replaced(value: object, old: Variable, new: Variable) -> object:
    if value is old:
        return new
    if isinstance(value, list):
        return [_replaced(item, old, new) for item in value]
    return value


def _contains(value: object, old: Variable) -> bool:
    if isinstance(value, list):
        return any(_contains(item, old) for item in value)
    return value is old


def _replace_in_operation(ir: Operation, old: Variable, new: Variable) -> None:
    """Replace every use of old by new in the operands of ir."""
    for name, value in list(vars(ir).items()):
        if name not in ("_node", "_expression") and _contains(value, old):
            setattr(ir, name, _replaced(value, old, new))


def convert_value_references(irs: list[Operation], node: "Node") -> None:
    """
    Turn the references that hold plain values into temporaries.

    A member access creates a reference, but some members are values computed by the operation
    replacing the access (c.f.selector, a.balance, type(C).creationCode...): such a reference
    is defined by an assignment or a call instead of an Index/Member/Length, and points nowhere.
    """
    located: set[ReferenceVariable] = set()
    for idx, ir in enumerate(irs):
        lvalue = ir.lvalue if isinstance(ir, OperationWithLValue) else None
        if not isinstance(lvalue, ReferenceVariable):
            continue
        if isinstance(ir, (Index, Member, Length)):
            located.add(lvalue)
            continue
        if lvalue in located or not isinstance(ir, (Assignment, SolidityCall)):
            continue
        temporary = TemporaryVariable(node)
        lvalue_type = lvalue.type
        # A call to balance(address) & co. returns a one element list of types
        single = lvalue_type[0] if isinstance(lvalue_type, list) and len(lvalue_type) == 1 else None
        if isinstance(single, Type):
            temporary.set_type(single)
        else:
            temporary.set_type(lvalue_type)
        for later in irs[idx:]:
            _replace_in_operation(later, lvalue, temporary)


def convert_require_errors(irs: list[Operation]) -> list[Operation]:
    """
    `require(c, E(x))` evaluates E(x) to an error value and reverts with it only if c is false:
    the call building E(x) is a SolidityCustomError, not a SolidityCustomRevert
    """
    error_arguments = {
        id(ir.arguments[1])
        for ir in irs
        if isinstance(ir, SolidityCall) and ir.function.name == "require(bool,error)"
    }
    return [
        _as_error_value(ir)
        if isinstance(ir, SolidityCall) and id(ir.lvalue) in error_arguments
        else ir
        for ir in irs
    ]


def _as_error_value(ir: SolidityCall) -> SolidityCall:
    function = ir.function
    lvalue = ir.lvalue
    if not isinstance(function, SolidityCustomRevert) or not isinstance(lvalue, TemporaryVariable):
        return ir
    error = SolidityCall(
        SolidityCustomError(function.custom_error), ir.nbr_arguments, lvalue, ir.type_call
    )
    error.arguments = ir.arguments
    error.set_expression(ir.expression)
    error.set_node(ir.node)
    lvalue.set_type(ElementaryType("bytes"))
    return error


def apply_ir_heuristics(irs: list[Operation], node: "Node", is_solidity: bool) -> list[Operation]:
    """
    Apply a set of heuristic to improve slithIR
    """

    irs = integrate_value_gas(irs)

    irs = propagate_type_and_convert_call(irs, node)
    irs = convert_require_errors(irs)
    irs = remove_unused(irs)
    convert_value_references(irs, node)
    find_references_origin(irs)

    # These are heuristics that are only applied to Solidity
    if is_solidity:
        convert_constant_types(irs)
        convert_delete(irs)

    _find_source_mapping_references(irs)

    return irs
