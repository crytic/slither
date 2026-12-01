from slither.core.variables.data_location import DataLocation
from slither.core.variables.state_variable import StateVariable
from slither.solc_parsing.ast import nodes as n
from slither.solc_parsing.variables.variable_declaration import VariableDeclarationSolc


class StateVariableSolc(VariableDeclarationSolc):
    def __init__(self, variable: StateVariable, declaration: n.VariableDeclaration) -> None:
        super().__init__(variable, declaration)

    @property
    def underlying_variable(self) -> StateVariable:
        # Todo: Not sure how to overcome this with mypy
        assert isinstance(self._variable, StateVariable)
        return self._variable

    def _analyze_variable_attributes(self, declaration: n.VariableDeclaration) -> None:
        """
        Variable Location
        Can be default or transient
        """
        # Old solc versions do not report the location of state variables, which can only be
        # "default": the transient location was added in 0.8.28
        self.underlying_variable.set_location(
            DataLocation(declaration.storage_location or "default")
        )
        super()._analyze_variable_attributes(declaration)
