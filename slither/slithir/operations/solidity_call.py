from collections.abc import Sequence

from slither.core.declarations.solidity_variables import SolidityFunction
from slither.core.solidity_types.type import Type
from slither.slithir.operations.call import Call
from slither.slithir.utils.utils import CallArgumentValue, LVALUE
from slither.core.variables.variable import Variable
from slither.slithir.operations.lvalue import OperationWithLValue


class SolidityCall(Call, OperationWithLValue[Variable | None]):
    __slots__ = (
        "_function",
        "_nbr_arguments",
        "_type_call",
        "call_salt",
        "call_value",
        "revert_on_failure",
    )

    def __init__(
        self,
        function: SolidityFunction,
        nbr_arguments: int,
        result: LVALUE | None,
        type_call: str | Sequence[Type],
        names: list[str] | None = None,
    ) -> None:
        assert isinstance(function, SolidityFunction)
        super().__init__(names)
        self._function = function
        self._nbr_arguments = nbr_arguments
        self._type_call = type_call
        self._lvalue = result
        # The options of Vyper's contract creation builtins (raw_create, create_copy_of...)
        self.call_value: CallArgumentValue | None = None
        self.call_salt: CallArgumentValue | None = None
        # raw_create(..., revert_on_failure=False) returns empty(address) on failure
        self.revert_on_failure = True

    @property
    def read(self) -> list[CallArgumentValue]:
        options = [o for o in (self.call_value, self.call_salt) if o is not None]
        return self._unroll(self.arguments) + options

    @property
    def function(self) -> SolidityFunction:
        return self._function

    @property
    def nbr_arguments(self) -> int:
        return self._nbr_arguments

    @property
    def type_call(self) -> str | Sequence[Type]:
        return self._type_call

    def __str__(self) -> str:
        if (
            self.function == SolidityFunction("abi.decode()")
            and len(self.arguments) == 2
            and isinstance(self.arguments[1], list)
        ):
            args = (
                str(self.arguments[0]) + "(" + ",".join([str(a) for a in self.arguments[1]]) + ")"
            )
        else:
            args = ",".join([str(a) for a in self.arguments])

        lvalue = ""
        if self.lvalue:
            if isinstance(self.lvalue.type, (list,)):
                lvalue = f"{self.lvalue}({','.join(str(x) for x in self.lvalue.type)}) = "
            else:
                lvalue = f"{self.lvalue}({self.lvalue.type}) = "
        options = ""
        if self.call_value is not None:
            options += f" value:{self.call_value}"
        if self.call_salt is not None:
            options += f" salt:{self.call_salt}"
        return lvalue + f"SOLIDITY_CALL {self.function.full_name}({args}){options}"
