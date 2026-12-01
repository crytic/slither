import json
from collections import defaultdict
from typing import Any, NamedTuple

from slither.analyses.constant_value import fold_initializer, fold_operation
from slither.analyses.dataflow.value_analysis import ValueDriver, value_analysis
from slither.core.cfg.node import Node
from slither.core.declarations import Enum, Function, Contract
from slither.core.declarations.solidity_variables import (
    SolidityVariableComposed,
    SolidityFunction,
    SolidityVariable,
)
from slither.core.solidity_types import ElementaryType, Type, TypeAlias
from slither.core.solidity_types.elementary_type import Int, Uint
from slither.core.source_mapping.source_mapping import SourceMapping
from slither.core.variables.state_variable import StateVariable
from slither.core.variables.variable import Variable
from slither.printers.abstract_printer import AbstractPrinter
from slither.slithir.operations import (
    Member,
    Operation,
    SolidityCall,
    LowLevelCall,
    HighLevelCall,
    LibraryCall,
    EventCall,
    Send,
    Transfer,
    InternalDynamicCall,
    TypeConversion,
    NewContract,
)
from slither.slithir.operations.binary import Binary
from slither.slithir.variables import Constant, ReferenceVariable
from slither.slithir.variables.constant import fixed_bytes_size
from slither.utils.output import Output
from slither.core.declarations.binding import Call, CallKind


_LOW_LEVEL = (CallKind.LOW_LEVEL, CallKind.DELEGATE)


def _get_name(f: Function | Variable) -> str:
    """The signature of a function or of the getter of a variable; receive() or fallback()"""
    if isinstance(f, Function) and (f.is_fallback or f.is_receive):
        return f"{f.name}()"
    return f.solidity_signature


def _extract_payable(contracts: list[Contract]) -> dict[str, list[str]]:
    ret: dict[str, list[str]] = {}
    for contract in contracts:
        payable_functions = [_get_name(f) for f in contract.functions_entry_points if f.payable]
        if payable_functions:
            ret[contract.name] = payable_functions
    return ret


def _extract_enum_ranges(contracts: list[Contract]) -> dict[str, dict[str, int]]:
    """
    Extract enum definitions and their valid ranges.

    For each contract, produces a mapping of enum name to the number of valid values.
    This helps Echidna generate valid calldata for enum parameters.

    Uses enums_declared to avoid processing inherited enums multiple times.

    Returns:
        Dict mapping contract name to dict of enum name to count of valid values.
        Example: {"MyContract": {"Status": 4}} means Status has values 0, 1, 2, 3
    """
    ret: dict[str, dict[str, int]] = {}
    for contract in contracts:
        enum_ranges: dict[str, int] = {}
        for enum in contract.enums_declared:
            # max is the index of the last element (0-indexed), so add 1 for count
            enum_ranges[enum.name] = enum.max + 1
        if enum_ranges:
            ret[contract.name] = enum_ranges
    return ret


def _extract_solidity_variable_usage(
    contracts: list[Contract], sol_var: SolidityVariable
) -> dict[str, list[str]]:
    ret: dict[str, list[str]] = {}
    for contract in contracts:
        functions_using_sol_var = []
        for f in contract.functions_entry_points:
            for v in f.all_solidity_variables_read():
                if v == sol_var:
                    functions_using_sol_var.append(_get_name(f))
                    break
        if functions_using_sol_var:
            ret[contract.name] = functions_using_sol_var
    return ret


def _is_constant_high_level_call(call: Call, f: Function) -> bool:
    """Whether an external call keeps f constant: a getter, view or pure function call"""
    called = call.target
    if isinstance(called, Function) and not (called.view or called.pure):
        return False
    if called is None:
        return False
    # External call to constant functions are ensured to be constant only for solidity >= 0.5
    return not f.compilation_unit.solc_version.startswith("0.4")


def _is_constant(f: Function) -> bool:
    """
    Heuristic:
    - If view/pure with Solidity >= 0.4 -> Return true
    - If it contains assembly -> Return false (SlitherCore doesn't analyze asm)
    - Otherwise check for the rules from
    https://solidity.readthedocs.io/en/v0.5.0/contracts.html?highlight=pure#view-functions
    with an exception: internal dynamic call are not correctly handled, so we consider them as non-constant
    :param f:
    :return:
    """
    if f.view or f.pure:
        if not f.compilation_unit.solc_version.startswith("0.4"):
            return True
    if f.payable:
        return False
    if not f.is_implemented:
        return False
    if f.contains_assembly:
        return False
    if f.all_state_variables_written():
        return False
    for ir in f.all_slithir_operations():
        if isinstance(ir, InternalDynamicCall):
            return False
        if isinstance(ir, (EventCall, NewContract, LowLevelCall, Send, Transfer)):
            return False
        if isinstance(ir, SolidityCall) and ir.function in [
            SolidityFunction("selfdestruct(address)"),
            SolidityFunction("suicide(address)"),
        ]:
            return False
    high_level = [call for call in f.all_calls() if call.is_high_level]
    return all(_is_constant_high_level_call(call, f) for call in high_level)


def _extract_constant_functions(contracts: list[Contract]) -> dict[str, list[str]]:
    ret: dict[str, list[str]] = {}
    for contract in contracts:
        cst_functions = [_get_name(f) for f in contract.functions_entry_points if _is_constant(f)]
        cst_functions += [
            v.solidity_signature for v in contract.state_variables if v.visibility in ["public"]
        ]
        if cst_functions:
            ret[contract.name] = cst_functions
    return ret


def _extract_assert(contracts: list[Contract]) -> dict[str, dict[str, list[dict[str, Any]]]]:
    """
    Return the list of contract -> function name -> List(source mapping of the assert))

    Args:
        contracts: list of contracts

    Returns:

    """
    ret: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for contract in contracts:
        functions_using_assert: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for f in contract.functions_entry_points:
            for ir in f.all_solidity_calls():
                if ir.function == SolidityFunction("assert(bool)") and ir.node.source_mapping:
                    func_name = _get_name(f)
                    functions_using_assert[func_name].append(ir.node.source_mapping.to_json())
        if functions_using_assert:
            ret[contract.name] = functions_using_assert
    return ret


# Create a named tuple that is serialization in json
def json_serializable(cls):
    my_super = super

    def as_dict(self):
        yield dict(zip(self._fields, my_super(cls, self).__iter__(), strict=False))

    cls.__iter__ = as_dict
    return cls


@json_serializable
class ConstantValue(NamedTuple):
    # Here value should be  Union[str, int, bool]
    # But the json lib in Echidna does not handle large integer in json
    # So we convert everything to string
    value: str
    type: str


def _constant_values(constant: Constant) -> list[ConstantValue]:
    """A constant, and the literal it hashes when it is a folded keccak256 (crytic/slither#1512)"""
    found = [ConstantValue(str(constant.value), str(constant.type))]
    preimage = constant.hash_preimage
    if preimage is not None:
        found.append(ConstantValue(str(preimage.value), str(preimage.type)))
    return found


def _converted_constant(constant: Constant, value_type: Type) -> ConstantValue:
    """The value of a constant converted to value_type: a bytesN is written in hex, so that
    bytes32("0xaa") and bytes32(hex"aa") differ, and a bytesN converted to an integer is that
    integer (uint256(keccak256("x")))"""
    is_elementary = isinstance(value_type, ElementaryType)
    size = fixed_bytes_size(value_type) if is_elementary else None
    converted = constant.converted_to_fixed_bytes(size) if size is not None else None
    if converted is not None:
        return ConstantValue("0x" + converted.hex(), str(value_type))
    raw = constant.bytes_value()
    if raw is not None and is_elementary and value_type.name in Int + Uint:
        return ConstantValue(str(int.from_bytes(raw, "big")), str(value_type))
    return ConstantValue(str(constant.value), str(value_type))


def _extract_constant_variable(
    ir: Operation, var_read: Variable, all_cst_used: list[ConstantValue]
) -> None:
    """Add the folded value of a constant variable read by ir"""
    # In case of type conversion we use the destination type
    if isinstance(ir, TypeConversion):
        if isinstance(ir.type, TypeAlias):
            value_type = ir.type.type
        else:
            value_type = ir.type
    else:
        value_type = var_read.type
    # A constant variable always has an initial expression and a single Type
    if value_type is not None:
        folded = fold_initializer(var_read, value_type)
        if folded is not None:
            all_cst_used.append(ConstantValue(folded.text, str(value_type)))


def _extract_constant_from_read(
    ir: Operation,
    r: SourceMapping,
    all_cst_used: list[ConstantValue],
    all_cst_used_in_binary: dict[str, list[ConstantValue]],
    context_explored: set[Node | Function],
) -> None:
    var_read = r.points_to_origin if isinstance(r, ReferenceVariable) else r
    # Do not report struct_name in a.struct_name
    if isinstance(ir, Member):
        return
    if isinstance(var_read, Variable) and var_read.is_constant:
        _extract_constant_variable(ir, var_read, all_cst_used)
    if isinstance(var_read, Constant):
        all_cst_used += _constant_values(var_read)
    if isinstance(var_read, StateVariable):
        if var_read.node_initialization:
            if var_read.node_initialization.irs:
                if var_read.node_initialization in context_explored:
                    return
                context_explored.add(var_read.node_initialization)
                _extract_constants_from_irs(
                    var_read.node_initialization.irs,
                    all_cst_used,
                    all_cst_used_in_binary,
                    context_explored,
                )


def _extract_constant_from_binary(
    ir: Binary,
    all_cst_used: list[ConstantValue],
    all_cst_used_in_binary: dict[str, list[ConstantValue]],
):
    for r in ir.read:
        if isinstance(r, Constant):
            all_cst_used_in_binary[str(ir.type)].append(ConstantValue(str(r.value), str(r.type)))
        if isinstance(ir.variable_left, Constant) or isinstance(ir.variable_right, Constant):
            _extract_folded_binary(ir, all_cst_used)


def _extract_folded_binary(ir: Binary, all_cst_used: list[ConstantValue]) -> None:
    """Add the folded value of a binary operation with a constant operand"""
    type_ = ir.lvalue.type
    if type_ is None:
        return
    folded = fold_operation(ir, type_)
    if folded is not None:
        all_cst_used.append(ConstantValue(str(folded.value), str(type_)))


def _extract_constants_from_irs(
    irs: list[Operation],
    all_cst_used: list[ConstantValue],
    all_cst_used_in_binary: dict[str, list[ConstantValue]],
    context_explored: set[Node | Function],
) -> None:
    for ir in irs:
        if isinstance(ir, Binary):
            _extract_constant_from_binary(ir, all_cst_used, all_cst_used_in_binary)
        if isinstance(ir, TypeConversion):
            if isinstance(ir.variable, Constant):
                if isinstance(ir.type, TypeAlias):
                    value_type = ir.type.type
                else:
                    value_type = ir.type
                all_cst_used.append(_converted_constant(ir.variable, value_type))
                all_cst_used += _constant_values(ir.variable)[1:]
                continue
        if isinstance(ir, Member) and isinstance(ir.variable_left, Enum):
            # enums are constant values
            member_name = ir.variable_right.value
            # index could fail; should never happen in working solidity code
            if isinstance(member_name, str) and member_name in ir.variable_left.values:
                internal_num = ir.variable_left.values.index(member_name)
                all_cst_used.append(ConstantValue(str(internal_num), "uint256"))
        for r in ir.read:
            _extract_constant_from_read(
                ir, r, all_cst_used, all_cst_used_in_binary, context_explored
            )


def _analyzed_constants(driver: ValueDriver, function: Function) -> list[ConstantValue]:
    """The integer constants the value-set analysis proves function's operations compute
    (`b = a * 7` with a = 3 gives 21)"""
    found: list[ConstantValue] = []
    for node in function.nodes:
        for ir in node.irs_ssa:
            lvalue = ir.lvalue
            if lvalue is None or not isinstance(lvalue.type, ElementaryType):
                continue
            value = driver.value_after(function, node, ir, lvalue)
            if value is not None and value.constants is not None and len(value.constants) == 1:
                (constant,) = value.constants
                found.append(ConstantValue(str(constant), str(lvalue.type)))
    return found


def _extract_constants(
    contracts: list[Contract],
) -> tuple[
    dict[str, dict[str, list[ConstantValue]]],
    dict[str, dict[str, dict[str, list[ConstantValue]]]],
]:
    # contract -> function -> [ {"value": value, "type": type} ]
    ret_cst_used: dict[str, dict[str, list[ConstantValue]]] = defaultdict(dict)
    # contract -> function -> binary_operand -> [ {"value": value, "type": type ]
    ret_cst_used_in_binary: dict[str, dict[str, dict[str, list[ConstantValue]]]] = defaultdict(dict)
    for contract in contracts:
        # The functions initializing the state variables hold the constants of their
        # initializers (crytic/slither#465)
        initializers = [
            f
            for f in contract.functions
            if f.is_constructor_variables and f.contract_declarer == contract
        ]
        driver = value_analysis(contract.compilation_unit)
        for function in [*contract.functions_entry_points, *initializers]:
            all_cst_used: list[ConstantValue] = []
            all_cst_used_in_binary: dict[str, list[ConstantValue]] = defaultdict(list)

            context_explored: set[Node | Function] = set()
            context_explored.add(function)
            _extract_constants_from_irs(
                function.all_slithir_operations(),
                all_cst_used,
                all_cst_used_in_binary,
                context_explored,
            )
            all_cst_used += _analyzed_constants(driver, function)

            # Note: use a list instead of a set
            # As this is meant to be serialized in JSON, and JSON does not support set
            if all_cst_used:
                ret_cst_used[contract.name][_get_name(function)] = list(dict.fromkeys(all_cst_used))
            if all_cst_used_in_binary:
                ret_cst_used_in_binary[contract.name][_get_name(function)] = {
                    k: list(dict.fromkeys(v)) for k, v in all_cst_used_in_binary.items()
                }
    return ret_cst_used, ret_cst_used_in_binary


def _extract_function_relations(
    contracts: list[Contract],
) -> dict[str, dict[str, dict[str, list[str]]]]:
    # contract -> function -> [functions]
    ret: dict[str, dict[str, dict[str, list[str]]]] = defaultdict(dict)
    for contract in contracts:
        ret[contract.name] = defaultdict(dict)
        written = {
            _get_name(function): function.all_state_variables_written()
            for function in contract.functions_entry_points
        }
        read = {
            _get_name(function): function.all_state_variables_read()
            for function in contract.functions_entry_points
        }
        for function in contract.functions_entry_points:
            ret[contract.name][_get_name(function)] = {
                "impacts": [],
                "is_impacted_by": [],
            }
            for candidate, varsWritten in written.items():
                if any(r in varsWritten for r in function.all_state_variables_read()):
                    ret[contract.name][_get_name(function)]["is_impacted_by"].append(candidate)
            for candidate, varsRead in read.items():
                if any(r in varsRead for r in function.all_state_variables_written()):
                    ret[contract.name][_get_name(function)]["impacts"].append(candidate)
    return ret


def _is_external_call(ir: Operation) -> bool:
    """False for a call to an internal library function, whose code runs in the caller"""
    if not isinstance(ir, LibraryCall) or ir.called_function is None:
        return True
    return ir.called_function.visibility not in ("internal", "private")


def _have_external_calls(contracts: list[Contract]) -> dict[str, list[str]]:
    """
    Detect the functions with external calls
    :param slither:
    :return:
    """
    ret: dict[str, list[str]] = defaultdict(list)
    for contract in contracts:
        for function in contract.functions_entry_points:
            calls = function.all_calls()
            if any(
                call.kind in _LOW_LEVEL
                or (call.is_high_level and _is_external_call(call.operation))
                for call in calls
            ):
                ret[contract.name].append(_get_name(function))
        if contract.name in ret:
            ret[contract.name] = list(dict.fromkeys(ret[contract.name]))
    return ret


def _use_balance(contracts: list[Contract]) -> dict[str, list[str]]:
    """
    Detect the functions with external calls
    :param slither:
    :return:
    """
    ret: dict[str, list[str]] = defaultdict(list)
    for contract in contracts:
        for function in contract.functions_entry_points:
            for ir in function.all_solidity_calls():
                if ir.function == SolidityFunction("balance(address)"):
                    ret[contract.name].append(_get_name(function))
        if contract.name in ret:
            ret[contract.name] = list(dict.fromkeys(ret[contract.name]))
    return ret


def _with_fallback(contracts: list[Contract]) -> set[str]:
    ret: set[str] = set()
    for contract in contracts:
        for function in contract.functions_entry_points:
            if function.is_fallback:
                ret.add(contract.name)
    return ret


def _with_receive(contracts: list[Contract]) -> set[str]:
    ret: set[str] = set()
    for contract in contracts:
        for function in contract.functions_entry_points:
            if function.is_receive:
                ret.add(contract.name)
    return ret


class Echidna(AbstractPrinter):
    ARGUMENT = "echidna"
    HELP = "Export Echidna guiding information"

    WIKI = "https://github.com/trailofbits/slither/wiki/Printer-documentation#echidna"

    def output(self, filename: str) -> Output:
        """
        Output the inheritance relation

        filename is not used
        Args:
            filename(string)
        """

        contracts = self.slither.contracts

        payable = _extract_payable(contracts)
        enum_ranges = _extract_enum_ranges(contracts)

        # Extract top-level (file-level) enum ranges
        enum_ranges_top_level: dict[str, int] = {}
        for unit in self.slither.compilation_units:
            for enum in unit.enums_top_level:
                # max is the index of the last element (0-indexed), so add 1 for count
                enum_ranges_top_level[enum.canonical_name] = enum.max + 1
        timestamp = _extract_solidity_variable_usage(
            contracts, SolidityVariableComposed("block.timestamp")
        )
        block_number = _extract_solidity_variable_usage(
            contracts, SolidityVariableComposed("block.number")
        )
        msg_sender = _extract_solidity_variable_usage(
            contracts, SolidityVariableComposed("msg.sender")
        )
        msg_gas = _extract_solidity_variable_usage(contracts, SolidityVariableComposed("msg.gas"))
        assert_usage = _extract_assert(contracts)
        cst_functions = _extract_constant_functions(contracts)
        (cst_used, cst_used_in_binary) = _extract_constants(contracts)

        functions_relations = _extract_function_relations(contracts)

        constructors = {
            contract.name: contract.constructor.full_name
            for contract in contracts
            if contract.constructor
        }

        external_calls = _have_external_calls(contracts)

        use_balance = _use_balance(contracts)

        with_fallback = list(_with_fallback(contracts))

        with_receive = list(_with_receive(contracts))

        d = {
            "payable": payable,
            "enum_ranges": enum_ranges,
            "enum_ranges_top_level": enum_ranges_top_level if enum_ranges_top_level else {},
            "timestamp": timestamp,
            "block_number": block_number,
            "msg_sender": msg_sender,
            "msg_gas": msg_gas,
            "assert": assert_usage,
            "constant_functions": cst_functions,
            "constants_used": cst_used,
            "constants_used_in_binary": cst_used_in_binary,
            "functions_relations": functions_relations,
            "constructors": constructors,
            "have_external_calls": external_calls,
            "use_balance": use_balance,
            "solc_versions": [unit.solc_version for unit in self.slither.compilation_units],
            "with_fallback": with_fallback,
            "with_receive": with_receive,
        }

        self.info(json.dumps(d, indent=4))

        res = self.generate_output(json.dumps(d, indent=4))

        return res
