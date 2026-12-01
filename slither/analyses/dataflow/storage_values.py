"""
Values a state variable holds between transactions (a storage invariant).

Outside the constructors, a state variable holds what one of its writes stored, or its
default zero if the constructors may leave it unwritten. If the constructors always write
it and every write stores a non-zero value, as `owner = msg.sender` in a constructor with
no other write, then every read outside the constructors is non-zero, in every function.

Each write is valued by the value-set analysis of its function called from outside, so the
invariant is a query over those fixpoints rather than part of them: the fixpoints do not
depend on the order in which invariants are asked for. Storage written another way (an
inline assembly `sstore`, a `delegatecall`) defeats the invariant.
"""

from slither.core.variables.variable import non_ssa
from slither.analyses.dataflow.value_analysis import ValueDriver
from slither.analyses.dataflow.values import TOP, AbstractValue
from slither.core.cfg.node import Node, NodeType
from slither.core.declarations import Contract, Function, FunctionContract
from slither.core.variables.state_variable import StateVariable
from slither.slithir.operations import Assignment, LowLevelCall, SolidityCall
from slither.slithir.operations.operation import Operation
from slither.slithir.variables import StateIRVariable


def storage_value(
    driver: ValueDriver, contract: Contract, variable: StateVariable
) -> AbstractValue:
    """The values `variable` can hold in `contract` once the constructors have run."""
    cache = driver.storage_values
    key = (contract, variable)
    if key not in cache:
        cache[key] = _storage_value(driver, contract, variable)
    return cache[key]


def value_with_storage(
    driver: ValueDriver, function: Function, node: Node, ir: Operation, var: object
) -> AbstractValue | None:
    """`driver.value_before`, met with the storage invariant if `var` is a state variable
    read where the constructors have run; None if the point is unreachable."""
    value = driver.value_before(function, node, ir, var)
    base = non_ssa(var)
    if value is None or not isinstance(base, StateVariable):
        return value
    if not isinstance(function, FunctionContract) or _may_run_in_constructor(function):
        return value
    return value.meet(storage_value(driver, function.contract, base))


def _constructors(contract: Contract) -> list[Function]:
    return [f for f in contract.functions if f.is_constructor or f.is_constructor_variables]


def _may_run_in_constructor(function: FunctionContract) -> bool:
    constructors = set(_constructors(function.contract))
    if function in constructors:
        return True
    if any(function in c.modifiers for c in constructors):
        return True
    return bool(constructors & function.all_reachable_from_functions)


def _storage_value(
    driver: ValueDriver, contract: Contract, variable: StateVariable
) -> AbstractValue:
    if variable.is_constant:
        return driver.state_constant(variable) or TOP
    functions: list[Function] = [*contract.functions, *contract.modifiers]
    if any(_writes_storage_indirectly(f) for f in functions):
        return TOP
    result = None if _always_initialized(contract, variable) else AbstractValue.constant(0)
    for function in functions:
        for node in function.nodes:
            if variable not in node.state_variables_written:
                continue
            written = _written_value(driver, function, node, variable)
            if written is not None:
                result = written if result is None else result.join(written)
    return TOP if result is None else result


def _written_value(
    driver: ValueDriver, function: Function, node: Node, variable: StateVariable
) -> AbstractValue | None:
    """What `node` stores in `variable`: TOP for a write other than an assignment (delete,
    tuple), None if every assignment is unreachable."""
    assignments = [
        ir
        for ir in node.irs_ssa_of(Assignment)
        if isinstance(ir.lvalue, StateIRVariable) and ir.lvalue.non_ssa_version is variable
    ]
    if not assignments:
        return TOP
    result: AbstractValue | None = None
    for ir in assignments:
        value = driver.value_after(function, node, ir, ir.lvalue)
        if value is not None:
            result = value if result is None else result.join(value)
    return result


def _always_initialized(contract: Contract, variable: StateVariable) -> bool:
    """True if a constructor writes `variable` on every path that completes."""
    for function in _constructors(contract):
        exits = [node for node in function.nodes if not node.sons]
        for node in function.nodes:
            if variable not in node.state_variables_written:
                continue
            if exits and all(node in exit_node.dominators for exit_node in exits):
                return True
    return False


def _writes_storage_indirectly(function: Function) -> bool:
    for node in function.nodes:
        if node.type is NodeType.ASSEMBLY and "sstore" in str(node.inline_asm or ""):
            return True
        for ir in node.irs:
            if isinstance(ir, LowLevelCall) and str(ir.function_name) == "delegatecall":
                return True
            if isinstance(ir, SolidityCall) and ir.function.name.startswith("sstore"):
                return True
    return False
