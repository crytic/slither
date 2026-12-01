"""
Bindings and the calls they make.

A binding is a function or modifier together with the contract it is reached in: a function
declared in D runs in every contract inheriting D, and what its calls reach depends on that
contract (`slither.core.declarations.dispatch`). `Contract.functions` and
`Contract.modifiers` list the bindings of a contract; a top level function is its own
binding. `binding.function` is the declaration and `binding.contract` the contract.

The calls of a binding are `Call`s, each with what it reaches in the binding's contract:

- INTERNAL: an internal call, to the dispatched binding (a top level function: itself);
- EXTERNAL: a message call to a contract (`this.f()` included), to the function called or to
  the state variable whose getter is called;
- LIBRARY: a call to a library function, to the library's binding;
- DELEGATE: a low level `delegatecall` or `callcode` (no target);
- LOW_LEVEL: a low level `call` or `staticcall` (no target);
- BUILTIN: a Solidity or Yul builtin, to its `SolidityFunction`;
- DYNAMIC: a call through a function value (no target).

Sending or transferring ether and creating a contract are not calls here.
"""

from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING

from slither.core.declarations.contract import Contract
from slither.core.declarations.dispatch import DispatchSite, resolve_bound
from slither.core.declarations.function import Function
from slither.core.declarations.function_contract import FunctionContract
from slither.core.declarations.solidity_variables import SolidityFunction, SolidityVariable
from slither.core.solidity_types import ContractType
from slither.core.variables.state_variable import StateVariable
from slither.slithir.operations import (
    HighLevelCall,
    InternalCall,
    InternalDynamicCall,
    LibraryCall,
    LowLevelCall,
    Operation,
    SolidityCall,
)

if TYPE_CHECKING:
    from slither.core.cfg.node import Node

CallOperation = InternalCall | HighLevelCall | LowLevelCall | SolidityCall | InternalDynamicCall
CallTarget = Function | StateVariable | SolidityFunction


class CallKind(Enum):
    INTERNAL = "internal"
    EXTERNAL = "external"
    LIBRARY = "library"
    DELEGATE = "delegate"
    LOW_LEVEL = "low_level"
    BUILTIN = "builtin"
    DYNAMIC = "dynamic"


_DELEGATING = frozenset({"delegatecall", "callcode"})


@dataclass(frozen=True, slots=True, eq=False)
class Call:
    """A call `operation` of `caller` (a binding), at `node`, of the given kind."""

    operation: CallOperation
    node: "Node"
    caller: Function
    kind: CallKind

    @property
    def is_high_level(self) -> bool:
        """An external or a library call (a `HighLevelCall` operation)."""
        return self.kind is CallKind.EXTERNAL or self.kind is CallKind.LIBRARY

    @property
    def target(self) -> CallTarget | None:
        """The binding called (INTERNAL, LIBRARY, EXTERNAL to a function), the state variable
        whose getter is called (EXTERNAL), the builtin (BUILTIN), or None (DELEGATE,
        LOW_LEVEL, DYNAMIC, or a call whose callee is unknown)."""
        ir = self.operation
        if isinstance(ir, HighLevelCall):
            called = ir.called_function
            if called is None:
                return ir.called_getter
            if ir.dispatch is None:
                return called
            resolved = _resolve_in(self.caller, ir.dispatch)
            getter = _getter_override(self.caller, resolved)
            return resolved if getter is None else getter
        if isinstance(ir, InternalCall):
            return ir.function if ir.dispatch is None else _resolve_in(self.caller, ir.dispatch)
        if isinstance(ir, SolidityCall):
            return ir.function
        return None

    @property
    def inline_callee(self) -> Function | None:
        """The function an internal or library call runs on the caller's storage (its
        target); None for the other kinds. Modifiers are among them: invoking a modifier is
        an internal call."""
        if self.kind is not CallKind.INTERNAL and self.kind is not CallKind.LIBRARY:
            return None
        target = self.target
        return target if isinstance(target, Function) else None

    @property
    def target_contract(self) -> Contract | None:
        """The contract whose code runs: the library, the called contract (the caller's own
        for `this.f()`), the contract an internal callee is reached in; None otherwise."""
        ir = self.operation
        if isinstance(ir, HighLevelCall):
            return destination_contract(self.caller, ir)
        if isinstance(ir, InternalCall):
            target = self.target
            return target.contract if isinstance(target, FunctionContract) else None
        return None


def _resolve_in(caller: Function, site: DispatchSite) -> FunctionContract:
    """What site reaches when caller (a binding) runs it. The generated functions
    initializing state variables (slitherConstructorVariables, ...) run the initializers of
    the inherited variables as they are bound in the contract declaring each variable."""
    if not isinstance(caller, FunctionContract):
        return resolve_bound(site, None)
    if caller.is_constructor_variables:
        return resolve_bound(site, site.declarer)
    return resolve_bound(site, caller.contract)


def _getter_override(caller: Function, resolved: FunctionContract) -> StateVariable | None:
    """The public state variable whose getter overrides resolved in caller's contract, for
    `this.x()` reaching it (dispatch sites resolve to functions only)."""
    if not isinstance(caller, FunctionContract):
        return None
    contract = caller.contract
    for base in [contract, *contract.inheritance]:
        if base is resolved.contract_declarer:
            return None
        for variable in base.state_variables_declared:
            if variable.name == resolved.name and variable.visibility == "public":
                return variable
        if any(f.full_name == resolved.full_name for f in base.functions_declared):
            return None
    return None


def function_value(caller: Function, node: "Node", value: Function) -> Function:
    """The function a function value of the body of caller (a binding) at node reaches in
    caller: what its dispatch site resolves to, value itself without a site."""
    site = node.dispatch_sites.get(value)
    return value if site is None else _resolve_in(caller, site)


def destination_contract(caller: Function, ir: HighLevelCall) -> Contract | None:
    """The contract a message call of caller reaches: the library of a library call, the
    caller's own contract for `this`, or the contract type of the destination. None when the
    destination is not a contract (for example `this` in a top level function)."""
    destination = ir.destination
    if isinstance(destination, Contract):
        return destination
    if destination == SolidityVariable("this"):
        return caller.contract if isinstance(caller, FunctionContract) else None
    dest_type = destination.type
    return dest_type.type if isinstance(dest_type, ContractType) else None


def call_of(caller: Function, ir: Operation) -> Call | None:
    """The call ir makes in caller (a binding), None if ir is not a call."""
    kind = _kind(ir)
    if kind is None:
        return None
    assert isinstance(ir, CallOperation)
    return Call(ir, ir.node, caller, kind)


def inline_callee(caller: Function, ir: Operation) -> Function | None:
    """`Call.inline_callee` of the call ir of caller (None if ir is not a call). It also takes
    the SSA copy of a call."""
    call = call_of(caller, ir)
    return None if call is None else call.inline_callee


def _kind(ir: Operation) -> CallKind | None:
    if isinstance(ir, LibraryCall):
        return CallKind.LIBRARY
    if isinstance(ir, HighLevelCall):
        return CallKind.EXTERNAL
    if isinstance(ir, InternalCall):
        return CallKind.INTERNAL
    if isinstance(ir, LowLevelCall):
        delegating = str(ir.function_name.value) in _DELEGATING
        return CallKind.DELEGATE if delegating else CallKind.LOW_LEVEL
    if isinstance(ir, SolidityCall):
        return CallKind.BUILTIN
    if isinstance(ir, InternalDynamicCall):
        return CallKind.DYNAMIC
    return None
