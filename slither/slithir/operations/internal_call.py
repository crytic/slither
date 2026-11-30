from typing import TYPE_CHECKING

from slither.core.declarations import Modifier
from slither.core.declarations.function import Function
from slither.core.declarations.function_contract import FunctionContract
from slither.slithir.operations.call import Call
from slither.slithir.utils.utils import CallArgumentValue, LVALUE
from slither.core.variables.variable import Variable
from slither.slithir.operations.lvalue import OperationWithLValue
from slither.slithir.variables.constant import Constant

if TYPE_CHECKING:
    from slither.core.declarations.dispatch import DispatchSite


class InternalCall(Call, OperationWithLValue[Variable | None]):
    __slots__ = (
        "_contract_name",
        "_dispatch",
        "_function",
        "_function_name",
        "_nbr_arguments",
        "_type_call",
    )

    def __init__(
        self,
        function: Function | tuple[str | Constant, str],
        nbr_arguments: int,
        result: LVALUE | None,
        type_call: str,
        names: list[str] | None = None,
    ) -> None:
        """
        #### Parameters
        names -
            For calls of the form f({argName1 : arg1, ...}), the names of parameters listed in call order.
            Otherwise, None.
        """
        super().__init__(names=names)
        self._contract_name = ""
        if isinstance(function, Function):
            self._function: Function | None = function
            self._function_name = function.name
            if isinstance(function, FunctionContract):
                self._contract_name = function.contract_declarer.name
        else:
            self._function = None
            function_name, self._contract_name = function
            # The name can be the Constant of a member access (C.f); a Constant compares and
            # hashes as its value
            self._function_name = str(function_name)
        self._nbr_arguments = nbr_arguments
        self._type_call = type_call
        self._lvalue = result
        self._dispatch: DispatchSite | None = None

    @property
    def read(self) -> list[CallArgumentValue]:
        return list(self._unroll(self.arguments))

    @property
    def function(self) -> Function | None:
        return self._function

    @function.setter
    def function(self, f: Function | None) -> None:
        self._function = f
        if isinstance(f, Function):
            # Keep the names consistent with the resolved target
            self._function_name = f.name
            self._contract_name = (
                f.contract_declarer.name if isinstance(f, FunctionContract) else ""
            )

    @property
    def dispatch(self) -> "DispatchSite | None":
        """The binding-invariant form of the target (slither.core.declarations.dispatch): None
        for a target that is the same in every contract (a free or library function)."""
        return self._dispatch

    @dispatch.setter
    def dispatch(self, site: "DispatchSite | None") -> None:
        self._dispatch = site

    @property
    def function_name(self) -> str:
        return self._function_name

    @property
    def contract_name(self) -> str:
        return self._contract_name

    @property
    def nbr_arguments(self) -> int:
        return self._nbr_arguments

    @property
    def type_call(self) -> str:
        return self._type_call

    @property
    def is_modifier_call(self) -> bool:
        """
        Check if the destination is a modifier
        :return: bool
        """
        return isinstance(self.function, Modifier)

    def __str__(self) -> str:
        args = [str(a) for a in self.arguments]
        if not self.lvalue:
            lvalue = ""
        elif isinstance(self.lvalue.type, (list,)):
            lvalue = f"{self.lvalue}({','.join(str(x) for x in self.lvalue.type)}) = "
        else:
            lvalue = f"{self.lvalue}({self.lvalue.type}) = "
        if self.is_modifier_call:
            txt = "{}MODIFIER_CALL, {}({})"
        else:
            txt = "{}INTERNAL_CALL, {}({})"
        if self.function is not None:
            function_name = self.function.canonical_name
        elif self.contract_name:
            # Not yet resolved
            function_name = f"{self.contract_name}.{self.function_name}"
        else:
            function_name = self.function_name
        return txt.format(lvalue, function_name, ",".join(args))
