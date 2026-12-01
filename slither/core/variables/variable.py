"""
Variable module
"""

from typing import Optional, TYPE_CHECKING, Union, overload

from slither.core.declarations.visibility import Visibility
from slither.core.string_enum import member_of
from slither.core.source_mapping.source_mapping import Source, SourceMapping
from slither.core.solidity_types.type import Type
from slither.core.solidity_types.elementary_type import ElementaryType
from slither.exceptions import SlitherException

if TYPE_CHECKING:
    from slither.core.expressions.expression import Expression
    from slither.core.declarations import Function


class Variable(SourceMapping):
    __slots__ = (
        "_initial_expression",
        "_initialized",
        "_is_constant",
        "_is_immutable",
        "_is_reentrant",
        "_name",
        "_type",
        "_visibility",
        "_write_protection",
    )

    def __init__(self) -> None:
        super().__init__()
        self._name: str | None = None
        self._initial_expression: Expression | None = None
        self._type: Type | None = None
        self._initialized: bool | None = None
        self._visibility: Visibility | None = None
        self._is_constant = False
        self._is_immutable: bool = False
        self._is_reentrant: bool = True
        self._write_protection: list[str] | None = None

    @property
    def is_dynamic(self) -> bool:
        """True if the size of the variable's value is not known before it runs, as the type
        says (`bytes`, `uint256[]`); False for an untyped variable"""
        return self._type is not None and self._type.is_dynamic

    @property
    def is_scalar(self) -> bool:
        return isinstance(self.type, ElementaryType)

    @property
    def non_ssa_version(self) -> "Variable":
        """The variable an SSA version is a version of: the variable itself outside SSA"""
        return self

    @property
    def is_ssa(self) -> bool:
        """An SSA version of another variable"""
        return self.non_ssa_version is not self

    @property
    def is_storage_pointer(self) -> bool:
        """A local variable or parameter located in storage, in SSA or not"""
        return False

    @property
    def expression(self) -> Optional["Expression"]:
        """
        Expression: Expression of the node (if initialized)
        Initial expression may be different than the expression of the node
        where the variable is declared, if its used ternary operator
        Ex: uint a = b?1:2
        The expression associated to a is uint a = b?1:2
        But two nodes are created,
        one where uint a = 1,
        and one where uint a = 2

        """
        return self._initial_expression

    @expression.setter
    def expression(self, expr: "Expression") -> None:
        self._initial_expression = expr

    @property
    def initializer_is_literal(self) -> bool:
        """Whether the variable is initialized with a literal (`uint a = 1;`, not `1 + 1`)"""
        from slither.core.expressions.literal import Literal

        return isinstance(self._initial_expression, Literal)

    @property
    def initializer_source(self) -> "Source | None":
        """The source span of the initial value, if any"""
        expression = self._initial_expression
        return None if expression is None else expression.source_mapping

    @property
    def initialized(self) -> bool | None:
        """
        boolean: True if the variable is initialized at construction
        """
        return self._initialized

    @initialized.setter
    def initialized(self, is_init: bool) -> None:
        self._initialized = is_init

    @property
    def uninitialized(self) -> bool:
        """
        boolean: True if the variable is not initialized
        """
        return self._initialized is not True

    @property
    def name(self) -> str | None:
        """
        str: variable name
        """
        return self._name

    @name.setter
    def name(self, name: str) -> None:
        self._name = name

    @property
    def type(self) -> Type | None:
        return self._type

    @type.setter
    def type(self, new_type: Type) -> None:
        assert isinstance(new_type, Type)
        self._type = new_type

    @property
    def is_constant(self) -> bool:
        return self._is_constant

    @is_constant.setter
    def is_constant(self, is_cst: bool) -> None:
        self._is_constant = is_cst

    @property
    def is_reentrant(self) -> bool:
        return self._is_reentrant

    @is_reentrant.setter
    def is_reentrant(self, is_reentrant: bool) -> None:
        self._is_reentrant = is_reentrant

    @property
    def write_protection(self) -> list[str] | None:
        return self._write_protection

    @write_protection.setter
    def write_protection(self, write_protection: list[str]) -> None:
        self._write_protection = write_protection

    @property
    def visibility(self) -> Visibility | None:
        return self._visibility

    @visibility.setter
    def visibility(self, v: Visibility | str) -> None:
        """A string visibility is deprecated: pass a Visibility"""
        self._visibility = member_of(Visibility, v)

    def set_type(self, t: Type | None) -> None:
        assert isinstance(t, Type) or t is None, f"{self} cannot have type {t!r}"
        self._type = t

    @property
    def is_immutable(self) -> bool:
        """
        Return true of the variable is immutable

        :return:
        """
        return self._is_immutable

    @is_immutable.setter
    def is_immutable(self, immutablility: bool) -> None:
        self._is_immutable = immutablility

    ###################################################################################
    ###################################################################################
    # region Signature
    ###################################################################################
    ###################################################################################

    @property
    def signature(self) -> tuple[str, list[str], list[str]]:
        """
        Return the signature of the state variable as a function signature
        :return: (str, list(str), list(str)), as (name, list parameters type, list return values type)
        """

        from slither.utils.type import (
            export_nested_types_from_variable,
            export_return_type_from_variable,
        )

        name = self.name
        if name is None:
            raise SlitherException(f"Variable without a name has no signature: {self}")
        return (
            name,
            [str(x) for x in export_nested_types_from_variable(self)],
            [str(x) for x in export_return_type_from_variable(self)],
        )

    @property
    def signature_str(self) -> str:
        """
        Return the signature of the state variable as a function signature
        :return: str: func_name(type1,type2) returns(type3)
        """
        name, parameters, returnVars = self.signature
        return name + "(" + ",".join(parameters) + ") returns(" + ",".join(returnVars) + ")"

    @property
    def solidity_signature(self) -> str:
        name, parameters, _ = self.signature
        return f"{name}({','.join(parameters)})"

    def __str__(self) -> str:
        if self._name is None:
            return ""
        return self._name


@overload
def non_ssa(value: Variable) -> Variable: ...


@overload
def non_ssa(value: object) -> object: ...


def non_ssa(value: object) -> object:
    """The variable an SSA version stands for; any other value (a non-SSA variable, a
    Solidity variable, a constant) itself."""
    if isinstance(value, Variable):
        return value.non_ssa_version
    return value
