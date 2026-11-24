from typing import Any

from slither.core.solidity_types.type import Type
from slither.core.variables.function_type_variable import FunctionTypeVariable


FUNCTION_TYPE_VISIBILITIES = ("internal", "external")


class FunctionType(Type):
    def __init__(
        self,
        params: list[FunctionTypeVariable],
        return_values: list[FunctionTypeVariable],
        visibility: str = "internal",
    ) -> None:
        """visibility: "internal" (a code pointer) or "external" (an address and a selector)"""
        assert all(isinstance(x, FunctionTypeVariable) for x in params)
        assert all(isinstance(x, FunctionTypeVariable) for x in return_values)
        assert visibility in FUNCTION_TYPE_VISIBILITIES, visibility
        super().__init__()
        self._params: list[FunctionTypeVariable] = params
        self._return_values: list[FunctionTypeVariable] = return_values
        self._visibility = visibility

    @property
    def visibility(self) -> str:
        return self._visibility

    @property
    def is_external(self) -> bool:
        return self._visibility == "external"

    @property
    def params(self) -> list[FunctionTypeVariable]:
        return self._params

    @property
    def return_values(self) -> list[FunctionTypeVariable]:
        return self._return_values

    @property
    def return_type(self) -> list[Type]:
        # The type of a function type variable is always a solidity Type
        return [x.type for x in self.return_values if isinstance(x.type, Type)]

    @property
    def storage_size(self) -> tuple[int, bool]:
        # An external function is an address and a selector, an internal one a code offset
        return (24, False) if self.is_external else (8, False)

    @property
    def is_dynamic(self) -> bool:
        return False

    def __str__(self) -> str:
        # Use x.type
        # x.name may be empty
        params = ",".join([str(x.type) for x in self._params])
        return_values = ",".join([str(x.type) for x in self._return_values])
        if return_values:
            return f"function({params}) returns({return_values})"
        return f"function({params})"

    @property
    def parameters_signature(self) -> str:
        """
        Return the parameters signature(without the return statetement)
        """
        # Use x.type
        # x.name may be empty
        params = ",".join([str(x.type) for x in self._params])
        return f"({params})"

    @property
    def signature(self) -> str:
        """
        Return the signature(with the return statetement if it exists)
        """
        # Use x.type
        # x.name may be empty
        params = ",".join([str(x.type) for x in self._params])
        return_values = ",".join([str(x.type) for x in self._return_values])
        if return_values:
            return f"({params}) returns({return_values})"
        return f"({params})"

    def __eq__(self, other: Any) -> bool:
        # Use type() and direct attribute access for performance
        if type(other) is not FunctionType:
            return False
        return (
            self._params == other._params
            and self._return_values == other._return_values
            and self._visibility == other._visibility
        )

    def __hash__(self):
        return hash(str(self))
