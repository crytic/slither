import logging
from pathlib import Path
from collections.abc import Container, Sequence
from typing import Any, TYPE_CHECKING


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
from slither.core.declarations.solidity_import_placeholder import (
    SolidityImportPlaceHolder,
)
from slither.core.declarations.solidity_variables import SolidityCustomRevert
from slither.core.expressions import Identifier, Literal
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
from slither.core.solidity_types.type_alias import TypeAliasTopLevel, TypeAlias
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
from slither.utils.using_for import USING_FOR, USING_FOR_KEY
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

    type_args = [get_type(arg.type)]

    arg_type = arg.type
    if isinstance(arg_type, ElementaryType) and arg_type.type in ElementaryTypeInt + Uint + Byte + [
        "string"
    ]:
        value: bool | int | str | None
        if isinstance(arg, Constant):
            value = arg.value
            can_be_uint = True
            can_be_int = True
        else:
            value = MaxValues[arg_type.type]
            can_be_uint = False
            can_be_int = False
            if arg_type.type in ElementaryTypeInt:
                can_be_int = True
            elif arg_type.type in Uint:
                can_be_uint = True

        if arg_type.type in ElementaryTypeInt + Uint:
            # Integer constants and integer max values are int
            assert isinstance(value, int)
            type_args = _fits_under_integer(value, can_be_int, can_be_uint)
        elif value is None and arg_type.type in ["bytes", "string"]:
            type_args = ["bytes", "string"]
        else:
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

    calls = []

    while was_changed:
        # We loop until we do not find any call to value or gas
        was_changed = False

        # Find all the assignments
        assigments: dict[str | None, OperationWithLValue] = {}
        for i in result:
            if isinstance(i, OperationWithLValue) and i.lvalue:
                assigments[i.lvalue.name] = i
            if isinstance(i, TmpCall):
                if isinstance(i.called, Variable) and i.called.name in assigments:
                    ins_ori = assigments[i.called.name]
                    i.set_ori(ins_ori)

        to_remove = []
        variable_to_replace = {}

        # Replace call to value, gas to an argument of the real call
        for idx, ins in enumerate(result):
            # value can be shadowed, so we check that the prev ins
            # is an Argument
            if idx == 0:
                continue
            prev_ins = result[idx - 1]
            if not isinstance(prev_ins, Argument):
                continue
            if is_value(ins):
                argument_type = ArgumentType.VALUE
            elif is_gas(ins):
                argument_type = ArgumentType.GAS
            else:
                continue
            # Types checked by is_value / is_gas
            assert isinstance(ins, TmpCall)
            ori = ins.ori
            call_lvalue = ins.lvalue
            assert isinstance(ori, Member) and call_lvalue is not None
            was_changed = True
            prev_ins.set_type(argument_type)
            prev_ins.call_id = ori.variable_left.name
            calls.append(ori.variable_left)
            to_remove.append(ins)
            variable_to_replace[call_lvalue.name] = ori.variable_left

        # Remove the call to value/gas instruction
        result = [i for i in result if i not in to_remove]

        # update the real call
        for ins in result:
            if isinstance(ins, TmpCall):
                # use of while if there redirections
                while ins.called.name in variable_to_replace:
                    was_changed = True
                    ins.call_id = variable_to_replace[ins.called.name].name
                    calls.append(ins.called)
                    ins.called = variable_to_replace[ins.called.name]
            if isinstance(ins, Argument):
                while ins.call_id in variable_to_replace:
                    was_changed = True
                    ins.call_id = variable_to_replace[ins.call_id].name

    calls = list({str(c) for c in calls})
    idx = 0
    calls_d = {}
    for call in calls:
        calls_d[str(call)] = idx
        idx = idx + 1

    return result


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

    assert isinstance(ins, (EventCall, NewContract))
    return None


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
    calls_value: dict[str | None, CallArgument] = {}
    calls_gas: dict[str | None, CallArgument] = {}

    call_data: list[CallArgument] = []

    idx = 0
    # use of while len() as result can be modified during the iteration
    while idx < len(result):
        ins = result[idx]

        if isinstance(ins, TmpCall):
            # If the node.function is a FunctionTopLevel, then it does not have a contract
            contract = (
                node.function.contract if isinstance(node.function, FunctionContract) else None
            )
            new_ins = extract_tmp_call(ins, contract)
            if new_ins:
                new_ins.set_node(ins.node)
                ins = new_ins
                result[idx] = ins

        # If there's two consecutive type conversions, keep only the last
        # ARG_CALL x                             call_data = [x]
        # TMP_4 = CONVERT x to Fix               call_data = []
        # TMP_5 = CONVERT TMP_4 to uint192       call_data = [TMP_5]
        if isinstance(ins, TypeConversion):
            converted = ins.variable
            if isinstance(converted, (Variable, SolidityVariable)) and converted in call_data:
                call_data.remove(converted)

        if isinstance(ins, Argument):
            # In case of duplicate arguments we overwrite the value
            # This can happen because of addr.call.value(1).value(2)
            if ins.get_type() in [ArgumentType.GAS]:
                calls_gas[ins.call_id] = ins.argument
            elif ins.get_type() in [ArgumentType.VALUE]:
                calls_value[ins.call_id] = ins.argument
            else:
                assert ins.get_type() == ArgumentType.CALL
                call_data.append(ins.argument)

        if isinstance(ins, (HighLevelCall, NewContract, InternalDynamicCall)):
            if ins.call_id in calls_value:
                call_value = calls_value[ins.call_id]
                # value(x) is called with a variable
                assert isinstance(call_value, (Variable, SolidityVariable))
                ins.call_value = call_value
            if ins.call_id in calls_gas and isinstance(ins, (HighLevelCall, InternalDynamicCall)):
                call_gas = calls_gas[ins.call_id]
                # gas(x) is called with a variable
                assert isinstance(call_gas, (Variable, SolidityVariable))
                ins.call_gas = call_gas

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
                ),
            )
            decl_param_names = get_declared_param_names(ins)
            if decl_param_names is not None:
                call_data = reorder_arguments(call_data, ins.names, decl_param_names)

        if isinstance(ins, (Call, NewContract, NewStructure)):
            # We might have stored some arguments for libraries
            if ins.arguments:
                call_data = ins.arguments + call_data
            ins.arguments = call_data
            call_data = []

        if is_temporary(ins):
            del result[idx]
            continue

        propagated = propagate_types(ins, node)
        if isinstance(propagated, Operation):
            propagated.set_node(ins.node)
            result[idx] = propagated
        elif propagated is not None and len(propagated) > 0:
            for new_ins_ in propagated:
                new_ins_.set_node(ins.node)
            result[idx : idx + 1] = propagated
            _forward_push_value(ins, propagated, result[idx + len(propagated) :])
            idx = idx + len(propagated) - 1
        idx = idx + 1
    return result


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


def _bytecode_constant(bytecode: str | None) -> Constant:
    """The bytes of a contract's code, given in hex by the compiler."""
    bytecode = bytecode or ""
    return Constant("0x" + bytecode, ElementaryType("bytes"), original_value=f'hex"{bytecode}"')


def _convert_type_contract(ir: Member) -> Assignment:
    variable_left = ir.variable_left
    assert isinstance(variable_left, TemporaryVariable)
    assert isinstance(variable_left.type, TypeInformation)
    contract = variable_left.type.type
    lvalue = _member_lvalue(ir)

    scope = ir.node.file_scope

    if ir.variable_right == "creationCode":
        bytecode = scope.bytecode_init(
            ir.node.compilation_unit.crytic_compile_compilation_unit, contract.name
        )
        assignment = Assignment(lvalue, _bytecode_constant(bytecode), ElementaryType("bytes"))
        assignment.set_expression(ir.expression)
        assignment.set_node(ir.node)
        lvalue.set_type(ElementaryType("bytes"))
        return assignment
    if ir.variable_right == "runtimeCode":
        bytecode = scope.bytecode_runtime(
            ir.node.compilation_unit.crytic_compile_compilation_unit, contract.name
        )
        assignment = Assignment(lvalue, _bytecode_constant(bytecode), ElementaryType("bytes"))
        assignment.set_expression(ir.expression)
        assignment.set_node(ir.node)
        lvalue.set_type(ElementaryType("bytes"))
        return assignment
    if ir.variable_right == "interfaceId":
        if not isinstance(contract, Contract):
            raise SlithIRError(f"type({contract.name}).interfaceId requires a contract")
        entry_points = contract.functions_entry_points
        interfaceId = 0
        for entry_point in entry_points:
            interfaceId = interfaceId ^ get_function_id(entry_point.full_name)
        assignment = Assignment(
            lvalue,
            Constant(str(interfaceId), constant_type=ElementaryType("bytes4")),
            ElementaryType("bytes4"),
        )
        assignment.set_expression(ir.expression)
        assignment.set_node(ir.node)
        lvalue.set_type(ElementaryType("bytes4"))
        return assignment

    if ir.variable_right == "name":
        assignment = Assignment(lvalue, Constant(contract.name), ElementaryType("string"))
        assignment.set_expression(ir.expression)
        assignment.set_node(ir.node)
        lvalue.set_type(ElementaryType("string"))
        return assignment

    raise SlithIRError(f"type({contract.name}).{ir.variable_right} is unknown")


def _member_lvalue(ir: Member) -> ReferenceVariable:
    """Return the lvalue of a Member, which is always a reference (checked by Member)"""
    lvalue = ir.lvalue
    assert isinstance(lvalue, ReferenceVariable)
    return lvalue


def propagate_types(ir: Operation, node: "Node") -> Operation | list[Operation] | None:
    # propagate the type
    node_function = node.function

    using_for: USING_FOR = {}
    if isinstance(node_function, FunctionContract):
        using_for = node_function.contract.using_for_complete
    elif isinstance(node_function, FunctionTopLevel):
        using_for = node_function.using_for_complete

    lvalue = ir.lvalue if isinstance(ir, OperationWithLValue) else None
    if lvalue is not None:
        if (
            isinstance(ir, Binary)
            and isinstance(ir.variable_left, Constant)
            and not BinaryType.return_bool(ir.type)
        ):
            # The other operand (e.g. the reference of `-a[0]`) is only typed now
            operand = binary_type_operand(ir.variable_left, ir.variable_right, ir.type)
            lvalue.set_type(operand.type)
        lvalue_type = lvalue.type
        # Force assignment in case of missing previous correct type
        if lvalue_type is None or (isinstance(lvalue_type, list) and len(lvalue_type) == 0):
            if isinstance(ir, Assignment):
                lvalue.set_type(ir.rvalue.type)
            elif isinstance(ir, Binary):
                if BinaryType.return_bool(ir.type):
                    lvalue.set_type(ElementaryType("bool"))
                else:
                    operand = binary_type_operand(ir.variable_left, ir.variable_right, ir.type)
                    lvalue.set_type(operand.type)
            elif isinstance(ir, Delete):
                # nothing to propagate
                pass
            elif isinstance(ir, LibraryCall):
                lib_contract = ir.destination
                # The destination of a library call is always the library (see LibraryCall)
                assert isinstance(lib_contract, Contract)
                return convert_type_library_call(ir, lib_contract)
            elif isinstance(ir, HighLevelCall):
                destination = ir.destination
                # Only library calls (handled above) have a contract as destination
                assert not isinstance(destination, Contract)
                t = destination.type
                # Temporary operation (they are removed later)
                if t is None:
                    return None

                if isinstance(t, ElementaryType) and t.name == "address":
                    if can_be_solidity_func(ir):
                        return convert_to_solidity_func(ir)

                # convert library or top level function
                if _type_in_using_for(t, using_for) or "*" in using_for:
                    new_ir = convert_to_library_or_top_level(ir, node, using_for)
                    if new_ir:
                        return new_ir

                # convert library function when used with "this"
                if (
                    isinstance(t, ElementaryType)
                    and t.name == "address"
                    and destination.name == "this"
                    and isinstance(node_function, FunctionContract)
                    and UserDefinedType(node_function.contract) in using_for
                ):
                    new_ir = convert_to_library_or_top_level(ir, node, using_for)
                    if new_ir:
                        return new_ir

                if isinstance(t, UserDefinedType):
                    # UserdefinedType
                    t_type = t.type
                    if isinstance(t_type, Contract):
                        # the target contract of the IR is the t_type (the destination of the call)
                        return convert_type_of_high_and_internal_level_call(ir, t_type)

                # Convert HighLevelCall to LowLevelCall
                if (isinstance(t, ElementaryType) and t.name == "address") or (
                    isinstance(t, TypeAlias) and t.underlying_type.name == "address"
                ):
                    if destination.name == "this":
                        # Cannot be a top level function with this.
                        assert isinstance(node_function, FunctionContract)
                        # the target contract is the contract itself
                        return convert_type_of_high_and_internal_level_call(
                            ir, node_function.contract
                        )
                    if can_be_low_level(ir):
                        return convert_to_low_level(ir)

                # Convert push operations
                # May need to insert a new operation
                # Which leads to return a list of operation
                if isinstance(t, ArrayType) or (
                    isinstance(t, ElementaryType) and t.type == "bytes"
                ):
                    # Solidity uses push
                    # Vyper uses append
                    if ir.function_name in ["push", "append"] and len(ir.arguments) <= 1:
                        return convert_to_push(ir, node)
                    if ir.function_name == "pop" and len(ir.arguments) == 0:
                        return convert_to_pop(ir, node)

            elif isinstance(ir, Index):
                left_type = ir.variable_left.type
                if isinstance(left_type, MappingType):
                    lvalue.set_type(left_type.type_to)
                elif isinstance(left_type, ArrayType):
                    lvalue.set_type(left_type.type)

            elif isinstance(ir, InitArray):
                length = len(ir.init_values)
                first_value = ir.init_values[0]
                assert isinstance(first_value, (Variable, SolidityVariable))
                t = first_value.type
                # ArrayType requires a Type
                assert isinstance(t, Type)
                lvalue.set_type(ArrayType(t, length))
            elif isinstance(ir, InternalCall):
                # if its not a tuple, return a singleton
                function = ir.function
                if function is None:
                    func = node.function
                    function_contract = (
                        func.contract if isinstance(func, FunctionContract) else None
                    )
                    # the target contract might be None if its a top level function
                    convert_type_of_high_and_internal_level_call(ir, function_contract)
                    function = ir.function
                    if function is None:
                        raise SlithIRError(f"Function not found {ir.function_name}")
                return_type = function.return_type
                if return_type is not None and len(return_type) > 0:
                    if len(return_type) == 1:
                        lvalue.set_type(return_type[0])
                    elif len(return_type) > 1:
                        lvalue.set_type(return_type)
                else:
                    ir.lvalue = None
            elif isinstance(ir, InternalDynamicCall):
                # if its not a tuple, return a singleton
                return_type = ir.function_type.return_type
                if return_type:
                    if len(return_type) == 1:
                        lvalue.set_type(return_type[0])
                    else:
                        lvalue.set_type(return_type)
                else:
                    ir.lvalue = None
            elif isinstance(ir, LowLevelCall):
                # Call are not yet converted
                # This should not happen
                assert False
            elif isinstance(ir, Member):
                return _propagate_types_member(ir, _member_lvalue(ir))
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
            elif isinstance(ir, SolidityCall):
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
            elif isinstance(ir, TypeConversion):
                lvalue.set_type(ir.type)
            elif isinstance(ir, Unary):
                lvalue.set_type(ir.rvalue.type)
            elif isinstance(ir, Unpack):
                tuple_type = ir.tuple.type
                # The type of a tuple is the list of the types of its elements
                assert tuple_type is not None and not isinstance(tuple_type, (Type, Function))
                lvalue.set_type(tuple_type[ir.index])
            elif isinstance(
                ir,
                (
                    Argument,
                    TmpCall,
                    TmpNewArray,
                    TmpNewContract,
                    TmpNewStructure,
                    TmpNewElementaryType,
                ),
            ):
                # temporary operation; they will be removed
                pass
            else:
                raise SlithIRError(f"Not handling {type(ir)} during type propagation")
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
    # TODO we should convert the reference to a temporary if the member is a length or a balance
    if (
        ir.variable_right == "length"
        and isinstance(left, (Variable, SolidityVariable))
        and isinstance(left_type, (ElementaryType, ArrayType))
    ):
        new_length = Length(left, lvalue)
        assert ir.expression
        new_length.set_expression(ir.expression)
        lvalue.points_to = left
        new_length.set_node(ir.node)
        return new_length
    # This only happen for .balance/code/codehash access on a variable for which we dont know at
    # early parsing time the type
    # Like
    # function return_addr() internal returns(addresss)
    #
    # return_addr().balance
    # Here slithIR will incorrectly create a REF variable instead of a Temp variable
    # However this pattern does not appear so often
    if (
        ir.variable_right.name in ["balance", "code", "codehash"]
        and isinstance(left, (Variable, SolidityVariable))
        and isinstance(left_type, ElementaryType)
    ):
        name = ir.variable_right.name + "(address)"
        sol_func = SolidityFunction(name)
        s = SolidityCall(
            sol_func,
            1,
            lvalue,
            sol_func.return_type,
        )
        s.arguments.append(left)
        s.set_expression(ir.expression)
        lvalue.set_type(list(sol_func.return_type))
        s.set_node(ir.node)
        return s
    if (
        ir.variable_right == "codesize"
        and isinstance(left, (Variable, SolidityVariable))
        and isinstance(left_type, ElementaryType)
    ):
        b = CodeSize(left, lvalue)
        b.set_expression(ir.expression)
        b.set_node(ir.node)
        return b
    if ir.variable_right == "selector" and isinstance(left, (CustomError)):
        assignment = Assignment(
            lvalue,
            Constant(
                str(get_function_id(left.solidity_signature)),
                ElementaryType("bytes4"),
            ),
            ElementaryType("bytes4"),
        )
        assignment.set_expression(ir.expression)
        assignment.set_node(ir.node)
        lvalue.set_type(ElementaryType("bytes4"))
        return assignment
    if ir.variable_right == "selector" and isinstance(left, (Event)):
        # the event selector returns a bytes32, which is different from the error/function selector
        # which returns a bytes4
        assignment = Assignment(
            lvalue,
            Constant(
                str(get_event_id(left.full_name)),
                ElementaryType("bytes32"),
            ),
            ElementaryType("bytes32"),
        )
        assignment.set_expression(ir.expression)
        assignment.set_node(ir.node)
        lvalue.set_type(ElementaryType("bytes32"))
        return assignment
    if ir.variable_right == "selector" and (isinstance(left_type, (Function))):
        assignment = Assignment(
            lvalue,
            Constant(
                str(get_function_id(left_type.full_name)),
                ElementaryType("bytes4"),
            ),
            ElementaryType("bytes4"),
        )
        assignment.set_expression(ir.expression)
        assignment.set_node(ir.node)
        lvalue.set_type(ElementaryType("bytes4"))
        return assignment
    if isinstance(left, TemporaryVariable) and isinstance(left_type, TypeInformation):
        return _convert_type_contract(ir)
    t: Type | list[Type] | Function | None = None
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
    elif isinstance(left, (Variable, SolidityVariable)):
        t = left_type
    elif isinstance(left, (Contract, Enum, Structure)):
        t = UserDefinedType(left)
    # can be None due to temporary operation
    if isinstance(t, UserDefinedType):
        # UserdefinedType
        type_t = t.type
        if isinstance(type_t, Enum):
            lvalue.set_type(t)
        elif isinstance(type_t, Structure):
            elems = type_t.elems
            for elem in elems:
                if elem == ir.variable_right:
                    lvalue.set_type(elems[elem].type)
        else:
            assert isinstance(type_t, Contract)
            # Allow type propagation as a Function
            # Only for reference variables
            # This allows to track the selector keyword
            # We don't need to check for function collision, as solc prevents the use of selector
            # if there are multiple functions with the same name
            f = next(
                (f for f in type_t.functions if f.name == ir.variable_right),
                None,
            )
            if f is not None:
                lvalue.set_type(f)
            else:
                # Allow propagation for variable access through contract's name
                # like Base_contract.my_variable
                v = next(
                    (v for v in type_t.state_variables if v.name == ir.variable_right),
                    None,
                )
                if v is not None:
                    lvalue.set_type(v.type)
    return None


def extract_tmp_call(ins: TmpCall, contract: Contract | None) -> Call | Nop:
    assert isinstance(ins, TmpCall)
    lvalue = ins.lvalue
    # The result of a call is a temporary, a tuple, or the assigned variable
    # (vyper struct initialization from a tuple)
    assert isinstance(lvalue, LVALUE)
    called = ins.called
    ori = ins.ori
    called_type = called.type if isinstance(called, Variable) else None
    if isinstance(called, Variable) and isinstance(called_type, FunctionType):
        # If the call is made to a variable member, where the member is this
        # We need to convert it to a HighLelelCall and not an internal dynamic call
        if isinstance(ori, Member) and ori.variable_left == SolidityVariable("this"):
            pass
        else:
            call = InternalDynamicCall(lvalue, called, called_type)
            call.set_expression(ins.expression)
            call.call_id = ins.call_id
            return call
    if isinstance(ori, Member):
        ori_left = ori.variable_left
        ori_right = ori.variable_right
        # If there is a call on an inherited contract, it is an internal call or an event
        if contract is not None and ori_left in contract.inheritance + [contract]:
            if str(ori_right) in [f.name for f in contract.functions]:
                contract_name = ori_left.name
                # ori_left is one of the contracts, which are always named
                assert contract_name is not None
                internalcall = InternalCall(
                    (ori_right, contract_name),
                    ins.nbr_arguments,
                    lvalue,
                    ins.type_call,
                )
                internalcall.set_expression(ins.expression)
                internalcall.call_id = ins.call_id
                return internalcall
            if str(ori_right) in [f.name for f in contract.events]:
                eventcall = EventCall(ori_right)
                eventcall.set_expression(ins.expression)
                eventcall.call_id = ins.call_id
                return eventcall
        if isinstance(ori_left, Contract):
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
                eventcall = EventCall(ori_right)
                eventcall.set_expression(ins.expression)
                eventcall.call_id = ins.call_id
                return eventcall

            # lib Lib { error Error()} ... revert Lib.Error()
            if str(ori_right) in ori_left.custom_errors_as_dict:
                custom_error = ori_left.custom_errors_as_dict[str(ori_right)]
                assert isinstance(
                    custom_error,
                    CustomError,
                )
                sol_function = SolidityCustomRevert(custom_error)
                solidity_call = SolidityCall(sol_function, ins.nbr_arguments, lvalue, ins.type_call)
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
        if isinstance(ori_left, Function):
            # Support for library call where the parameter is a function
            # We could merge this with the standard library handling
            # Except that we will have some troubles with using_for
            # As the type of the function will not match function()
            # Additionally we do not have a correct view on the parameters of the tmpcall
            # At this level
            #
            # library FunctionExtensions {
            #     function h(function() internal _t, uint8) internal {  }
            # }
            # contract FunctionMembers {
            #     using FunctionExtensions for function();
            #
            #     function f() public {
            #         f.h(1);
            #     }
            # }
            node_func = ins.node.function
            using_for: USING_FOR = (
                node_func.contract.using_for_complete
                if isinstance(node_func, FunctionContract)
                else {}
            )

            targeted_libraries = (
                [] + using_for.get("*", []) + using_for.get(FunctionType([], []), [])
            )
            candidates: list[Function] = []
            for lib_contract_type in targeted_libraries:
                if isinstance(lib_contract_type, FunctionContract):
                    # Using for with list of functions, this is the function called
                    candidates.append(lib_contract_type)
                elif isinstance(lib_contract_type, UserDefinedType) and isinstance(
                    lib_contract_type.type, Contract
                ):
                    lib_contract = lib_contract_type.type
                    for lib_func in lib_contract.functions:
                        if lib_func.name == ori_right:
                            candidates.append(lib_func)

            if len(candidates) == 1:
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
                lib_call.set_node(ins.node)
                lib_call.function = lib_func
                lib_call.arguments.append(ori_left)
                return lib_call
            # We do not support something lik
            # library FunctionExtensions {
            #     function h(function() internal _t, uint8) internal {  }
            #     function h(function() internal _t, bool) internal {  }
            # }
            # contract FunctionMembers {
            #     using FunctionExtensions for function();
            #
            #     function f() public {
            #         f.h(1);
            #     }
            # }
            to_log = "Slither does not support dynamic functions to libraries if functions have the same name"
            to_log += f"{[candidate.full_name for candidate in candidates]}"
            raise SlithIRError(to_log)
        if isinstance(ori_left, SolidityImportPlaceHolder):
            # For top level import, where the import statement renames the filename
            # See https://blog.soliditylang.org/2020/09/02/solidity-0.7.1-release-announcement/

            placeholder_source = ori_left.source_mapping
            assert placeholder_source is not None
            current_path = Path(placeholder_source.filename.absolute).parent
            target = str(Path(current_path, ori_left.import_directive.filename).absolute())
            top_level_function_targets: list[Function] = [
                f
                for f in ins.compilation_unit.functions_top_level
                if f.source_mapping is not None
                and f.source_mapping.filename.absolute == target
                and f.name == ori_right
                and len(f.parameters) == ins.nbr_arguments
            ]

            placeholder_name = ori_left.name
            assert placeholder_name is not None
            internalcall = InternalCall(
                (ori_right, placeholder_name),
                ins.nbr_arguments,
                lvalue,
                ins.type_call,
            )
            internalcall.set_expression(ins.expression)
            internalcall.call_id = ins.call_id
            internalcall.function_candidates = top_level_function_targets
            return internalcall

        if ori_left == ElementaryType("bytes") and ori_right == Constant("concat"):
            s = SolidityCall(
                SolidityFunction("bytes.concat()"),
                ins.nbr_arguments,
                lvalue,
                ins.type_call,
            )
            s.set_expression(ins.expression)
            return s

        if ori_left == ElementaryType("string") and ori_right == Constant("concat"):
            s = SolidityCall(
                SolidityFunction("string.concat()"),
                ins.nbr_arguments,
                lvalue,
                ins.type_call,
            )
            s.set_expression(ins.expression)
            return s

        # Checked by HighLevelCall
        assert isinstance(ori_left, (Variable, SolidityVariable))
        msgcall = HighLevelCall(
            ori_left,
            ori_right,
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
        msgcall.set_expression(ins.expression)

        return msgcall

    if isinstance(ori, TmpCall):
        r = extract_tmp_call(ori, contract)
        r.set_node(ins.node)
        return r
    if isinstance(called, SolidityVariableComposed):
        if str(called) == "block.blockhash":
            called = SolidityFunction("blockhash(uint256)")
            ins.called = called

    if isinstance(called, SolidityFunction):
        s = SolidityCall(called, ins.nbr_arguments, lvalue, ins.type_call)
        s.set_expression(ins.expression)
        return s

    if isinstance(called, CustomError):
        sol_function = SolidityCustomRevert(called)
        s = SolidityCall(sol_function, ins.nbr_arguments, lvalue, ins.type_call)
        s.set_expression(ins.expression)
        return s

    if isinstance(ori, TmpNewElementaryType):
        n = NewElementaryType(ori.type, lvalue)
        n.set_expression(ins.expression)
        return n

    if isinstance(ori, TmpNewContract):
        new_contract = NewContract(ori.contract_type, lvalue)
        new_contract.set_expression(ins.expression)
        new_contract.call_id = ins.call_id
        if ins.call_value:
            new_contract.call_value = ins.call_value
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

    if isinstance(called, Structure):
        new_structure = NewStructure(called, lvalue, names=ins.names)
        new_structure.set_expression(ins.expression)
        new_structure.call_id = ins.call_id
        new_structure.set_expression(ins.expression)
        return new_structure

    if isinstance(called, Event):
        e = EventCall(called.name)
        e.set_expression(ins.expression)
        return e

    if isinstance(called, Contract):
        # Called a base constructor, where there is no constructor
        constructor = called.constructor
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

    raise SlithIRError(f"Not extracted {type(called)} {ins}")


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
            # The value of Vyper's raw_call depends on its options (see vyper_parsing)
            vyper_types: dict[str, list[Type]] = {
                "tuple(bool,bytes)": [ElementaryType("bool"), ElementaryType("bytes")],
                "bytes": [ElementaryType("bytes")],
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
    decode_types = new_ir.arguments[1] if len(new_ir.arguments) == 2 else None
    if len(call.return_type) == 1:
        lvalue.set_type(call.return_type[0])
    elif (
        isinstance(lvalue, TupleVariable)
        and call == SolidityFunction("abi.decode()")
        and decode_types is not None
        and _as_list(decode_types) is not None
    ):
        types: list[Type] = []
        for arg_type in _as_list(decode_types) or []:
            decode_type = _decode_type(arg_type)
            if not isinstance(decode_type, Type):
                # A type we cannot resolve here, such as a reference variable for L.S
                # See https://github.com/crytic/slither/issues/566
                types = []
                break
            types.append(decode_type)
        if types:
            lvalue.set_type(types)
    # abi.decode where the type to decode is a singleton
    # abi.decode(a, (uint))
    elif call == SolidityFunction("abi.decode()") and decode_types is not None:
        # If the variable is a referenceVariable, we are lost
        # See https://github.com/crytic/slither/issues/566 for potential solutions
        if not isinstance(decode_types, ReferenceVariable):
            decode_type = _decode_type(decode_types)
            assert isinstance(decode_type, Type)
            lvalue.set_type(decode_type)
    else:
        lvalue.set_type(list(call.return_type))
    return new_ir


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
    return isinstance(origin, ReferenceVariable) or origin == array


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
    # TODO the following is equivalent to length.points_to = arr
    # Should it be removed?
    length.points_to = arr
    # Note bytes is an ElementaryType not ArrayType and bytes1 should be returned
    # since bytes is bytes1[] without padding between the elements
    # while in other cases such as uint256[] (ArrayType) we use ir.destination.type.type
    # in this way we will have the type always set to the corresponding ElementaryType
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
    lvalue = ir.lvalue
    assert lvalue is None or isinstance(lvalue, LVALUE)
    for destination in using_for[t]:
        if isinstance(destination, FunctionTopLevel) and destination.name == ir.function_name:
            arguments: list[CallArgument] = [ir.destination, *ir.arguments]
            if (
                len(destination.parameters) == len(arguments)
                and _find_function_from_parameter(arguments, [destination], True) is not None
            ):
                internalcall = InternalCall(destination, ir.nbr_arguments, lvalue, ir.type_call)
                internalcall.set_expression(ir.expression)
                internalcall.set_node(ir.node)
                internalcall.arguments = [ir.destination, *ir.arguments]
                return_type = destination.return_type
                if return_type is not None and len(return_type) > 0:
                    assert lvalue is not None
                    if len(return_type) == 1:
                        lvalue.set_type(return_type[0])
                    elif len(return_type) > 1:
                        lvalue.set_type(return_type)
                else:
                    internalcall.lvalue = None
                return internalcall

        lib_contract = None
        if isinstance(destination, FunctionContract) and destination.contract.is_library:
            lib_contract = destination.contract
        elif isinstance(destination, UserDefinedType) and isinstance(destination.type, Contract):
            lib_contract = destination.type

        if lib_contract is not None:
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
    return None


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


def _can_be_implicitly_converted(source: str, target: str) -> bool:
    if source in ElementaryTypeInt and target in ElementaryTypeInt:
        return int(source[3:]) <= int(target[3:])
    if source in Uint and target in Uint:
        return int(source[4:]) <= int(target[4:])
    return source == target


def convert_type_library_call(ir: LibraryCall, lib_contract: Contract) -> LibraryCall | None:
    func: Function | StateVariable | None = None
    candidates = [
        f
        for f in lib_contract.functions
        if f.name == ir.function_name
        and not f.is_shadowed
        and len(f.parameters) == len(ir.arguments)
    ]

    if len(candidates) == 1:
        func = candidates[0]
    # We can discard if there are arguments here because libraries only support constant variables
    # And constant variables cannot have non-value type
    # i.e. "uint[2] constant arr = [1,2];" is not possible in Solidity
    # If this were to change, the following condition might be broken
    if func is None and not ir.arguments:
        # TODO: handle collision with multiple state variables/functions
        func = lib_contract.get_state_variable_from_name(str(ir.function_name))
    if func is None and candidates:
        func = _find_function_from_parameter(ir.arguments, candidates, False)

    # In case of multiple binding to the same type
    # TODO: this part might not be needed with _find_function_from_parameter
    if func is None:
        # specific lookup when the compiler does implicit conversion
        # for example
        # myFunc(uint)
        # can be called with an uint8
        for function in lib_contract.functions:
            if function.name == ir.function_name and len(function.parameters) == len(ir.arguments):
                func = function
                break
    if func is None:
        return None
    ir.function = func
    t: Type | list[Type] | Function | None
    if isinstance(func, Function):
        return_type = func.return_type
        # if its not a tuple, return a singleton
        if return_type is not None and len(return_type) == 1:
            t = return_type[0]
        else:
            t = return_type
    else:
        # otherwise its a variable (getter)
        t = func.type
    if t is not None and not (isinstance(t, list) and len(t) == 0):
        lvalue = ir.lvalue
        assert lvalue is not None
        lvalue.set_type(t)
    else:
        ir.lvalue = None
    return ir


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

    func: Function | StateVariable | None = None
    if isinstance(ir, InternalCall):
        candidates: list[Function]
        function_candidates = ir.function_candidates
        if function_candidates is not None and len(function_candidates) > 0:
            # This path is taken only for SolidityImportPlaceHolder
            # Here we have already done a filtering on the potential targets
            candidates = function_candidates
        else:
            if contract is None:
                raise SlithIRError(
                    f"Function not found {ir.function_name}: no contract to look it up"
                )
            candidates = [
                f
                for f in contract.functions
                if f.name == ir.function_name
                and f.contract_declarer.name == ir.contract_name
                and len(f.parameters) == len(ir.arguments)
            ]

            for import_statement in contract.file_scope.imports:
                if (
                    import_statement.alias is not None
                    and import_statement.alias == ir.contract_name
                ):
                    imported_scope = contract.compilation_unit.get_scope(import_statement.filename)
                    candidates += [
                        f
                        for f in list(imported_scope.functions)
                        if f.name == ir.function_name and len(f.parameters) == len(ir.arguments)
                    ]

        # An internal call always targets a function: a state variable is never called
        # internally (function-typed variables are InternalDynamicCall)
        func = _find_function_from_parameter(ir.arguments, candidates, False)
    else:
        assert contract
        candidates = [
            f
            for f in contract.functions
            if f.name == ir.function_name
            and not f.is_shadowed
            and len(f.parameters) == len(ir.arguments)
        ]
        if len(candidates) == 1:
            func = candidates[0]
        if func is None:
            # TODO: handle collision with multiple state variables/functions
            func = contract.get_state_variable_from_name(str(ir.function_name))
        if func is None and candidates:
            func = _find_function_from_parameter(ir.arguments, candidates, False)

        # low level lookup needs to be done as last step
        if func is None:
            if can_be_low_level(ir):
                return convert_to_low_level(ir)
            if can_be_solidity_func(ir):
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
    return_type: Type | list[Type] | Function | None
    if isinstance(func, Function):
        func_return_type = func.return_type
        # if its not a tuple; return a singleton
        if func_return_type is not None and len(func_return_type) == 1:
            return_type = func_return_type[0]
        else:
            return_type = func_return_type
    else:
        # otherwise its a variable (getter)
        # If its a mapping or a array
        # we iterate until we find the final type
        # mapping and array can be mixed together
        # ex:
        #    mapping ( uint => mapping ( uint => uint)) my_var
        #    mapping(uint => uint)[] test;p
        func_type = func.type
        if isinstance(func_type, (MappingType, ArrayType)):
            tmp: Type = func_type
            while isinstance(tmp, (MappingType, ArrayType)):
                if isinstance(tmp, MappingType):
                    tmp = tmp.type_to
                else:
                    tmp = tmp.type
            return_type = tmp
        else:
            return_type = func_type
    lvalue = ir.lvalue
    if return_type is not None and not (isinstance(return_type, list) and len(return_type) == 0):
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
    else:
        ir.lvalue = None

    return None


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


def remove_temporary(result: list[Operation]) -> list[Operation]:
    result = [
        ins
        for ins in result
        if not isinstance(
            ins,
            (
                Argument,
                TmpNewElementaryType,
                TmpNewContract,
                TmpNewArray,
                TmpNewStructure,
            ),
        )
    ]

    return result


def remove_unused(result: list[Operation]) -> list[Operation]:
    removed = True

    if not result:
        return result

    # dont remove the last elem, as it may be used by RETURN
    last_elem = result[-1]

    while removed:
        removed = False

        to_keep = []
        to_remove = []

        # keep variables that are read
        # and reference that are written
        for ins in result:
            to_keep += [str(x) for x in ins.read]
            if isinstance(ins, OperationWithLValue) and not isinstance(ins, (Index, Member)):
                if isinstance(ins.lvalue, ReferenceVariable):
                    to_keep += [str(ins.lvalue)]

        for ins in result:
            if isinstance(ins, Member):
                if _member_lvalue(ins).name not in to_keep and ins != last_elem:
                    to_remove.append(ins)
                    removed = True
            # Remove type(X) if X is an elementary type
            # This assume that type(X) is only used with min/max
            # If Solidity introduces other operation, we might remove this removal
            if isinstance(ins, SolidityCall) and ins.function == SolidityFunction("type()"):
                if isinstance(ins.arguments[0], ElementaryType):
                    to_remove.append(ins)

        result = [i for i in result if i not in to_remove]
    return result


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
        and ir.type in (BinaryType.LEFT_SHIFT, BinaryType.RIGHT_SHIFT, BinaryType.POWER)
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
            if isinstance(ir, (Assignment, Binary)):
                lvalue = ir.lvalue
                lvalue_type = lvalue.type if lvalue is not None else None
                if (
                    isinstance(lvalue_type, ElementaryType)
                    and lvalue_type.type in ElementaryTypeInt
                ):
                    for r in ir.read:
                        if _is_shift_amount_or_exponent(ir, r):
                            # Unsigned, whatever the type of the shifted value or the base
                            continue
                        if isinstance(r, Constant):
                            r_type = r.type
                            if isinstance(r_type, ElementaryType) and (
                                r_type.type not in ElementaryTypeInt
                            ):
                                r.set_type(ElementaryType(lvalue_type.type))
                                was_changed = True

            if isinstance(ir, (HighLevelCall, InternalCall)):
                func = ir.function
                types: list[Type] | list[Type | list[Type] | Function | None] | None
                if isinstance(func, StateVariable):
                    types = export_nested_types_from_variable(func)
                elif isinstance(func, Function):
                    types = [p.type for p in func.parameters]
                else:
                    # The target of the call was not resolved
                    types = None
                if types is not None:
                    assert len(types) == len(ir.arguments)
                    for idx, arg in enumerate(ir.arguments):
                        t = types[idx]
                        if isinstance(t, ElementaryType) and t.type in ElementaryTypeInt:
                            if isinstance(arg, Variable):
                                arg_type = arg.type
                                if (
                                    isinstance(arg_type, ElementaryType)
                                    and arg_type.type not in ElementaryTypeInt
                                ):
                                    arg.set_type(ElementaryType(t.type))
                                    was_changed = True

            if isinstance(ir, NewStructure):
                st = ir.structure
                for idx, arg in enumerate(ir.arguments):
                    e_type = st.elems_ordered[idx].type
                    if isinstance(e_type, ElementaryType) and e_type.type in ElementaryTypeInt:
                        if isinstance(arg, Variable):
                            arg_type = arg.type
                            if (
                                isinstance(arg_type, ElementaryType)
                                and arg_type.type not in ElementaryTypeInt
                            ):
                                arg.set_type(ElementaryType(e_type.type))
                                was_changed = True

            if isinstance(ir, InitArray):
                lvalue = ir.lvalue
                lvalue_type = lvalue.type if lvalue is not None else None
                if isinstance(lvalue_type, ArrayType) and isinstance(
                    lvalue_type.type, ElementaryType
                ):
                    elem_type = lvalue_type.type
                    if elem_type.type in ElementaryTypeInt:
                        for r in ir.read:
                            if isinstance(r, Constant):
                                r_type = r.type
                                if (
                                    isinstance(r_type, ArrayType)
                                    and isinstance(r_type.type, ElementaryType)
                                    and r_type.type.type not in ElementaryTypeInt
                                ):
                                    r.set_type(ElementaryType(elem_type.type))
                                    was_changed = True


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
            if isinstance(ir.lvalue, ReferenceVariable):
                ir.lvalue = ir.lvalue.points_to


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


def apply_ir_heuristics(irs: list[Operation], node: "Node", is_solidity: bool) -> list[Operation]:
    """
    Apply a set of heuristic to improve slithIR
    """

    irs = integrate_value_gas(irs)

    irs = propagate_type_and_convert_call(irs, node)
    irs = remove_unused(irs)
    convert_value_references(irs, node)
    find_references_origin(irs)

    # These are heuristics that are only applied to Solidity
    if is_solidity:
        convert_constant_types(irs)
        convert_delete(irs)

    _find_source_mapping_references(irs)

    return irs
