from collections import defaultdict
from typing import Any


class Context:
    def __init__(self) -> None:
        super().__init__()
        self._context: dict[str, Any] = {"MEMBERS": defaultdict(None)}

    @property
    def context(self) -> dict[str, Any]:
        """
        Dict used by analysis
        """
        return self._context
