from slither.core.variables.structure_variable import StructureVariable
from slither.solc_parsing.ast import nodes as n
from slither.solc_parsing.variables.variable_declaration import VariableDeclarationSolc


class StructureVariableSolc(VariableDeclarationSolc):
    def __init__(self, variable: StructureVariable, declaration: n.VariableDeclaration):
        super().__init__(variable, declaration)

    @property
    def underlying_variable(self) -> StructureVariable:
        # Todo: Not sure how to overcome this with mypy
        assert isinstance(self._variable, StructureVariable)
        return self._variable
