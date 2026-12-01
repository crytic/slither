"""
Definitions and uses of SSA values in one function.

In SSA every version has exactly one definition: an operation (its lvalue), a block
parameter (a merge of the versions reaching a node, or, at the entry node, the value a
parameter or a state variable has when the function starts) or a result of an operation
(the new version of a variable it may write: see `SSAResult`). The uses of a version are
the operations, block parameters and results reading it. A reference variable is defined by
the operation creating it (an index, a member access, a length); an assignment through it
writes the location it points to, and counts as a use of the reference.

The index is built from the SSA form the first time a function is queried. The
cross-function view (data flowing into callees, out of returns and through storage) is the
`DataFlowGraph` of `slither.analyses.dataflow.flow_graph`.
"""

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from slither.analyses.manager import Analysis
from slither.core.declarations.solidity_variables import SolidityVariable
from slither.core.variables.variable import Variable
from slither.slithir.utils.ssa_form import BlockParameter, SSAStep, ssa_sequence
from slither.slithir.variables import Constant, ReferenceVariable

if TYPE_CHECKING:
    from slither.core.declarations import Function


@dataclass
class DefUse:
    """The definition of each SSA value of a function and the steps using it, in execution
    order (the order of `ssa_sequence` over the function's nodes)."""

    definitions: dict[Variable, SSAStep] = field(default_factory=dict)
    uses: dict[Variable, list[SSAStep]] = field(default_factory=dict)
    # Every SSA version of a non-SSA variable, in definition order
    versions: dict[Variable, list[Variable]] = field(default_factory=dict)


class _DefUseIndexes:
    """The def-use index of each function of a compilation unit, built on first query."""

    def __init__(self) -> None:
        self._indexes: dict[Function, DefUse] = {}

    def of(self, function: "Function") -> DefUse:
        index = self._indexes.get(function)
        if index is None:
            index = _build(function)
            self._indexes[function] = index
        return index


DEF_USE: Analysis[_DefUseIndexes] = Analysis("def-use", lambda _unit: _DefUseIndexes())


def _index(function: "Function") -> DefUse:
    """The def-use index of function. Keyed by the function object: each inherited copy of
    a function has its own nodes and SSA variables."""
    return function.compilation_unit.analyses.get(DEF_USE).of(function)


def _build(function: "Function") -> DefUse:
    index = DefUse()
    links = function.ssa_links
    for node in function.nodes:
        for step in ssa_sequence(node, links):
            for value in dict.fromkeys(links.read(step)):
                if isinstance(value, Variable) and not isinstance(value, Constant):
                    index.uses.setdefault(value, []).append(step)
            lvalue = getattr(step, "lvalue", None)
            if not isinstance(lvalue, Variable):
                continue
            previous = index.definitions.setdefault(lvalue, step)
            if previous is not step and isinstance(lvalue, ReferenceVariable):
                # A write through the reference: it uses the location the reference points to
                index.uses.setdefault(lvalue, []).append(step)
                continue
            if previous is not step:
                raise ValueError(
                    f"{lvalue} is defined twice in {function.canonical_name}: by "
                    f"'{previous}' and by '{step}'; the SSA form is not well formed"
                )
            base = lvalue.non_ssa_version
            if base is not lvalue:
                index.versions.setdefault(base, []).append(lvalue)
    return index


def definition(function: "Function", value: Variable | SolidityVariable) -> SSAStep | None:
    """The step defining the SSA value of function, or None if function does not define it
    (a constant, a Solidity variable such as msg.sender, a non-SSA variable, a value of
    another function)."""
    return _index(function).definitions.get(value)


def uses(function: "Function", value: Variable | SolidityVariable) -> list[SSAStep]:
    """The steps of function reading the SSA value, in execution order."""
    return list(_index(function).uses.get(value, ()))


def versions(function: "Function", variable: Variable) -> list[Variable]:
    """The SSA versions function defines for a non-SSA variable, entry versions included."""
    return list(_index(function).versions.get(variable, ()))


def definitions(function: "Function", variable: Variable) -> list[SSAStep]:
    """The operations and results of function writing a version of variable: its SSA
    definition for an SSA value; for a non-SSA variable, the writes of every version, without
    the block parameters (which merge versions or receive them at entry)."""
    if variable.non_ssa_version is not variable:
        found = definition(function, variable)
        return [] if found is None else [found]
    index = _index(function)
    steps = (index.definitions[v] for v in index.versions.get(variable, ()))
    return [step for step in steps if not isinstance(step, BlockParameter)]
