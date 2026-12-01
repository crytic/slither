"""The SlithIR interpreter as a soundness oracle for the value-set analysis.

`ValueOracle` runs the SSA form and checks, at every operation it executes in a function:

- reachability: the analysis does not claim the operation unreachable
  (`ValueDriver.value_before` is not None);
- values: the concrete value of each scalar operand before the operation, and of its lvalue
  after it, lies in the abstract value the analysis gives that SSA variable at that point
  (constants, interval and nullness).

Scalars are integers, enums, addresses and contracts, booleans (0 or 1) and `bytesN` (as the
big-endian integer of their bytes). Integers are read through the variable's IR type: inline
assembly works on 256-bit words, which an `int256` variable reads as two's complement. Memory and storage objects, strings and function pointers
are not checked: the analysis gives them no value.

The functions are analysed as entry points (`ValueDriver.analyze`: unknown arguments), so the
abstract values cover every call of a function, internal ones included.

Precision: each checked point (operation, variable) is counted once, by the most precise
category its abstract value falls in: `constant` (a single value), `bounded` (a constant set or
an interval narrower than its type), `nonzero` (nullness only) or `unknown` (its type's range).
"""

from slither.analyses.dataflow.value_analysis import ValueDriver
from slither.analyses.dataflow.value_transfer import type_bounds
from slither.analyses.dataflow.values import AbstractValue, Nullness
from slither.core.cfg.node import Node, NodeType
from slither.core.declarations.contract import Contract
from slither.core.declarations.function import Function
from slither.core.solidity_types import ElementaryType
from slither.core.variables.variable import Variable
from slither.slithir.interpreter.difffuzz.harness import BLOCK
from slither.slithir.interpreter.difffuzz.oracle import OracleReport, Violation
from slither.slithir.interpreter.errors import InterpreterError
from slither.slithir.interpreter.frame import Frame
from slither.slithir.interpreter.integers import wrap
from slither.slithir.interpreter.interpreter import Interpreter
from slither.slithir.interpreter.types import int_info
from slither.slithir.operations import Operation
from slither.slithir.variables import Constant

# A point where a value is checked: the operation, the variable and whether after the operation
Point = tuple[int, int, bool]
UNREACHABLE = "unreachable"


def scalar(value: object, variable: object) -> int | None:
    """The integer the analysis models for a concrete value, None if it models none."""
    if isinstance(value, bool):
        return int(value)
    var_type = getattr(variable, "type", None)
    if isinstance(value, int):
        return _typed(value, var_type)
    if isinstance(value, bytes) and isinstance(var_type, ElementaryType):
        if var_type.name.startswith("bytes") and var_type.name != "bytes" and value:
            return int.from_bytes(value, "big")
    return None


def _typed(value: int, var_type: object) -> int:
    """An integer as its IR type reads it: inline assembly holds 256-bit words, so a word
    `2**256 - k` of a variable of type int256 is -k (identity for Solidity values)."""
    if isinstance(var_type, ElementaryType) and var_type.name.startswith(("int", "uint")):
        info = int_info(var_type)
        if info is not None:
            return wrap(value, *info)
    return value


def contains(abstract: AbstractValue, value: int) -> bool:
    if abstract.constants is not None and value not in abstract.constants:
        return False
    if abstract.low is not None and value < abstract.low:
        return False
    if abstract.high is not None and value > abstract.high:
        return False
    if abstract.nullness is Nullness.ZERO:
        return value == 0
    return abstract.nullness is not Nullness.NONZERO or value != 0


def precision(abstract: AbstractValue, variable: object) -> str:
    if abstract.singleton is not None:
        return "constant"
    if abstract.constants is not None:
        return "bounded"
    bounds = type_bounds(getattr(variable, "type", None))
    interval = (abstract.low, abstract.high)
    if interval != (None, None) and (bounds is None or interval != bounds):
        if not (bounds is not None and abstract.low == 1 and abstract.high == bounds[1]):
            return "bounded"
    return "nonzero" if abstract.nullness is Nullness.NONZERO else "unknown"


class ValueOracle(Interpreter):
    """An SSA interpreter checking the value-set analysis on the operations it runs."""

    def __init__(self, contract: Contract) -> None:
        super().__init__(contract.compilation_unit, BLOCK, ssa=True)
        self.report = OracleReport(contract.name)
        self.driver = ValueDriver()
        # Abstract value at each point (None: unreachable), computed once
        self._abstract: dict[Point, AbstractValue | None] = {}
        self._reachability: dict[int, bool] = {}
        # Nodes reported unreachable (once each)
        self._unreachable: set[Node] = set()

    def finish(self) -> None:
        """Values are checked as the program runs."""

    def execute(self, frame: Frame, ir: Operation) -> None:
        node = ir.node
        checked = frame.ssa and _in_ssa(node, ir) and isinstance(frame.function, Function)
        if checked and not self._reachable(frame.function, node, ir):
            checked = False
        if checked:
            for var in ir.read:
                self._check(frame, node, ir, var, False)
        super().execute(frame, ir)
        if checked and ir.lvalue is not None:
            if not (node.type is NodeType.THROW and ir is node.irs_ssa[-1]):
                self._check(frame, node, ir, ir.lvalue, True)

    def _check(self, frame: Frame, node: Node, ir: Operation, var: object, after: bool) -> None:
        if not isinstance(var, Variable) or isinstance(var, Constant):
            return
        point = (id(ir), id(var), after)
        if point not in self._abstract:
            self._abstract[point] = self._abstract_value(frame.function, node, ir, var, after)
        abstract = self._abstract[point]
        if abstract is None:
            # Unreachable after the operation: a check the analysis believes always fails
            self._report_unreachable(node, f"{ir}")
            return
        try:
            value = scalar(self.read(frame, var), var)
        except InterpreterError:
            return
        if value is None:
            return
        self.report.checked += 1
        if not contains(abstract, value):
            where = "after" if after else "before"
            detail = f"holds {value} {where} `{ir}` (node {node.node_id}), not in {abstract}"
            self.report.add(Violation(frame.function.canonical_name, _name(var), detail))

    def _reachable(self, function: Function, node: Node, ir: Operation) -> bool:
        """False, and a violation, if the analysis finds the operation unreachable."""
        key = id(ir)
        if key not in self._reachability:
            self.report.checked += 1
            value = self.driver.value_before(function, node, ir, None)
            self._reachability[key] = value is not None
        if not self._reachability[key]:
            self._report_unreachable(node, f"before {ir}")
        return self._reachability[key]

    def _report_unreachable(self, node: Node, where: str) -> None:
        if node in self._unreachable:
            return
        self._unreachable.add(node)
        detail = (
            f"node {node.node_id} ({node}) runs, {where}, but the analysis finds it unreachable"
        )
        self.report.add(Violation(node.function.canonical_name, "reachability", detail))

    def _abstract_value(
        self, function: Function, node: Node, ir: Operation, var: Variable, after: bool
    ) -> AbstractValue | None:
        if after:
            abstract = self.driver.value_after(function, node, ir, var)
        else:
            abstract = self.driver.value_before(function, node, ir, var)
        if abstract is not None:
            self.report.metrics[precision(abstract, var)] += 1
        return abstract


def _in_ssa(node: Node, ir: Operation) -> bool:
    return any(op is ir for op in node.irs_ssa)


def _name(var: object) -> str:
    name = getattr(var, "ssa_name", None)
    return name if isinstance(name, str) else str(var)
