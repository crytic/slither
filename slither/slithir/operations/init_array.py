from collections.abc import Iterable

from slither.core.declarations.solidity_variables import SolidityVariable
from slither.core.variables.variable import Variable
from slither.slithir.operations.lvalue import OperationWithLValue
from slither.slithir.utils.utils import is_valid_rvalue, CallArgument, CallArgumentValue, LVALUE


class InitArray(OperationWithLValue):
    __slots__ = ("_init_values",)

    def __init__(self, init_values: list[CallArgument], lvalue: LVALUE) -> None:
        # init_values can be an array of n dimension
        # reduce was removed in py3
        super().__init__()

        def reduce(xs: Iterable[object]) -> bool:
            result = True
            for i in xs:
                result = result and bool(i)
            return result

        def check(elem: object) -> bool:
            if isinstance(elem, (list,)):
                return reduce(elem)
            return is_valid_rvalue(elem)

        assert check(init_values)
        self._init_values = init_values
        self._lvalue = lvalue

    @property
    def read(self) -> list[CallArgumentValue]:
        return self._unroll(self.init_values)

    @property
    def init_values(self) -> list[CallArgument]:
        """
        The values, as nested lists for n-dimension arrays
        """
        return list(self._init_values)

    def __str__(self) -> str:
        def convert(elem: object) -> str:
            if isinstance(elem, (list,)):
                return str([convert(x) for x in elem])
            if isinstance(elem, (Variable, SolidityVariable)):
                return f"{elem}({elem.type})"
            return str(elem)

        init_values = convert(self.init_values)
        lvalue = self.lvalue
        assert lvalue is not None
        return f"{lvalue}({lvalue.type}) = {init_values}"
