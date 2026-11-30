import abc
import functools
from collections.abc import Sequence
from typing import Any, TYPE_CHECKING, TypeVar
from slither.core.context.context import Context
from slither.core.expressions.expression import Expression
from slither.core.source_mapping.source_mapping import SourceMapping
from slither.core.variables.variable import Variable
from slither.slithir.variables.constant import Constant

if TYPE_CHECKING:
    from slither.core.compilation_unit import SlitherCompilationUnit
    from slither.core.cfg.node import Node
    from slither.slithir.operations.ssa_result import SSAResult
    from slither.slithir.variables.state_variable import StateIRVariable

_T = TypeVar("_T")

_UNSET = object()


@functools.cache
def _slot_names(cls: type) -> tuple[str, ...]:
    names: list[str] = []
    for klass in reversed(cls.__mro__):
        names += [name for name in klass.__dict__.get("__slots__", ()) if name != "__weakref__"]
    return tuple(names)


class AbstractOperation(abc.ABC):
    __slots__ = ()

    @property
    @abc.abstractmethod
    def read(self) -> Sequence[SourceMapping]:
        """
        Return the list of variables READ
        """
        pass

    @property
    @abc.abstractmethod
    def used(self) -> list[SourceMapping | None]:
        """
        Return the list of variables used
        """
        pass


class Operation(Context, AbstractOperation):
    # _lvalue belongs to OperationWithLValue, which declares no slots: a call is both a Call and
    # an OperationWithLValue, and only one base of a class can add slots
    __slots__ = ("_expression", "_lvalue", "_node", "_ssa_results")

    def __init__(self) -> None:
        super().__init__()
        self._node: Node | None = None
        self._expression: Expression | None = None
        # SSA: the versions the operation defines besides its lvalue (see
        # slither.slithir.operations.ssa_result)
        self._ssa_results: tuple[SSAResult, ...] = ()

    def attributes(self) -> list[tuple[str, object]]:
        """The (name, value) of every attribute set on the operation, in slot order (what
        vars() would list: operations have no __dict__)"""
        found = [(name, getattr(self, name, _UNSET)) for name in _slot_names(type(self))]
        return [(name, value) for name, value in found if value is not _UNSET]

    def set_node(self, node: "Node") -> None:
        self._node = node

    @property
    def node(self) -> "Node":
        assert self._node
        return self._node

    @property
    def compilation_unit(self) -> "SlitherCompilationUnit":
        return self.node.compilation_unit

    @property
    def read_variables(self) -> list[Variable]:
        """The variables read: read without the constants, the Solidity variables (msg.sender,
        ...) and the contracts, functions and types an operation can name"""
        return [v for v in self.read if isinstance(v, Variable) and not isinstance(v, Constant)]

    @property
    def lvalue(self) -> Variable | None:
        """The variable the operation writes: None unless it is an OperationWithLValue, whose
        lvalue type says whether it can be None"""
        return None

    @property
    def used(self) -> list[SourceMapping | None]:
        """
        By default used is all the variables read
        """
        return list(self.read)

    # if array inside the parameters
    @staticmethod
    def _unroll(l: "Sequence[_T | list[Any]]") -> list[_T]:
        ret: list[_T] = []
        for x in l:
            if isinstance(x, list):
                nested: list[Any] = x
                ret += Operation._unroll(nested)
            else:
                ret.append(x)
        return ret

    @property
    def ssa_results(self) -> "list[SSAResult]":
        """SSA: the versions the operation defines besides its lvalue, in order (WEAK, then
        ALIAS and STATE results)"""
        return list(self._ssa_results)

    def add_ssa_result(self, result: "SSAResult") -> None:
        result.operation = self
        self._ssa_results = (*self._ssa_results, result)

    def set_ssa_results(self, results: "list[SSAResult]") -> None:
        for result in results:
            result.operation = self
        self._ssa_results = tuple(results)

    @property
    def state_results(self) -> "list[StateIRVariable]":
        """SSA: the new versions of the state variables the operation may change (a call,
        a modifier's placeholder, an assembly builtin writing storage or calling)"""
        from slither.slithir.operations.ssa_result import ResultKind
        from slither.slithir.variables.state_variable import StateIRVariable

        return [
            r.lvalue
            for r in self._ssa_results
            if r.kind is ResultKind.STATE and isinstance(r.lvalue, StateIRVariable)
        ]

    def set_expression(self, expression: Expression | None) -> None:
        self._expression = expression

    @property
    def expression(self) -> Expression | None:
        return self._expression
