"""
Module detecting state variables that could be declared as constant
"""

from packaging import version
from slither.core.compilation_unit import SlitherCompilationUnit
from slither.core.solidity_types.elementary_type import ElementaryType
from slither.core.solidity_types.type import Type
from slither.core.solidity_types.user_defined_type import ContractType
from slither.core.variables.variable import Variable

from slither.core.declarations import Function
from slither.core.declarations.solidity_variables import SolidityFunction
from slither.core.variables.state_variable import StateVariable
from slither.slithir.operations import Call, NewContract, Operation, SolidityCall
from slither.slithir.variables import (
    Constant,
    ReferenceVariable,
    TemporaryVariable,
    TupleVariable,
)
from slither.utils import shadow


def _is_valid_type(v: StateVariable) -> bool:
    t = v.type
    if isinstance(t, ElementaryType):
        return True
    if isinstance(t, ContractType):
        return True
    return False


def _valid_candidate(v: StateVariable) -> bool:
    return _is_valid_type(v)


def _is_constant_var(v: Variable) -> bool:
    if isinstance(v, StateVariable):
        return v.is_constant
    return False


# https://solidity.readthedocs.io/en/v0.5.2/contracts.html#constant-state-variables
valid_solidity_function = [
    SolidityFunction("keccak256()"),
    SolidityFunction("keccak256(bytes)"),
    SolidityFunction("sha256()"),
    SolidityFunction("sha256(bytes)"),
    SolidityFunction("ripemd160()"),
    SolidityFunction("ripemd160(bytes)"),
    SolidityFunction("ecrecover(bytes32,uint8,bytes32,bytes32)"),
    SolidityFunction("addmod(uint256,uint256,uint256)"),
    SolidityFunction("mulmod(uint256,uint256,uint256)"),
]


def _constant_operation(ir: Operation) -> bool:
    """Whether ir only computes from constants and the pure built-ins"""
    if isinstance(ir, (NewContract, Call)) and not isinstance(ir, SolidityCall):
        return False
    if isinstance(ir, SolidityCall) and ir.function not in valid_solidity_function:
        return False
    for read in ir.read:
        if isinstance(read, (Constant, TemporaryVariable, ReferenceVariable, TupleVariable)):
            continue
        if not (isinstance(read, Variable) and _is_constant_var(read)):
            return False
    return True


def _constant_initial_expression(v: StateVariable) -> bool:
    """Whether the initial value of v is computed from constants only"""
    new = all(_constant_operation(ir) for ir in v.initializer_irs)
    if shadow.ENABLED:
        shadow.report("unchanged-constant", new, shadow.old_constant_initial_expression(v), v)
    return new


def _state_variables_written(
    functions: list[Function],
) -> tuple[set[StateVariable], set[StateVariable], set[StateVariable]]:
    """State variables written by the initializers, the constructors and the other functions.

    all_state_variables_written includes the writes done by library calls, which are not
    part of all_functions_called.
    """
    initialized: set[StateVariable] = set()
    constructor_written: set[StateVariable] = set()
    written: set[StateVariable] = set()
    for f in functions:
        if f.is_constructor_variables:
            initialized.update(f.all_state_variables_written())
        elif f.is_constructor:
            constructor_written.update(f.all_state_variables_written())
        else:
            written.update(f.all_state_variables_written())
    return initialized, constructor_written, written


class UnchangedStateVariables:
    """
    Find state variables that could be declared as constant or immutable (not written after deployment).
    """

    def __init__(self, compilation_unit: SlitherCompilationUnit) -> None:
        self.compilation_unit = compilation_unit
        self._constant_candidates: list[StateVariable] = []
        self._immutable_candidates: list[StateVariable] = []

    @property
    def immutable_candidates(self) -> list[StateVariable]:
        """Return the immutable candidates"""
        return self._immutable_candidates

    @property
    def constant_candidates(self) -> list[StateVariable]:
        """Return the constant candidates"""
        return self._constant_candidates

    def detect(self) -> None:
        """Detect state variables that could be constant or immutable"""
        for c in self.compilation_unit.contracts_derived:
            if c.is_signature_only():
                continue
            valid_candidates: set[StateVariable] = {
                item for item in c.storage_variables_ordered if _valid_candidate(item)
            }

            variables_initialized, constructor_variables_written, variables_written = (
                _state_variables_written(c.all_functions_called)
            )
            for v in valid_candidates:
                if v not in variables_written:
                    if _constant_initial_expression(v) and v not in constructor_variables_written:
                        self.constant_candidates.append(v)

                    elif (
                        isinstance(v.type, Type)
                        and not v.type.is_dynamic
                        and version.parse(self.compilation_unit.solc_version)
                        >= version.parse("0.6.5")
                        and (v in constructor_variables_written or v in variables_initialized)
                    ):
                        self.immutable_candidates.append(v)
