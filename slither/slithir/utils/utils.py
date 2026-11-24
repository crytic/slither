from typing import TypeAlias

from slither.core.variables.local_variable import LocalVariable
from slither.core.variables.state_variable import StateVariable

from slither.core.declarations.solidity_variables import SolidityVariable
from slither.core.variables.top_level_variable import TopLevelVariable

from slither.slithir.variables.temporary import TemporaryVariable
from slither.slithir.variables.constant import Constant
from slither.slithir.variables.reference import ReferenceVariable
from slither.slithir.variables.tuple import TupleVariable
from slither.core.source_mapping.source_mapping import SourceMapping
from slither.core.variables.variable import Variable
from slither.core.declarations.contract import Contract
from slither.core.declarations.enum import Enum
from slither.core.declarations.function import Function
from slither.core.declarations.structure import Structure
from slither.core.solidity_types.type import Type

RVALUE = (
    StateVariable
    | LocalVariable
    | TopLevelVariable
    | TemporaryVariable
    | Constant
    | SolidityVariable
    | ReferenceVariable
)

LVALUE = StateVariable | LocalVariable | TemporaryVariable | ReferenceVariable | TupleVariable

# A value in Call.arguments / Argument.argument:
# - variables, including msg.sender & co (SolidityVariable),
# - internal functions passed as argument (f(g)),
# - types (type(C), type(uint), abi.decode(data, (uint, S))),
# - inline arrays (this.f([1, 2])) and tuples of types (abi.decode), as nested lists
CallArgument: TypeAlias = (
    Variable
    | SolidityVariable
    | Function
    | Contract
    | Enum
    | Structure
    | Type
    | list["CallArgument"]
)
# A CallArgument once the nested lists are unrolled
CallArgumentValue = Variable | SolidityVariable | Function | Contract | Enum | Structure | Type


def is_valid_rvalue(v: object) -> bool:
    return isinstance(
        v,
        (
            StateVariable,
            LocalVariable,
            TopLevelVariable,
            TemporaryVariable,
            Constant,
            SolidityVariable,
            ReferenceVariable,
        ),
    )


def is_valid_lvalue(v: object) -> bool:
    return isinstance(
        v,
        (
            StateVariable,
            LocalVariable,
            TemporaryVariable,
            ReferenceVariable,
            TupleVariable,
        ),
    )
