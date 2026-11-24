from slither.core.variables.local_variable_init_from_tuple import LocalVariableInitFromTuple
from slither.solc_parsing.ast import nodes as n
from slither.solc_parsing.variables.local_variable import local_variable_location
from slither.solc_parsing.variables.variable_declaration import VariableDeclarationSolc


class LocalVariableInitFromTupleSolc(VariableDeclarationSolc):
    def __init__(
        self, variable: LocalVariableInitFromTuple, declaration: n.VariableDeclaration, index: int
    ) -> None:
        # The variable is initialized by an assignment of the whole tuple, created separately
        super().__init__(variable, declaration)
        variable.tuple_index = index

    @property
    def underlying_variable(self) -> LocalVariableInitFromTuple:
        # Todo: Not sure how to overcome this with mypy
        assert isinstance(self._variable, LocalVariableInitFromTuple)
        return self._variable

    def _analyze_variable_attributes(self, declaration: n.VariableDeclaration) -> None:
        self.underlying_variable.set_location(local_variable_location(declaration))
        super()._analyze_variable_attributes(declaration)
