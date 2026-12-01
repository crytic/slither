"""The contract an address holds an instance of, when the codebase created it.

A value is known to be an instance of contract C when every way it can be computed ends in
`new C(...)`: through conversions, copies, struct fields, internal calls returning it, and
getters of instances the codebase created, whose state only their own code writes. A call to
such an address runs C's code, whatever the declared type says.

Aave's tests take their tokens from a listing payload they create:
`usdx = TestnetERC20(tokenList.usdx)`, with `tokenList.usdx = payload.USDX_ADDRESS()`, where
`payload = new AaveV3TestListing(..)` sets the immutable `USDX_ADDRESS = address(new
TestnetERC20(..))` in its constructor.

Every write of a state variable on the way must agree (any function may write it), and a
parameter, a load the codebase does not write, or a cycle is no known instance.
"""

from typing import Any, TypeGuard

from slither.core.declarations.contract import Contract
from slither.core.declarations.binding import inline_callee
from slither.core.declarations.function import Function
from slither.core.variables.local_variable import LocalVariable
from slither.core.variables.state_variable import StateVariable
from slither.slithir.operations import (
    Assignment,
    HighLevelCall,
    Index,
    InternalCall,
    Length,
    Member,
    NewContract,
    Operation,
    OperationWithLValue,
    Return,
    TypeConversion,
    Unpack,
)
from slither.slithir.variables.reference import ReferenceVariable

Fields = tuple[str, ...]
# An operation writing any kind of lvalue
Write = OperationWithLValue[Any]
# A contract, or None when the origin is not one known instance
Origin = Contract | None

_MAX_DEPTH = 12


class Origins:
    """Memoized origins of the values of one compilation unit."""

    def __init__(self) -> None:
        self._states: dict[tuple[StateVariable, Fields], Origin] = {}
        self._returns: dict[tuple[Function, int, Fields], Origin] = {}
        self._writers: dict[StateVariable, list[tuple[Function, Write]]] = {}
        self._values: dict[tuple[int, int, Fields], Origin] = {}
        self._definitions: dict[int, dict[int, list[Write]]] = {}

    def of_value(
        self, function: Function, value: object, fields: Fields = (), depth: int = 0
    ) -> Origin:
        """The contract value (or its fields) is an instance of, in function."""
        if depth > _MAX_DEPTH:
            return None
        if isinstance(value, StateVariable):
            return self.of_state(value, fields, depth + 1)
        key = (id(function), id(value), fields)
        if key in self._values:
            return self._values[key]
        # A cycle through copies is no known instance
        self._values[key] = None
        definitions = self._definitions_of(function).get(id(value), [])
        origins = {self._of_definition(function, ir, fields, depth + 1) for ir in definitions}
        if isinstance(value, LocalVariable) and fields:
            # A struct in memory: what its fields are set to
            origins |= self._field_writes(function, value, fields, depth + 1)
        origin = _single(origins) if origins else None
        self._values[key] = origin
        return origin

    def _definitions_of(self, function: Function) -> dict[int, list[Write]]:
        """The operations defining each value of function (by id), references excluded
        but for the steps reading them."""
        definitions = self._definitions.get(id(function))
        if definitions is None:
            definitions = {}
            for node in function.nodes:
                for ir in node.irs:
                    if not isinstance(ir, OperationWithLValue) or ir.lvalue is None:
                        continue
                    reference = isinstance(ir.lvalue, ReferenceVariable)
                    if not reference or isinstance(ir, (Member, Index)):
                        definitions.setdefault(id(ir.lvalue), []).append(ir)
            self._definitions[id(function)] = definitions
        return definitions

    def of_state(self, variable: StateVariable, fields: Fields = (), depth: int = 0) -> Origin:
        """Every write of the state variable (or of its fields) stores the same instance."""
        key = (variable, fields)
        if key in self._states:
            return self._states[key]
        if variable.is_constant or depth > _MAX_DEPTH:
            return None
        self._states[key] = None
        origins: set[Origin] = set()
        for function, ir in self._writes(variable):
            related, origin = self._of_state_write(function, ir, variable, fields, depth + 1)
            if related:
                origins.add(origin)
        origin = _single(origins) if origins else None
        self._states[key] = origin
        return origin

    def _of_state_write(
        self,
        function: Function,
        ir: Write,
        variable: StateVariable,
        fields: Fields,
        depth: int,
    ) -> tuple[bool, Origin]:
        """Whether the write writes the fields asked for (or a part of them), and the
        origin of what it writes there."""
        if ir.lvalue is variable:
            return True, self._of_definition(function, ir, fields, depth)
        written = _written_fields(function, ir, variable)
        if written is None:
            return True, None
        if written[: len(fields)] != fields[: len(written)]:
            # Another field of the struct, or the length of the array
            return False, None
        if len(written) > len(fields):
            # A part of the value asked for
            return True, None
        return True, self._of_definition(function, ir, fields[len(written) :], depth)

    def _of_definition(
        self, function: Function, ir: Operation, fields: Fields, depth: int
    ) -> Origin:
        if isinstance(ir, NewContract):
            return None if fields else ir.contract_created
        if isinstance(ir, (TypeConversion,)):
            return self.of_value(function, ir.variable, fields, depth)
        if isinstance(ir, Assignment):
            return self.of_value(function, ir.rvalue, fields, depth)
        if isinstance(ir, Member):
            field = (str(ir.variable_right),)
            return self.of_value(function, ir.variable_left, field + fields, depth)
        if isinstance(ir, Index):
            return self.of_value(function, ir.variable_left, (_ELEMENT,) + fields, depth)
        if isinstance(ir, Unpack):
            return self._of_tuple(function, ir.tuple, ir.index, fields, depth)
        callee = inline_callee(function, ir) if isinstance(ir, InternalCall) else None
        if callee is not None:
            return self.of_return(callee, 0, fields, depth)
        if isinstance(ir, HighLevelCall):
            return self._of_getter(function, ir, fields, depth)
        return None

    def _of_tuple(
        self, function: Function, value: object, index: int, fields: Fields, depth: int
    ) -> Origin:
        defined = self._definitions_of(function).get(id(value), [])
        calls = [ir for ir in defined if isinstance(ir, InternalCall)]
        if len(calls) != 1 or not isinstance(calls[0].function, Function):
            return None
        return self.of_return(calls[0].function, index, fields, depth)

    def of_return(self, function: Function, index: int, fields: Fields, depth: int) -> Origin:
        """The i-th returned value of function, on every return."""
        key = (function, index, fields)
        if key in self._returns:
            return self._returns[key]
        self._returns[key] = None
        origins: set[Origin] = set()
        returns = [ir for node in function.nodes for ir in node.irs_of(Return)]
        for ir in returns:
            values = ir.values
            origins.add(
                self.of_value(function, values[index], fields, depth + 1)
                if index < len(values)
                else None
            )
        if not returns and index < len(function.returns):
            # Named return variables
            origins.add(self.of_value(function, function.returns[index], fields, depth + 1))
        origin = _single(origins) if origins else None
        self._returns[key] = origin
        return origin

    def _of_getter(
        self, function: Function, ir: HighLevelCall, fields: Fields, depth: int
    ) -> Origin:
        """d.x() for d an instance of C: the getter of C's state variable x."""
        variable = ir.called_getter
        if variable is None:
            return None
        instance = self.of_value(function, ir.destination, (), depth)
        if instance is None:
            return None
        name = variable.name
        declared = instance.get_state_variable_from_name(name) if name is not None else None
        return None if declared is None else self.of_state(declared, fields, depth)

    def _field_writes(
        self, function: Function, local: LocalVariable, fields: Fields, depth: int
    ) -> set[Origin]:
        """The origins of the writes of local.fields[0]... in function."""
        origins: set[Origin] = set()
        for node in function.nodes:
            for ir in node.irs:
                if not isinstance(ir, OperationWithLValue) or not isinstance(
                    ir.lvalue, ReferenceVariable
                ):
                    continue
                if isinstance(ir, (Member, Index, Length)):
                    # Taking a reference writes nothing
                    continue
                written = _written_fields(function, ir, local)
                if written is None or written[: len(fields)] != fields[: len(written)]:
                    continue
                if len(written) >= len(fields):
                    if len(written) == len(fields):
                        origins.add(self._of_definition(function, ir, (), depth))
                    continue
                origins.add(self._of_definition(function, ir, fields[len(written) :], depth))
        return origins

    def _writes(self, variable: StateVariable) -> list[tuple[Function, Write]]:
        writes = self._writers.get(variable)
        if writes is None:
            writes = []
            for contract in variable.contract.compilation_unit.contracts:
                for function in contract.functions_and_modifiers_declared:
                    if variable not in function.state_variables_written:
                        continue
                    for node in function.nodes:
                        for ir in node.irs:
                            if _writes_variable(ir, variable):
                                writes.append((function, ir))
            self._writers[variable] = writes
        return writes


# The field standing for any element of an array or a mapping
_ELEMENT = "[]"


def _single(origins: set[Origin]) -> Origin:
    if len(origins) != 1:
        return None
    return next(iter(origins))


def _writes_variable(ir: Operation, variable: StateVariable) -> TypeGuard[Write]:
    if not isinstance(ir, OperationWithLValue) or isinstance(ir, (Member, Index, Length)):
        return False
    if ir.lvalue is variable:
        return True
    lvalue = ir.lvalue
    return isinstance(lvalue, ReferenceVariable) and lvalue.points_to_origin is variable


def _written_fields(function: Function, ir: Write, base: object) -> Fields | None:
    """The fields of base the write through a reference writes (`base.a.b = x`), or None if
    it writes an element or something else than base."""
    fields: list[str] = []
    reference = ir.lvalue
    while isinstance(reference, ReferenceVariable):
        step = next(
            (
                o
                for node in function.nodes
                for o in node.irs
                if isinstance(o, (Member, Index, Length)) and o.lvalue is reference
            ),
            None,
        )
        if isinstance(step, Member):
            fields.insert(0, str(step.variable_right))
            reference = step.variable_left
        elif isinstance(step, Index):
            fields.insert(0, _ELEMENT)
            reference = step.variable_left
        elif isinstance(step, Length):
            fields.insert(0, "length")
            reference = step.value
        else:
            return None
    return tuple(fields) if reference is base else None
