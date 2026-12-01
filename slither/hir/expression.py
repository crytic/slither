from slither.core.source_mapping.source_mapping import SourceMapping


class Expression(SourceMapping):
    __slots__ = ("is_lvalue", "type_string")

    def __init__(self) -> None:
        super().__init__()
        self.is_lvalue = False
        # The type solc gives the expression (typeDescriptions.typeString), None when unknown
        self.type_string: str | None = None
