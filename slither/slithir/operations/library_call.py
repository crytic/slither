from slither.core.declarations import Function, SolidityVariable
from slither.core.variables import Variable
from slither.slithir.operations.high_level_call import HighLevelCall
from slither.core.declarations.contract import Contract
from slither.slithir.variables.constant import Constant


class LibraryCall(HighLevelCall):
    """
    High level message call
    """

    __slots__ = ()

    @property
    def function(self) -> Function | None:
        """The library function called, None until the IR conversion resolves it"""
        return self.called_function

    # Development function, to be removed once the code is stable
    def _check_destination(self, destination: Variable | SolidityVariable | Contract) -> None:
        assert isinstance(destination, Contract)

    def can_reenter(self, callstack: list[Function | Variable] | None = None) -> bool:
        """
        Must be called after slithIR analysis pass
        :return: bool
        """
        if self.is_static_call():
            return False
        function = self.function
        # A getter on a library variable (or an unresolved target) cannot reenter
        if function is None:
            return False
        # In case of recursion, return False
        callstack_local = [] if callstack is None else callstack
        if function in callstack_local:
            return False
        callstack_local = callstack_local + [function]
        return function.can_reenter(callstack_local)

    def __str__(self) -> str:
        gas = ""
        if self.call_gas:
            gas = f"gas:{self.call_gas}"
        arguments = []
        if self.arguments:
            arguments = self.arguments
        if not self.lvalue:
            lvalue = ""
        elif isinstance(self.lvalue.type, (list,)):
            lvalue = f"{self.lvalue}({','.join(str(x) for x in self.lvalue.type)}) = "
        else:
            lvalue = f"{self.lvalue}({self.lvalue.type}) = "
        txt = "{}LIBRARY_CALL, dest:{}, function:{}, arguments:{} {}"

        function_name: Constant | str = self.function_name
        if self.function is not None:
            function_name = self.function.canonical_name
        return txt.format(
            lvalue,
            self.destination,
            function_name,
            [str(x) for x in arguments],
            gas,
        )
