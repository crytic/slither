from typing import TYPE_CHECKING

from slither.core.source_mapping.source_mapping import SourceMapping

if TYPE_CHECKING:
    from slither.core.scope.scope import FileScope


class Pragma(SourceMapping):
    def __init__(self, directive: list[str], scope: "FileScope") -> None:
        super().__init__()
        self._directive = directive
        self.scope: FileScope = scope
        self._pattern = "pragma"

    @property
    def directive(self) -> list[str]:
        """
        list(str)
        """
        return self._directive

    @property
    def version(self) -> str:
        return "".join(self.directive[1:])

    @property
    def name(self) -> str:
        return self.version

    @property
    def is_solidity_version(self) -> bool:
        if len(self._directive) > 0:
            return self._directive[0].lower() == "solidity"
        return False

    @property
    def is_abi_encoder_v2(self) -> bool:
        if len(self._directive) == 2:
            return self._directive[0] == "experimental" and self._directive[1] == "ABIEncoderV2"
        return False

    @property
    def abi_coder(self) -> int | None:
        """The ABI coder the pragma selects (`pragma abicoder v1/v2`, `pragma experimental
        ABIEncoderV2`), None for other pragmas."""
        if self.is_abi_encoder_v2:
            return 2
        if len(self._directive) == 2 and self._directive[0] == "abicoder":
            return {"v1": 1, "v2": 2}.get(self._directive[1])
        return None

    def __str__(self) -> str:
        return "pragma " + "".join(self.directive)
