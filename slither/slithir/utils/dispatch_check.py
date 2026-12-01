"""
Checks of the dispatch sites of the IR (slither.core.declarations.dispatch).

- Every reference to a contract's function or modifier that is a copy (or an override) has a
  site, and the site resolves, in the contract the body runs in, to the referenced function.
- The IR of every inherited copy is the IR of its declaration once each reference is replaced
  by its site: what differs between the contracts running a body is only what the sites
  resolve to.
"""

from collections.abc import Iterator
from typing import TYPE_CHECKING

from slither.core.declarations.dispatch import DispatchSite, declaration_of
from slither.core.declarations.dispatch import _resolve as resolve_site
from slither.core.declarations.function_contract import FunctionContract
from slither.slithir.operations import HighLevelCall, InternalCall, Operation

if TYPE_CHECKING:
    from slither.core.cfg.node import Node
    from slither.core.declarations.contract import Contract
    from slither.core.compilation_unit import SlitherCompilationUnit

# What a reference stands for in the binding-invariant form of an operation
Reference = DispatchSite | FunctionContract | None


def check_dispatch(unit: "SlitherCompilationUnit") -> list[str]:
    """The problems of the dispatch sites of every function and modifier of the unit."""
    problems: list[str] = []
    for contract in unit.contracts:
        for function in contract.functions_and_modifiers:
            for node in function.nodes:
                for ir in node.irs:
                    problems += _check_operation(function, node, ir)
            declaration = declaration_of(function)
            if declaration is not function:
                problems += copy_differences(declaration, function)
    return problems


def call_target(ir: Operation) -> tuple[FunctionContract, DispatchSite | None] | None:
    """The function or modifier of a contract ir calls (internal call, this.f()), and its site."""
    if isinstance(ir, InternalCall) and isinstance(ir.function, FunctionContract):
        return ir.function, ir.dispatch
    if isinstance(ir, HighLevelCall) and isinstance(ir.called_function, FunctionContract):
        if ir.dispatch is not None:
            return ir.called_function, ir.dispatch
    return None


def function_operands(ir: Operation) -> Iterator[FunctionContract]:
    """The functions and modifiers of contracts ir uses as values."""
    for value in ir.read:
        if isinstance(value, FunctionContract):
            yield value


def _resolution_contract(function: FunctionContract, site: DispatchSite) -> "Contract":
    """The contract the references of function's body are bound in. The generated functions
    initializing state variables (slitherConstructorVariables, ...) hold the initializers of
    the inherited variables as they were bound in the contract declaring each variable."""
    if function.is_constructor_variables:
        return site.declarer
    return function.contract


def _check_operation(function: FunctionContract, node: "Node", ir: Operation) -> list[str]:
    problems: list[str] = []
    where = f"{function.contract.name}::{function.canonical_name} node {node.node_id} ({ir})"
    target = call_target(ir)
    if target is not None:
        called, site = target
        if site is None:
            if called.contract is not called.contract_declarer:
                problems.append(f"{where}: the call to a copy has no dispatch site")
        elif resolve_site(site, _resolution_contract(function, site)) is not called:
            resolved = resolve_site(site, _resolution_contract(function, site))
            problems.append(f"{where}: the site resolves to {resolved.contract.name}::{resolved}")
    for value in function_operands(ir):
        if value not in node.dispatch_sites:
            if value.contract is not value.contract_declarer:
                problems.append(f"{where}: the copy {value} used as a value has no site")
            continue
        site = node.dispatch_sites[value]
        if site is None:
            problems.append(f"{where}: {value} is referred to by different sites")
        elif resolve_site(site, _resolution_contract(function, site)) is not value:
            problems.append(f"{where}: the site of the value {value} resolves elsewhere")
    return problems


def _reference(node: "Node", function: FunctionContract) -> Reference:
    if function in node.dispatch_sites:
        return node.dispatch_sites[function]
    return function


def _invariant(node: "Node", ir: Operation) -> tuple[object, ...]:
    """What must be the same for ir in every contract running its body."""
    target = call_target(ir)
    called: Reference = None
    if target is not None:
        called = target[1] if target[1] is not None else target[0]
    operands = tuple(_reference(node, value) for value in function_operands(ir))
    return type(ir), called, operands


def copy_differences(declaration: FunctionContract, copy: FunctionContract) -> list[str]:
    """Where the IR of copy differs from the IR of declaration, references replaced by sites."""
    where = f"{copy.contract.name}::{copy.canonical_name}"
    if len(declaration.nodes) != len(copy.nodes):
        return [f"{where}: {len(copy.nodes)} nodes, the declaration has {len(declaration.nodes)}"]
    problems: list[str] = []
    for node, node_copy in zip(declaration.nodes, copy.nodes, strict=True):
        if len(node.irs) != len(node_copy.irs):
            problems.append(f"{where} node {node.node_id}: the IR differs from the declaration")
            continue
        for ir, ir_copy in zip(node.irs, node_copy.irs, strict=True):
            if _invariant(node, ir) != _invariant(node_copy, ir_copy):
                problems.append(f"{where} node {node.node_id}: {ir_copy} differs from {ir}")
    return problems
