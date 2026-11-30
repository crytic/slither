from typing import TYPE_CHECKING, Any

from slither.core.expressions.expression import Expression

if TYPE_CHECKING:
    from slither.core.declarations.function import Function


class CallExpression(Expression):
    def __init__(
        self,
        called: Expression,
        arguments: list[Any],
        type_call: str,
        names: list[str] | None = None,
    ) -> None:
        """
        #### Parameters
        called -
            The expression denoting the function to be called
        arguments -
            List of argument expressions
        type_call -
            A string formatting of the called function's return type
        names -
            For calls with named fields, list fields in call order.
            For calls without named fields, None.
        """
        assert isinstance(called, Expression)
        assert (names is None) or isinstance(names, list)
        super().__init__()
        self._called: Expression = called
        self._arguments: list[Expression] = arguments
        self._type_call: str = type_call
        self._names: list[str] | None = names
        # The options of the call, written {gas: , value: , salt: } or, before Solidity 0.7.0,
        # .gas() and .value()
        self._gas: Expression | None = None
        self._value: Expression | None = None
        self._salt: Expression | None = None
        # The options written .value() or .gas(), in the order written
        self.member_options: list[tuple[str, Expression]] = []
        # `f.value(v)` or `f.gas(g)` not called: the function value f, with an option set
        self.binds_option = False
        # See calls_function_value, attached_function and declared_names
        self.calls_function_value = False
        self.attached_function: Function | None = None
        self.declared_names: list[str] | None = None
        # Options of Vyper's external calls: no check that the callee has code, and the value of
        # a call that returns no data
        self.skip_contract_check = False
        self.default_return_value: Expression | None = None
        # Vyper's raw_call returns at most max_outsize bytes of the returned data
        self.max_outsize: int | None = None
        # Vyper's raw_create(..., revert_on_failure=False) returns empty(address) on failure
        self.revert_on_failure = True

    @property
    def names(self) -> list[str] | None:
        """
        For calls with named fields, list fields in call order.
        For calls without named fields, None.
        """
        return self._names

    # calls_function_value: the call is an internal call through a function value computed by
    # the callee expression, as in `f()(x)` or `s.fp(x)`.
    #
    # attached_function: the function attached with `using for` that `r().f(x)` calls, with `r()`
    # as its first argument.
    #
    # solc's legacy code generator evaluates the arguments before such callees when the call is
    # internal (see slither/visitors/slithir/evaluation_order.py).
    #
    # declared_names: for a call with named arguments, the parameter names in declaration order
    # (None when unknown). solc's legacy code generator evaluates named arguments in this order,
    # via-IR in the order of the call.

    @property
    def call_value(self) -> Expression | None:
        return self._value

    @call_value.setter
    def call_value(self, v: Expression | None) -> None:
        self._value = v

    @property
    def call_gas(self) -> Expression | None:
        return self._gas

    @call_gas.setter
    def call_gas(self, gas: Expression | None) -> None:
        self._gas = gas

    @property
    def call_salt(self) -> Expression | None:
        return self._salt

    @call_salt.setter
    def call_salt(self, salt: Expression | None) -> None:
        self._salt = salt

    @property
    def called(self) -> Expression:
        return self._called

    @property
    def arguments(self) -> list[Expression]:
        return self._arguments

    @property
    def type_call(self) -> str:
        return self._type_call

    def __str__(self) -> str:
        txt = str(self._called)
        if self.member_options:
            txt += "".join(f".{name}({value})" for name, value in self.member_options)
        elif self.call_gas or self.call_value:
            gas = f"gas: {self.call_gas}" if self.call_gas else ""
            value = f"value: {self.call_value}" if self.call_value else ""
            salt = f"salt: {self.call_salt}" if self.call_salt else ""
            if gas or value or salt:
                options = [gas, value, salt]
                txt += "{" + ",".join([o for o in options if o != ""]) + "}"
        args = (
            "{"
            + ",".join([f"{n}:{a!s}" for (a, n) in zip(self._arguments, self._names, strict=False)])
            + "}"
            if self._names is not None
            else ",".join([str(a) for a in self._arguments])
        )
        return txt + "(" + args + ")"
