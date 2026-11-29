from typing import Any

from slither.core.expressions.expression import Expression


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
        # gas and value are only available if the syntax is {gas: , value: }
        # For the .gas().value(), the member are considered as function call
        # And converted later to the correct info (convert.py)
        self._gas: Expression | None = None
        self._value: Expression | None = None
        self._salt: Expression | None = None
        # Options of Vyper's external calls: no check that the callee has code, and the value of
        # a call that returns no data
        self.skip_contract_check = False
        self.default_return_value: Expression | None = None
        # Vyper's raw_call returns at most max_outsize bytes of the returned data
        self.max_outsize: int | None = None

    @property
    def names(self) -> list[str] | None:
        """
        For calls with named fields, list fields in call order.
        For calls without named fields, None.
        """
        return self._names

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
        if self.call_gas or self.call_value:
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
