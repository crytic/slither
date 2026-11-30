"""Execution of the SSA form of SlithIR (block-argument SSA).

A frame in SSA mode runs `node.irs_ssa` and gives every SSA version a value of its own:

- a version of a local variable holds the value it was defined with. Version 0 is the argument
  of a parameter and the zero value of other locals (a declaration without value resets a local
  to version 0);
- a version of a state variable records the storage value when it is defined. Reading it checks
  that the storage still holds that value: a read of a stale version is an SSA bug;
- block parameters are bound on the edges (`Node.ssa_jump_args`);
- the parameters of the entry node are the function's parameters (version 0, the arguments) and
  the state variables it reads (from storage);
- the results of an operation (`Operation.ssa_results`): a weak update through a reference
  keeps the object the previous version holds (defined before the operation, which writes
  into it), and the state versions a call or a placeholder defines are read back from storage
  once it returns.

Any use of a version without a reaching definition raises `SSAError`.
"""

from typing import TYPE_CHECKING

from slither.core.cfg.node import Node
from slither.core.solidity_types.type import Type
from slither.core.variables.local_variable import LocalVariable
from slither.slithir.interpreter.errors import SSAError
from slither.slithir.interpreter.frame import Frame
from slither.slithir.interpreter.values import StorageRef, Value
from slither.slithir.operations import Operation, OperationWithLValue, ResultKind
from slither.slithir.variables.local_variable import LocalIRVariable
from slither.slithir.variables.state_variable import StateIRVariable

if TYPE_CHECKING:
    from slither.slithir.interpreter.interpreter import Interpreter

SSAVariable = LocalIRVariable | StateIRVariable
VersionKey = tuple[object, str, int]


def version_key(var: SSAVariable) -> VersionKey:
    """The identity of a version: its variable (a family for storage placeholders) and index."""
    if isinstance(var, StateIRVariable):
        return (var.canonical_name, "", var.index)
    return (var.non_ssa_version, var.name or "", var.index)


def _describe(frame: Frame, var: SSAVariable) -> str:
    return f"{var.name}_{var.index} in {frame.function.canonical_name}"


def _initial_local(interp: "Interpreter", frame: Frame, var: LocalIRVariable) -> Value:
    """Version 0: the argument of a parameter, the zero value of other locals."""
    base = var.non_ssa_version
    if base in frame.arguments:
        value = frame.arguments[base]
    else:
        value = interp.initial_local(base)
    # Memory values are objects: later versions (weak updates) must share this one
    frame.versions[version_key(var)] = value
    return value


def _lookup_local(interp: "Interpreter", frame: Frame, var: LocalIRVariable) -> Value | None:
    key = version_key(var)
    if key in frame.versions:
        return frame.versions[key]
    if var.index == 0:
        return _initial_local(interp, frame, var)
    return None


def read_version(interp: "Interpreter", frame: Frame, var: SSAVariable) -> Value:
    if isinstance(var, StateIRVariable):
        return _read_state(interp, frame, var)
    value = _lookup_local(interp, frame, var)
    if value is None:
        raise SSAError(f"{_describe(frame, var)} is read without a reaching definition")
    return value


def _read_state(interp: "Interpreter", frame: Frame, var: StateIRVariable) -> Value:
    if var.non_ssa_version.is_constant:
        # Evaluated where it is read (see Interpreter.read_constant), it has no versions
        return interp.read_constant(frame, var.non_ssa_version)
    current = interp.read_state(frame, var.non_ssa_version)
    key = version_key(var)
    if key not in frame.versions:
        raise SSAError(f"{_describe(frame, var)} is read without a reaching definition")
    recorded = frame.versions[key]
    if not isinstance(current, StorageRef) and recorded != current:
        raise SSAError(
            f"{_describe(frame, var)} holds {recorded!r} but the storage holds {current!r}: "
            "a definition of the state variable is missing"
        )
    return current


def _set_local(frame: Frame, var: LocalIRVariable, value: Value) -> None:
    frame.versions[version_key(var)] = value
    base = var.non_ssa_version
    if var.name == base.name:
        # The latest value of each variable gives the named returns at the end of the function
        frame.variables[base] = value


def write_raw(frame: Frame, var: LocalIRVariable, value: Value) -> None:
    """Define the version `var` with `value` as it is (a word assembly assigned)."""
    _set_local(frame, var, value)


def record_state(interp: "Interpreter", frame: Frame, var: StateIRVariable) -> None:
    if not var.non_ssa_version.is_constant:
        frame.versions[version_key(var)] = interp.read_state(frame, var.non_ssa_version)


def continue_with_latest(interp: "Interpreter", frame: Frame) -> None:
    """A body run again from a placeholder by the legacy code generator starts from the latest
    values of the parameters and return variables, not from their entry versions: the CFG has
    no edge from the end of the body back to its start."""
    function = frame.function
    latest = {
        var: frame.variables[var]
        for var in [*function.parameters, *function.returns]
        if var in frame.variables
    }
    for var, value in latest.items():
        frame.versions[(var, var.name or "", 0)] = value
        if var in frame.arguments:
            frame.arguments[var] = value


def storage_changed(interp: "Interpreter", frame: Frame) -> None:
    """Record the storage in every state version, after code outside the frame changed it.

    A constructor stops after its base constructor calls, whose arguments it evaluates, and
    resumes once the base constructors ran: the state versions those calls define (and the
    ones before them, which are no longer read) hold the storage the bases left.
    """
    variables = {
        v.canonical_name: v for v in frame.instance.contract.state_variables if not v.is_constant
    }
    for key in list(frame.versions):
        name = key[0]
        if isinstance(name, str) and name in variables:
            frame.versions[key] = interp.read_state(frame, variables[name])


def write_version(
    interp: "Interpreter",
    frame: Frame,
    var: SSAVariable,
    value: Value,
    source: Type | None = None,
) -> None:
    if isinstance(var, StateIRVariable):
        interp.write_state(frame, var.non_ssa_version, value, source)
        record_state(interp, frame, var)
        return
    _set_local(frame, var, interp.local_value(frame, var.non_ssa_version, value))


def reset_declared(frame: Frame, var: LocalVariable) -> None:
    """A declaration without value: version 0 is a fresh zero value again (loops)."""
    frame.versions.pop((var, var.name or "", 0), None)


def before_operation(interp: "Interpreter", frame: Frame, ir: Operation) -> None:
    """A weak update defines the new version of the variable `ir` writes through a reference
    before `ir` runs: it keeps the object the previous version holds, which `ir` writes."""
    for result in ir.ssa_results:
        if result.kind is ResultKind.WEAK and isinstance(result.lvalue, LocalIRVariable):
            _set_local(frame, result.lvalue, read_version(interp, frame, result.previous))


def after_operation(interp: "Interpreter", frame: Frame, ir: Operation) -> None:
    """Record the storage value of the state versions `ir` defines (writes, deletes, calls),
    and define the versions of the locals a write through a storage pointer may alias."""
    if isinstance(ir, OperationWithLValue) and isinstance(ir.lvalue, StateIRVariable):
        record_state(interp, frame, ir.lvalue)
    record_results(interp, frame, ir)


def record_results(interp: "Interpreter", frame: Frame, ir: Operation) -> None:
    for result in ir.ssa_results:
        lvalue = result.lvalue
        if isinstance(lvalue, StateIRVariable):
            record_state(interp, frame, lvalue)
        elif result.kind is ResultKind.ALIAS:
            _set_local(frame, lvalue, read_version(interp, frame, result.previous))


def _argument(interp: "Interpreter", frame: Frame, arg: SSAVariable) -> Value | None:
    if isinstance(arg, StateIRVariable):
        return frame.versions.get(version_key(arg))
    return _lookup_local(interp, frame, arg)


def bind_entry(interp: "Interpreter", frame: Frame, node: Node) -> None:
    """The state variables at entry hold the storage (the parameters are version 0)."""
    for param in node.ssa_block_params:
        if isinstance(param, StateIRVariable):
            record_state(interp, frame, param)


def bind_block_arguments(interp: "Interpreter", frame: Frame, pred: Node, node: Node) -> None:
    """Pass the jump arguments of the edge `pred -> node` to the block parameters of `node`."""
    params = node.ssa_block_params
    if not params:
        return
    args = pred.ssa_jump_args(node)
    if args is None or len(args) != len(params):
        raise SSAError(
            f"edge {pred} -> {node} of {frame.function.canonical_name} passes {args} "
            f"for the block parameters {[p.name for p in params]}"
        )
    values = [_argument(interp, frame, arg) for arg in args]
    for param, value in zip(params, values, strict=True):
        if value is None:
            # No definition reaches the argument: the parameter is dead on this path
            frame.versions.pop(version_key(param), None)
        elif isinstance(param, StateIRVariable):
            frame.versions[version_key(param)] = value
        else:
            _set_local(frame, param, value)
