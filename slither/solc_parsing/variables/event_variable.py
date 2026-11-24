from slither.core.variables.event_variable import EventVariable
from slither.solc_parsing.ast import nodes as n
from slither.solc_parsing.variables.variable_declaration import VariableDeclarationSolc


class EventVariableSolc(VariableDeclarationSolc):
    def __init__(self, variable: EventVariable, declaration: n.VariableDeclaration):
        super().__init__(variable, declaration)

    @property
    def underlying_variable(self) -> EventVariable:
        # Todo: Not sure how to overcome this with mypy
        assert isinstance(self._variable, EventVariable)
        return self._variable

    def _analyze_variable_attributes(self, declaration: n.VariableDeclaration) -> None:
        if declaration.indexed is not None:
            self.underlying_variable.indexed = declaration.indexed
        super()._analyze_variable_attributes(declaration)
