from slither.core.variables.function_type_variable import FunctionTypeVariable
from slither.solc_parsing.ast import nodes as n
from slither.solc_parsing.variables.variable_declaration import VariableDeclarationSolc


class FunctionTypeVariableSolc(VariableDeclarationSolc):
    def __init__(self, variable: FunctionTypeVariable, declaration: n.VariableDeclaration):
        super().__init__(variable, declaration)

    @property
    def underlying_variable(self) -> FunctionTypeVariable:
        # Todo: Not sure how to overcome this with mypy
        assert isinstance(self._variable, FunctionTypeVariable)
        return self._variable
