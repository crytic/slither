from slither.core.solidity_types.array_type import ArrayType
from slither.core.solidity_types.elementary_type import ElementaryType
from slither.core.solidity_types.function_ref_type import FunctionRefType
from slither.core.solidity_types.function_type import FunctionType
from slither.core.solidity_types.mapping_type import MappingType
from slither.core.solidity_types.tuple_type import TupleType
from slither.core.solidity_types.type import Type
from slither.core.solidity_types.type_alias import TypeAlias
from slither.core.solidity_types.type_information import TypeInformation
from slither.core.solidity_types.user_defined_type import UserDefinedType
from slither.exceptions import SlitherException

# Every kind of Type: a UserDefinedType is a ContractType, a StructureType or an EnumType. A
# `match` over a SolidityType ending with `case _: assert_never(t)` is checked exhaustive by
# ty: a new kind of Type is added here, and each such match then fails to type check until it
# handles it.
type SolidityType = (
    ElementaryType
    | ArrayType
    | MappingType
    | UserDefinedType
    | FunctionType
    | TypeAlias
    | TypeInformation
    | TupleType
    | FunctionRefType
)

_KINDS = (
    ElementaryType,
    ArrayType,
    MappingType,
    UserDefinedType,
    FunctionType,
    TypeAlias,
    TypeInformation,
    TupleType,
    FunctionRefType,
)


def as_solidity_type(t: Type) -> SolidityType:
    """t as a SolidityType, to match on its kind exhaustively.

    Raises for a Type subclass that is not one of the kinds, such as one defined by a plugin.
    """
    if isinstance(t, _KINDS):
        return t
    raise SlitherException(f"{t} ({type(t).__name__}) is not one of the kinds of SolidityType")
