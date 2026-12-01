from typing import TYPE_CHECKING, Any

from slither.core.solidity_types.type import Type
from slither.exceptions import SlitherException

if TYPE_CHECKING:
    from slither.core.declarations.function import Function


class FunctionRefType(Type):
    """The type of a reference to a declared function: `this.f`, or `C.f` for `C.f.selector`.

    Unlike FunctionType, which only knows a signature, it keeps the function referred to, so that
    `.selector` and `using L for function ...` resolve against it. Only SlithIR reference
    variables hold one. It prints as the function's name, as SlithIR printed the function it
    replaces (`REF_0(f) -> this.f`).
    """

    def __init__(self, function: "Function") -> None:
        super().__init__()
        self._function = function

    @property
    def function(self) -> "Function":
        return self._function

    @property
    def storage_size(self) -> tuple[int, bool]:
        raise SlitherException(f"The reference to function {self} has no storage layout")

    @property
    def is_dynamic(self) -> bool:
        return False

    def __str__(self) -> str:
        return str(self._function)

    def __eq__(self, other: Any) -> bool:
        if type(other) is not FunctionRefType:
            return False
        return self._function is other._function

    def __hash__(self) -> int:
        return id(self._function)
