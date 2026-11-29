from typing import TYPE_CHECKING

from slither.core.declarations import Enum
from slither.core.declarations.top_level import TopLevel

if TYPE_CHECKING:
    from slither.core.declarations.using_for_top_level import UsingForTopLevel
    from slither.core.scope.scope import FileScope


class EnumTopLevel(Enum, TopLevel):
    def __init__(
        self, name: str, canonical_name: str, values: list[str], scope: "FileScope"
    ) -> None:
        super().__init__(name, canonical_name, values)
        self.file_scope: FileScope = scope
        # "using L for T global" directives of this type, which apply wherever T is used
        self.global_using_for: list[UsingForTopLevel] = []
