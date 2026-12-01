from typing import Any


class Context:
    # __weakref__: variables and functions are WeakKeyDictionary keys
    __slots__ = ("__weakref__", "_context")

    def __init__(self) -> None:
        super().__init__()
        # Created on first use: most IR objects never get analysis data attached
        self._context: dict[str, Any] | None = None

    @property
    def context(self) -> dict[str, Any]:
        """
        Dict used by analysis
        """
        if self._context is None:
            self._context = {}
        return self._context
