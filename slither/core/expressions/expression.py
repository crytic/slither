from slither.core.source_mapping.source_mapping import SourceMapping


class Expression(SourceMapping):
    def __init__(self) -> None:
        super().__init__()
        self._is_lvalue = False
        # The type solc gives the expression (typeDescriptions.typeString), None when unknown
        self.type_string: str | None = None

    @property
    def is_lvalue(self) -> bool:
        return self._is_lvalue

    def set_lvalue(self) -> None:
        self._is_lvalue = True
