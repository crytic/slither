from dataclasses import dataclass
from typing import TYPE_CHECKING

from slither.core.expressions.expression import Expression

if TYPE_CHECKING:
    from slither.core.declarations.function import Function


@dataclass(frozen=True, slots=True, eq=False)
class CallOptions:
    """The options of a call, written {gas: , value: , salt: } or, before Solidity 0.7.0,
    .gas() and .value()"""

    value: Expression | None = None
    gas: Expression | None = None
    salt: Expression | None = None
    # The options written .value() or .gas(), in the order written
    members: tuple[tuple[str, Expression], ...] = ()


NO_OPTIONS = CallOptions()


class CallExpression(Expression):
    """
    called: the expression denoting the function to be called
    type_call: a string formatting of the called function's return type
    names: for calls with named fields, the fields in call order (None otherwise)

    binds_option: `f.value(v)` or `f.gas(g)` not called: the function value f, with an
    option set.

    calls_function_value: the call is an internal call through a function value computed by
    the callee expression, as in `f()(x)` or `s.fp(x)`.

    attached_function: the function attached with `using for` that `r().f(x)` calls, with
    `r()` as its first argument.

    solc's legacy code generator evaluates the arguments before such callees when the call is
    internal (see slither/visitors/slithir/evaluation_order.py).

    declared_names: for a call with named arguments, the parameter names in declaration order
    (None when unknown). solc's legacy code generator evaluates named arguments in this order,
    via-IR in the order of the call.
    """

    __slots__ = (
        "arguments",
        "attached_function",
        "binds_option",
        "called",
        "calls_function_value",
        "declared_names",
        "names",
        "options",
        "type_call",
    )

    def __init__(
        self,
        called: Expression,
        arguments: list[Expression],
        type_call: str,
        names: list[str] | None = None,
        options: CallOptions = NO_OPTIONS,
    ) -> None:
        assert isinstance(called, Expression)
        assert (names is None) or isinstance(names, list)
        super().__init__()
        self.called = called
        self.arguments = arguments
        self.type_call = type_call
        self.names = names
        self.options = options
        self.binds_option = False
        self.calls_function_value = False
        self.attached_function: Function | None = None
        self.declared_names: list[str] | None = None

    def __str__(self) -> str:
        txt = str(self.called)
        options = self.options
        if options.members:
            txt += "".join(f".{name}({value})" for name, value in options.members)
        elif options.gas or options.value:
            gas = f"gas: {options.gas}" if options.gas else ""
            value = f"value: {options.value}" if options.value else ""
            salt = f"salt: {options.salt}" if options.salt else ""
            if gas or value or salt:
                written = [gas, value, salt]
                txt += "{" + ",".join([o for o in written if o != ""]) + "}"
        args = (
            "{"
            + ",".join([f"{n}:{a!s}" for (a, n) in zip(self.arguments, self.names, strict=False)])
            + "}"
            if self.names is not None
            else ",".join([str(a) for a in self.arguments])
        )
        return txt + "(" + args + ")"


class VyperCall(CallExpression):
    """A Vyper call with the options Solidity has no syntax for.

    skip_contract_check: an external call that does not check that the callee has code.
    default_return_value: the value of an external call that returns no data.
    max_outsize: raw_call returns at most max_outsize bytes of the returned data.
    revert_on_failure: False when raw_create(..., revert_on_failure=False) and the other
    creation builtins return empty(address) on failure.
    """

    __slots__ = ("default_return_value", "max_outsize", "revert_on_failure", "skip_contract_check")

    def __init__(
        self,
        called: Expression,
        arguments: list[Expression],
        type_call: str,
        options: CallOptions = NO_OPTIONS,
        *,
        skip_contract_check: bool = False,
        default_return_value: Expression | None = None,
        max_outsize: int | None = None,
        revert_on_failure: bool = True,
    ) -> None:
        super().__init__(called, arguments, type_call, options=options)
        self.skip_contract_check = skip_contract_check
        self.default_return_value = default_return_value
        self.max_outsize = max_outsize
        self.revert_on_failure = revert_on_failure
