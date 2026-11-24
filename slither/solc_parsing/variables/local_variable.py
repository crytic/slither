from slither.core.variables.local_variable import LocalVariable
from slither.solc_parsing.ast import nodes as n
from slither.solc_parsing.variables.variable_declaration import VariableDeclarationSolc


def local_variable_location(declaration: n.VariableDeclaration) -> str:
    """
    Variable Location
    Can be storage/memory or default
    """
    if declaration.storage_location is not None:
        return declaration.storage_location
    # Old solc versions do not report the location
    type_string = declaration.type_string or ""
    if "memory" in type_string:
        return "memory"
    if "storage" in type_string:
        return "storage"
    return "default"


class LocalVariableSolc(VariableDeclarationSolc):
    def __init__(
        self,
        variable: LocalVariable,
        declaration: n.VariableDeclaration,
        initial_value: n.Expression | None = None,
    ) -> None:
        super().__init__(variable, declaration, initial_value)

    @property
    def underlying_variable(self) -> LocalVariable:
        # Todo: Not sure how to overcome this with mypy
        assert isinstance(self._variable, LocalVariable)
        return self._variable

    def _analyze_variable_attributes(self, declaration: n.VariableDeclaration) -> None:
        self.underlying_variable.set_location(local_variable_location(declaration))
        super()._analyze_variable_attributes(declaration)
