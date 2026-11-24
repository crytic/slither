from slither.slithir.operations.call import Call
from slither.slithir.utils.utils import CallArgumentValue, LVALUE
from slither.slithir.operations.lvalue import OperationWithLValue

from slither.slithir.utils.utils import is_valid_lvalue

from slither.core.declarations.structure import Structure
from slither.core.variables.variable import Variable
from slither.slithir.variables.temporary import TemporaryVariable
from slither.slithir.variables.temporary_ssa import TemporaryVariableSSA


class NewStructure(Call, OperationWithLValue):
    def __init__(
        self,
        structure: Structure,
        lvalue: LVALUE,
        names: list[str] | None = None,
    ) -> None:
        """
        #### Parameters
        names -
            For calls of the form f({argName1 : arg1, ...}), the names of parameters listed in call order.
            Otherwise, None.
        """
        super().__init__(names=names)
        assert isinstance(structure, Structure)
        assert is_valid_lvalue(lvalue)
        self._structure = structure
        # todo create analyze to add the contract instance
        self._lvalue = lvalue

    @property
    def read(self) -> list[CallArgumentValue]:
        return self._unroll(self.arguments)

    @property
    def structure(self) -> Structure:
        return self._structure

    @property
    def structure_name(self) -> str:
        return self.structure.name

    def __str__(self) -> str:
        args = [str(a) for a in self.arguments]
        lvalue = self.lvalue
        assert lvalue is not None
        return f"{lvalue}({lvalue.type}) = new {self.structure_name}({','.join(args)})"
