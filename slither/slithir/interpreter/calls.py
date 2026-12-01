"""Calls, events, contract creation and try/catch."""

from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING

from eth_utils.crypto import keccak

from slither.core.cfg.node import Node, NodeType
from slither.core.cfg.try_catch import TryCatchClauseKind
from slither.core.declarations.event import Event
from slither.core.declarations.binding import call_of
from slither.core.declarations.function import Function
from slither.core.declarations.function_contract import FunctionContract
from slither.core.solidity_types.elementary_type import ElementaryType
from slither.core.solidity_types.tuple_type import TupleType
from slither.core.solidity_types.type import Type
from slither.core.variables.state_variable import StateVariable
from slither.core.variables.variable import Variable
from slither.slithir.interpreter.abi import (
    MALFORMED_DATA,
    abi_decode,
    abi_encode,
    event_topic,
    selector_of,
    signature,
)
from slither.slithir.interpreter.errors import (
    ERROR_SELECTOR,
    PANIC_SELECTOR,
    InterpreterError,
    Panic,
    PanicCodes,
    Revert,
    Unsupported,
)
from slither.slithir.interpreter.frame import Frame
from slither.slithir.interpreter.conversions import coerce, convert
from slither.slithir.interpreter.machine import Log, Message
from slither.slithir.interpreter.values import BytesValue, FunctionValue, Value, copy_memory
from slither.slithir.operations import (
    Catch,
    EventCall,
    HighLevelCall,
    InternalCall,
    InternalDynamicCall,
    LibraryCall,
    LowLevelCall,
    NewContract,
    Operation,
    Send,
    SolidityCall,
    Transfer,
)
from slither.slithir.operations.codesize import CodeSize
from slither.slithir.variables.tuple import TupleVariable
from slither.slithir.interpreter.types import is_bool, name_of, type_of
from slither.slithir.interpreter.vyper.entry import validate_argument

if TYPE_CHECKING:
    from slither.slithir.interpreter.interpreter import Interpreter

Handler = Callable[["Interpreter", Frame, Operation], None]

# The operations a `try` statement can guard
TRY_CALLS = (HighLevelCall, InternalDynamicCall, NewContract)


class CalleeReverted(Exception):
    """The external call of a `try` statement reverted with `data`."""

    def __init__(self, data: bytes) -> None:
        super().__init__(data.hex())
        self.data = data


def _types(variables: Sequence[Variable]) -> list[Type]:
    return [type_of(var) for var in variables]


def write_results(
    interp: "Interpreter", frame: Frame, lvalue: object, results: list[Value]
) -> None:
    if lvalue is None:
        return
    if isinstance(lvalue, TupleVariable):
        interp.write(frame, lvalue, tuple(results))
    elif results:
        interp.write(frame, lvalue, results[0])


def _arguments(interp: "Interpreter", frame: Frame, ir: Operation) -> list[Value]:
    args = getattr(ir, "arguments", None) or []
    return [interp.read(frame, arg) for arg in args]


# Internal calls ------------------------------------------------------------------------------


def _modifier_call(
    interp: "Interpreter", frame: Frame, ir: InternalCall, args: list[Value]
) -> None:
    node = ir.node
    rest = node.sons[0] if node.sons else None

    entry = interp.body_entry(frame)

    def run_body() -> None:
        frame.stopped = False
        interp.restart_body(frame, entry)
        if frame.ssa:
            # The state versions the modifier call defines start the body
            from slither.slithir.interpreter.ssa import record_results

            record_results(interp, frame, ir)
            position = next(i for i, op in enumerate(node.irs_ssa) if op is ir)
            for op in node.irs_ssa[position + 1 :]:
                interp.execute(frame, op)
        interp.run(frame, rest, node)

    modifier = _internal_target(frame, ir)
    interp.call(modifier, args, frame.instance, frame.message, run_body)
    frame.stopped = True


def _internal_call(interp: "Interpreter", frame: Frame, ir: Operation) -> None:
    assert isinstance(ir, InternalCall)
    function = _internal_target(frame, ir)
    args = _arguments(interp, frame, ir)
    if ir.is_modifier_call:
        _modifier_call(interp, frame, ir, args)
        return
    if function.is_constructor and frame.function.is_constructor and not interp.vyper:
        if frame.base_constructor_args is not None and isinstance(function, FunctionContract):
            frame.base_constructor_args[function.contract_declarer] = args
        return
    results = interp.call(function, args, frame.instance, frame.message)
    write_results(interp, frame, ir.lvalue, results)


def _internal_target(frame: Frame, ir: InternalCall) -> Function:
    """The function ir calls in the binding frame runs."""
    call = call_of(frame.function, ir)
    target = None if call is None else call.target
    if not isinstance(target, Function):
        raise Unsupported(f"unresolved internal call {ir}")
    return target


def _internal_dynamic_call(interp: "Interpreter", frame: Frame, ir: Operation) -> None:
    assert isinstance(ir, InternalDynamicCall)
    pointer = interp.read(frame, ir.function)
    if not isinstance(pointer, FunctionValue):
        raise Unsupported(f"call through {pointer!r}")
    if ir.function_type.is_external:
        params = [p.type for p in ir.function_type.params if p.type is not None]
        args = [interp.materialize(frame.storage, arg) for arg in _arguments(interp, frame, ir)]
        data = (pointer.selector or bytes(4)) + abi_encode(args, params)
        results = _message_call(interp, frame, ir, pointer.address or 0, data)
        write_results(interp, frame, ir.lvalue, results)
        return
    if pointer.function is None:
        raise Panic(PanicCodes.ZERO_FUNCTION)
    args = _arguments(interp, frame, ir)
    results = interp.call(pointer.function, args, frame.instance, frame.message)
    write_results(interp, frame, ir.lvalue, results)


def _library_call(interp: "Interpreter", frame: Frame, ir: LibraryCall) -> None:
    function = ir.function
    if function is None:
        raise Unsupported(f"library call to {ir.function_name}")
    args = _arguments(interp, frame, ir)
    if function.visibility not in ("internal", "private"):
        args = [
            arg if param.is_storage else copy_memory(interp.materialize(frame.storage, arg))
            for param, arg in zip(function.parameters, args, strict=True)
        ]
    if _is_try_call(frame, ir):
        results = _try_library_call(interp, frame, function, args)
    else:
        results = interp.call(function, args, frame.instance, frame.message)
    write_results(interp, frame, ir.lvalue, results)


def _try_library_call(
    interp: "Interpreter", frame: Frame, function: Function, args: list[Value]
) -> list[Value]:
    """The DELEGATECALL of a public library function that a `try` statement guards: a revert
    undoes its changes and is caught."""
    snapshot = interp.world.snapshot()
    try:
        return interp.call(function, args, frame.instance, frame.message)
    except (Revert, Panic) as error:
        interp.world.restore(snapshot)
        output = interp.revert_data(error)
        interp.returned(output)
        raise CalleeReverted(output) from error


# External calls ------------------------------------------------------------------------------


def _signature_types(target: Function | StateVariable) -> tuple[str, list[Type], list[Type]]:
    from slither.slithir.interpreter.interpreter import getter_types

    if isinstance(target, StateVariable):
        params, returns = getter_types(target)
        return name_of(target), params, returns
    return target.name, _types(target.parameters), _types(target.returns)


def _value_of(interp: "Interpreter", frame: Frame, var: object) -> int:
    if var is None:
        return 0
    value = interp.read(frame, var)
    if isinstance(value, bool) or not isinstance(value, int):
        raise Unsupported(f"call value {value!r}")
    return value


def _is_try_call(frame: Frame, ir: Operation) -> bool:
    """Whether `ir` is the call a `try` statement guards: the last call of the try node (the
    calls before it evaluate its arguments, and their reverts are not caught)."""
    node = ir.node
    if node.type is not NodeType.TRY:
        return False
    from slither.slithir.interpreter.operations import node_irs

    calls = [op for op in node_irs(frame, node) if isinstance(op, TRY_CALLS)]
    return calls[-1] is ir


def _external_target(ir: HighLevelCall) -> Function | StateVariable:
    target = ir.called_function or ir.called_getter
    if target is None:
        raise Unsupported(f"external call to {ir.function_name}")
    return target


def _return_types(ir: HighLevelCall | InternalDynamicCall) -> list[Type]:
    if isinstance(ir, InternalDynamicCall):
        return ir.function_type.return_type
    return _signature_types(_external_target(ir))[2]


def _message_call(
    interp: "Interpreter",
    frame: Frame,
    ir: HighLevelCall | InternalDynamicCall,
    destination: int,
    data: bytes,
) -> list[Value]:
    """Send `data` (and the value of `ir`) to `destination` and decode what `ir` returns."""
    if interp.vyper and isinstance(ir, HighLevelCall):
        return _vyper_message_call(interp, frame, ir, destination, data)
    types = _return_types(ir)
    # Since 0.8.10, solc checks that the callee has code only for a call that returns nothing:
    # the decoder rejects the empty data that an account without code returns
    checks_code = not types or interp.version < (0, 8, 10)
    if checks_code and interp.world.code_at(destination) is None:
        raise Revert(b"", "call to an account without code")
    output = _returned_data(interp, frame, ir, destination, data)
    v1 = interp.coder_v1(frame.instance.contract)
    return abi_decode(output, types, v1, allocates=not interp.vyper)


def _is_static(interp: "Interpreter", ir: HighLevelCall | InternalDynamicCall) -> bool:
    """solc (>= 0.5.0) calls view and pure functions, getters included, with STATICCALL."""
    if interp.vyper or interp.version < (0, 5, 0) or not isinstance(ir, HighLevelCall):
        return False
    if ir.called_getter is not None:
        return True
    target = ir.called_function
    return target is not None and (target.view or target.pure)


def _returned_data(
    interp: "Interpreter",
    frame: Frame,
    ir: HighLevelCall | InternalDynamicCall,
    destination: int,
    data: bytes,
) -> bytes:
    """The data the call returns; a failed call reverts (or is caught by try)."""
    value = _value_of(interp, frame, ir.call_value)
    message = Message(frame.instance.address, value, data, frame.message.origin)
    success, output = interp.message_call(message, destination, _is_static(interp, ir))
    if not success:
        if _is_try_call(frame, ir):
            raise CalleeReverted(output)
        raise Revert(output, "callee reverted")
    return output


def _vyper_message_call(
    interp: "Interpreter", frame: Frame, ir: HighLevelCall, destination: int, data: bytes
) -> list[Value]:
    """Vyper checks that the callee has code before a call that returns nothing (unless
    `skip_contract_check`); a call that returns a value checks the size of the returned data
    instead. With `default_return_value`, a call that returns no data has that value (after the
    code check, unless skipped). Returned values are checked like calldata."""
    types = _return_types(ir)
    has_code = interp.world.code_at(destination) is not None
    if not types and not has_code and not ir.skip_contract_check:
        raise Revert(b"", "call to an account without code")
    output = _returned_data(interp, frame, ir, destination, data)
    if ir.call_default is not None and not output:
        if not has_code and not ir.skip_contract_check:
            raise Revert(b"", "call to an account without code")
        return [coerce(interp.read(frame, ir.call_default), types[0])]
    results = abi_decode(output, types)
    for result, t in zip(results, types, strict=False):
        validate_argument(result, t)
    return results


def _high_level_call(interp: "Interpreter", frame: Frame, ir: Operation) -> None:
    assert isinstance(ir, HighLevelCall)
    if isinstance(ir, LibraryCall):
        _library_call(interp, frame, ir)
        return
    destination = interp.read(frame, ir.destination)
    if isinstance(destination, bool) or not isinstance(destination, int):
        raise Unsupported(f"external call destination {destination!r}")
    name, params, _ = _signature_types(_external_target(ir))
    args = [interp.materialize(frame.storage, arg) for arg in _arguments(interp, frame, ir)]
    data = selector_of(name, params) + abi_encode(args, params)
    write_results(interp, frame, ir.lvalue, _message_call(interp, frame, ir, destination, data))


def _low_level_call(interp: "Interpreter", frame: Frame, ir: Operation) -> None:
    assert isinstance(ir, LowLevelCall)
    kind = str(ir.function_name)
    if kind == "raw_call":
        # Vyper's raw_call (the frontend checks its success when it reverts on failure)
        kind = "call"
    if kind not in ("call", "staticcall", "delegatecall"):
        raise Unsupported(f"low-level {ir.function_name}")
    args = _arguments(interp, frame, ir) or [BytesValue(b"")]
    destination = interp.read(frame, ir.destination)
    if len(args) != 1 or not isinstance(args[0], BytesValue) or not isinstance(destination, int):
        raise Unsupported(f"low-level call {ir}")
    if kind == "delegatecall":
        inner = Message(
            frame.message.sender, frame.message.value, bytes(args[0].data), frame.message.origin
        )
        success, output = interp.delegate_call(frame.instance, inner, destination)
    else:
        message = Message(
            frame.instance.address,
            _value_of(interp, frame, ir.call_value),
            bytes(args[0].data),
            frame.message.origin,
        )
        success, output = interp.message_call(message, destination, kind == "staticcall")
    if interp.vyper:
        _vyper_raw_call_results(interp, frame, ir, success, output)
    elif isinstance(ir.lvalue, TupleVariable):
        interp.write(frame, ir.lvalue, (success, BytesValue(output)))
    else:
        interp.write(frame, ir.lvalue, success)


def _vyper_raw_call_results(
    interp: "Interpreter", frame: Frame, ir: LowLevelCall, success: bool, output: bytes
) -> None:
    """The value of Vyper's raw_call: (success, data), success alone, or the data alone (the
    call then reverts on failure, with the returned data). The data is at most max_outsize
    bytes, the bound of its type."""
    lvalue = ir.lvalue
    if isinstance(lvalue, TupleVariable):
        types = lvalue.type
        two_values = isinstance(types, TupleType) and len(types.elements) == 2
        bound = _bytes_bound(types.elements[1]) if two_values else None
        interp.write(frame, lvalue, (success, BytesValue(output[:bound])))
        return
    if lvalue.type is not None and is_bool(lvalue.type):
        interp.write(frame, lvalue, success)
        return
    if not success:
        raise Revert(output, "raw_call failed")
    interp.write(frame, lvalue, BytesValue(output[: _bytes_bound(lvalue.type)]))


def _bytes_bound(t: object) -> int | None:
    return t.max_length if isinstance(t, ElementaryType) else None


def _send(interp: "Interpreter", frame: Frame, ir: Operation) -> None:
    assert isinstance(ir, Send | Transfer)
    destination = interp.read(frame, ir.destination)
    if not isinstance(destination, int):
        raise Unsupported(f"send to {destination!r}")
    if interp.world.code_at(destination) is not None:
        raise Unsupported("send/transfer to a contract (2300 gas stipend is not modelled)")
    value = _value_of(interp, frame, ir.call_value)
    message = Message(frame.instance.address, value, b"", frame.message.origin)
    success, output = interp.message_call(message, destination)
    if isinstance(ir, Transfer):
        if not success:
            raise Revert(output, "transfer failed")
    else:
        interp.write(frame, ir.lvalue, success)


def _new_contract(interp: "Interpreter", frame: Frame, ir: Operation) -> None:
    assert isinstance(ir, NewContract)
    contract = ir.contract_created
    params = _types(contract.constructor.parameters) if contract.constructor else []
    args = [interp.materialize(frame.storage, a) for a in _arguments(interp, frame, ir)]
    encoded = abi_encode(args, params)
    args = abi_decode(encoded, params)
    creator = frame.instance.address
    if ir.call_salt is None:
        address = interp.new_address(creator, None, b"")
    else:
        # A bytes32, or a string literal (`new C{salt: "abc"}()`)
        salt = convert(interp.read(frame, ir.call_salt), ElementaryType("bytes32"))
        if not isinstance(salt, bytes):
            raise Unsupported(f"salt {salt!r}")
        address = interp.new_address(creator, salt, interp.init_code(contract) + encoded)
    value = _value_of(interp, frame, ir.call_value)
    success, output = interp.create(
        contract, args, Message(creator, value, b"", frame.message.origin), address
    )
    if not success:
        if _is_try_call(frame, ir):
            raise CalleeReverted(output)
        raise Revert(output, "contract creation failed")
    interp.write(frame, ir.lvalue, address)


# Events ------------------------------------------------------------------------------------


def _find_event(frame: Frame, ir: EventCall, args: list[Value]) -> Event:
    *qualifiers, name = str(ir.name).split(".")
    candidates: list[Event] = []
    function = frame.function
    if isinstance(function, FunctionContract):
        candidates += function.contract.events
    candidates += frame.instance.contract.events
    candidates += list(function.compilation_unit.events_top_level)
    if qualifiers:
        # `emit C.E()`: an event of another contract, interface or library
        for contract in function.compilation_unit.contracts:
            if contract.name == qualifiers[-1]:
                candidates += contract.events
    if function.compilation_unit.is_vyper:
        # Vyper logs the events of interfaces and modules (`log IERC20.Transfer(...)`)
        for contract in function.compilation_unit.contracts:
            candidates += contract.events
    matching: dict[str, Event] = {}
    for event in candidates:
        if event.name == name and len(event.elems) == len(args):
            matching.setdefault(signature(event.name, _types(event.elems)), event)
    if not matching:
        raise Unsupported(f"event {ir.name} not found")
    if len(matching) == 1:
        return next(iter(matching.values()))
    return _event_overload(ir, args, list(matching.values()))


def _event_overload(ir: EventCall, args: list[Value], overloads: list[Event]) -> Event:
    """The overload whose parameter types are the types of the emitted arguments."""
    from slither.slithir.interpreter.operations import static_type

    arg_types = [
        str(static_type(var, value)) for var, value in zip(ir.arguments, args, strict=True)
    ]
    exact = [e for e in overloads if [str(t) for t in _types(e.elems)] == arg_types]
    if len(exact) != 1:
        raise Unsupported(f"cannot tell which overload of event {ir.name} {ir} emits")
    return exact[0]


def _event_call(interp: "Interpreter", frame: Frame, ir: Operation) -> None:
    assert isinstance(ir, EventCall)
    args = [interp.materialize(frame.storage, a) for a in _arguments(interp, frame, ir)]
    event = _find_event(frame, ir, args)
    types = _types(event.elems)
    topics = [] if event.anonymous else [keccak(text=signature(event.name, types))]
    data_values: list[Value] = []
    data_types: list[Type] = []
    for elem, t, value in zip(event.elems, types, args, strict=True):
        if elem.indexed:
            topics.append(event_topic(value, t))
        else:
            data_values.append(value)
            data_types.append(t)
    log = Log(frame.instance.address, tuple(topics), abi_encode(data_values, data_types))
    interp.world.logs.append(log)


def _solidity_call(interp: "Interpreter", frame: Frame, ir: Operation) -> None:
    from slither.slithir.interpreter.builtins import solidity_call

    assert isinstance(ir, SolidityCall)
    solidity_call(interp, frame, ir)


def _code_size(interp: "Interpreter", frame: Frame, ir: Operation) -> None:
    assert isinstance(ir, CodeSize)
    address = interp.read(frame, ir.value)
    if isinstance(address, bool) or not isinstance(address, int):
        raise Unsupported(f"code size of {address!r}")
    interp.write(frame, ir.lvalue, len(interp.runtime_code(address)))


# try/catch ---------------------------------------------------------------------------------

_MAX_ABI_OFFSET = 2**64 - 1

# The order in which solc tries the catch clauses of a reverted call
_CATCH_ORDER = (TryCatchClauseKind.ERROR, TryCatchClauseKind.PANIC, TryCatchClauseKind.ANY)


def _decode_catch(kind: TryCatchClauseKind, data: bytes) -> Value | None:
    """The value bound by a matching catch clause, or None when it does not match."""
    if kind is TryCatchClauseKind.ANY:
        return BytesValue(data)
    selector = ERROR_SELECTOR if kind is TryCatchClauseKind.ERROR else PANIC_SELECTOR
    if data[:4] != selector:
        return None
    if kind is TryCatchClauseKind.PANIC:
        return int.from_bytes(data[4:36], "big") if len(data) >= 36 else None
    return _error_message(data)


def _error_message(data: bytes) -> BytesValue | None:
    """solc's try_decode_error_message: the string of `Error(string)` revert data, whose
    offset and length must stay in the data (which may go on after the string)."""
    size = len(data)
    if size < 0x44:
        return None
    body = data[4:]
    offset = int.from_bytes(body[:32], "big")
    if offset > _MAX_ABI_OFFSET or offset + 0x24 > size:
        return None
    length = int.from_bytes(body[offset : offset + 32], "big")
    if length > _MAX_ABI_OFFSET or offset + 0x20 + length > size - 4:
        return None
    return BytesValue(body[offset + 32 : offset + 32 + length], True)


def _clause_kind(clause: Node) -> TryCatchClauseKind:
    described = clause.try_catch_clause
    if described is None:
        raise InterpreterError(f"catch clause {clause} without description")
    return described.kind


def run_try(interp: "Interpreter", frame: Frame, node: Node) -> Node | None:
    """Run the try call; return the success clause, or the catch clause matching the revert.

    The Catch operation of the clause binds the decoded revert data (frame.caught).
    """
    success = node.son_try_success
    if success is None:
        raise InterpreterError("try statement without success clause")
    from slither.slithir.interpreter.operations import node_irs

    try:
        for ir in node_irs(frame, node):
            interp.execute(frame, ir)
    except CalleeReverted as failure:
        handlers = sorted(node.sons_try_catch, key=lambda c: _CATCH_ORDER.index(_clause_kind(c)))
        for clause in handlers:
            value = _decode_catch(_clause_kind(clause), failure.data)
            if value is None:
                continue
            frame.caught = value
            return clause
        raise Revert(failure.data, "no catch clause matched")
    return success


def _catch(interp: "Interpreter", frame: Frame, ir: Operation) -> None:
    assert isinstance(ir, Catch)
    if ir.lvalue is not None:
        if frame.caught is None:
            raise InterpreterError(f"{ir} reached without a reverted try call")
        interp.write(frame, ir.lvalue, frame.caught)
    frame.caught = None


CALL_HANDLERS: dict[type, Handler] = {
    InternalCall: _internal_call,
    InternalDynamicCall: _internal_dynamic_call,
    HighLevelCall: _high_level_call,
    LowLevelCall: _low_level_call,
    Send: _send,
    Transfer: _send,
    NewContract: _new_contract,
    EventCall: _event_call,
    SolidityCall: _solidity_call,
    CodeSize: _code_size,
    Catch: _catch,
}
