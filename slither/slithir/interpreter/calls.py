"""Calls, events, contract creation and try/catch."""

from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING

from eth_utils.crypto import keccak

from slither.core.cfg.node import Node, NodeType
from slither.core.declarations.event import Event
from slither.core.declarations.function import Function
from slither.core.declarations.function_contract import FunctionContract
from slither.core.solidity_types.type import Type
from slither.core.variables.local_variable import LocalVariable
from slither.core.variables.state_variable import StateVariable
from slither.core.variables.variable import Variable
from slither.slithir.interpreter.abi import (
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
from slither.slithir.interpreter.machine import Log, Message
from slither.slithir.interpreter.operations import static_type
from slither.slithir.interpreter.values import BytesValue, FunctionValue, Value, copy_memory
from slither.slithir.operations import (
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
from slither.slithir.interpreter.types import name_of, type_of

if TYPE_CHECKING:
    from slither.slithir.interpreter.interpreter import Interpreter

Handler = Callable[["Interpreter", Frame, Operation], None]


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
    rest = ir.node.sons[0] if ir.node.sons else None

    def run_body() -> None:
        frame.stopped = False
        interp.run(frame, rest)

    assert ir.function is not None
    interp.call(ir.function, args, frame.instance, frame.message, run_body)
    frame.stopped = True


def _internal_call(interp: "Interpreter", frame: Frame, ir: Operation) -> None:
    assert isinstance(ir, InternalCall)
    function = ir.function
    if function is None:
        raise Unsupported(f"unresolved internal call {ir}")
    args = _arguments(interp, frame, ir)
    if ir.is_modifier_call:
        _modifier_call(interp, frame, ir, args)
        return
    if function.is_constructor and frame.function.is_constructor:
        if frame.base_constructor_args is not None and isinstance(function, FunctionContract):
            frame.base_constructor_args[function.contract_declarer] = args
        return
    results = interp.call(function, args, frame.instance, frame.message)
    write_results(interp, frame, ir.lvalue, results)


def _internal_dynamic_call(interp: "Interpreter", frame: Frame, ir: Operation) -> None:
    assert isinstance(ir, InternalDynamicCall)
    pointer = interp.read(frame, ir.function)
    if not isinstance(pointer, FunctionValue):
        raise Unsupported(f"call through {pointer!r}")
    if pointer.function is None:
        raise Panic(PanicCodes.ZERO_FUNCTION)
    if pointer.address is not None:
        raise Unsupported("external function pointers")
    args = _arguments(interp, frame, ir)
    results = interp.call(pointer.function, args, frame.instance, frame.message)
    write_results(interp, frame, ir.lvalue, results)


def _library_call(interp: "Interpreter", frame: Frame, ir: LibraryCall) -> None:
    function = ir.function
    if not isinstance(function, Function):
        raise Unsupported(f"library call to {function}")
    args = _arguments(interp, frame, ir)
    if function.visibility not in ("internal", "private"):
        args = [
            arg if param.is_storage else copy_memory(interp.materialize(frame.storage, arg))
            for param, arg in zip(function.parameters, args, strict=True)
        ]
    results = interp.call(function, args, frame.instance, frame.message)
    write_results(interp, frame, ir.lvalue, results)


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


def _external_call(
    interp: "Interpreter", frame: Frame, ir: HighLevelCall, in_try: bool
) -> list[Value]:
    target = ir.function
    if not isinstance(target, Function | StateVariable):
        raise Unsupported(f"external call to {target}")
    destination = interp.read(frame, ir.destination)
    if isinstance(destination, bool) or not isinstance(destination, int):
        raise Unsupported(f"external call destination {destination!r}")
    name, params, returns = _signature_types(target)
    args = [interp.materialize(frame.storage, arg) for arg in _arguments(interp, frame, ir)]
    data = selector_of(name, params) + abi_encode(args, params)
    if interp.world.code_at(destination) is None:
        raise Revert(b"", "call to an account without code")
    message = Message(
        frame.instance.address, _value_of(interp, frame, ir.call_value), data, frame.message.origin
    )
    success, output = interp.message_call(message, destination)
    if not success:
        raise CalleeReverted(output) if in_try else Revert(output, "callee reverted")
    try:
        return abi_decode(output, returns)
    except Unsupported:
        raise
    except Exception:
        raise Revert(b"", "malformed return data")


def _high_level_call(interp: "Interpreter", frame: Frame, ir: Operation) -> None:
    assert isinstance(ir, HighLevelCall)
    if isinstance(ir, LibraryCall):
        _library_call(interp, frame, ir)
        return
    results = _external_call(interp, frame, ir, ir.node.type is NodeType.TRY)
    write_results(interp, frame, ir.lvalue, results)


def _low_level_call(interp: "Interpreter", frame: Frame, ir: Operation) -> None:
    assert isinstance(ir, LowLevelCall)
    kind = str(ir.function_name)
    if kind not in ("call", "staticcall", "delegatecall"):
        raise Unsupported(f"low-level {ir.function_name}")
    args = _arguments(interp, frame, ir)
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
        success, output = interp.message_call(message, destination)
    if isinstance(ir.lvalue, TupleVariable):
        interp.write(frame, ir.lvalue, (success, BytesValue(output)))
    elif ir.lvalue is not None:
        interp.write(frame, ir.lvalue, success)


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
    elif ir.lvalue is not None:
        interp.write(frame, ir.lvalue, success)


def _new_contract(interp: "Interpreter", frame: Frame, ir: Operation) -> None:
    assert isinstance(ir, NewContract)
    from slither.slithir.interpreter.machine import create_address

    if ir.call_salt is not None:
        raise Unsupported("CREATE2 (salted contract creation)")
    contract = ir.contract_created
    params = _types(contract.constructor.parameters) if contract.constructor else []
    args = [interp.materialize(frame.storage, a) for a in _arguments(interp, frame, ir)]
    args = abi_decode(abi_encode(args, params), params)
    creator = frame.instance.address
    nonce = interp.world.nonces.get(creator, 1)
    interp.world.nonces[creator] = nonce + 1
    address = create_address(creator, nonce)
    value = _value_of(interp, frame, ir.call_value)
    success, output = interp.create(
        contract, args, Message(creator, value, b"", frame.message.origin), address
    )
    if not success:
        if ir.node.type is NodeType.TRY:
            raise CalleeReverted(output)
        raise Revert(output, "contract creation failed")
    interp.write(frame, ir.lvalue, address)


# Events ------------------------------------------------------------------------------------


def _find_event(frame: Frame, ir: EventCall, args: list[Value]) -> Event:
    name = str(ir.name).split(".")[-1]
    candidates: list[Event] = []
    function = frame.function
    if isinstance(function, FunctionContract):
        candidates += function.contract.events
    candidates += frame.instance.contract.events
    candidates += list(function.compilation_unit.events_top_level)
    matching = [e for e in candidates if e.name == name and len(e.elems) == len(args)]
    if not matching:
        raise Unsupported(f"event {ir.name} not found")
    return matching[0]


def _event_call(interp: "Interpreter", frame: Frame, ir: Operation) -> None:
    assert isinstance(ir, EventCall)
    args = [interp.materialize(frame.storage, a) for a in _arguments(interp, frame, ir)]
    event = _find_event(frame, ir, args)
    types = _types(event.elems)
    topics = [keccak(text=signature(event.name, types))]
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


def _source(item: Node | Variable) -> tuple[int, str]:
    mapping = item.source_mapping
    if mapping is None:
        raise Unsupported(f"{item} has no source mapping")
    return mapping.start, mapping.content


def _catch_kind(clause: Node) -> str:
    text = " ".join(_source(clause)[1].split())
    for kind in ("Error", "Panic"):
        if text.startswith(f"catch {kind}(") or text.startswith(f"catch {kind} ("):
            return kind
    if text.startswith("catch"):
        return "any"
    return "success"


def _catch_parameter(frame: Frame, clause: Node) -> LocalVariable | None:
    start, content = _source(clause)
    header_end = start + content.find("{")
    for var in frame.function.local_variables:
        if start <= _source(var)[0] < header_end:
            return var
    return None


def _decode_catch(kind: str, data: bytes) -> Value | None:
    """The value bound by a matching catch clause, or None when it does not match."""
    from eth_abi.abi import decode

    if kind == "any":
        return BytesValue(data)
    selector = ERROR_SELECTOR if kind == "Error" else PANIC_SELECTOR
    if data[:4] != selector:
        return None
    try:
        decoded = decode(["bytes" if kind == "Error" else "uint256"], data[4:])[0]
    except Exception:
        return None
    return BytesValue(decoded, True) if isinstance(decoded, bytes) else int(decoded)


def run_try(interp: "Interpreter", frame: Frame, node: Node) -> Node | None:
    clauses = [son for son in node.sons if son.type is NodeType.CATCH]
    if not clauses:
        raise InterpreterError("try statement without clauses")
    try:
        for ir in node.irs:
            interp.execute(frame, ir)
    except CalleeReverted as failure:
        handlers = sorted(
            clauses[1:], key=lambda c: ["Error", "Panic", "any"].index(_catch_kind(c))
        )
        for clause in handlers:
            value = _decode_catch(_catch_kind(clause), failure.data)
            if value is None:
                continue
            parameter = _catch_parameter(frame, clause)
            if parameter is not None:
                interp.write(frame, parameter, value)
            return clause
        raise Revert(failure.data, "no catch clause matched")
    return clauses[0]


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
}
