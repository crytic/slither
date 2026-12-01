"""
Dispatch of references to the functions and modifiers of contracts.

A function body declared in contract D runs in every contract inheriting D. Most of its IR is
the same in all of them; what differs is the function or modifier some references reach:

- VIRTUAL: a call `f()`, a modifier `m`, or a function value `f` reaches the most derived
  override of `f` in the linearization of the contract the body runs in;
- STATIC: a private function, or a qualified `A.f` / `A.m`, reaches that declaration itself,
  bound to the contract the body runs in;
- SUPER: `super.f` reaches the next `f` after D in the linearization of the contract the body
  runs in (it differs from D's own view under diamond inheritance), bound to that contract:
  its body runs on the contract's state, and its own dispatch sites resolve there.

A `DispatchSite` records such a reference in a form that is the same for every contract
inheriting the body: what solc binds the name to (seen from D), the kind of dispatch, and D.
`_resolve` gives the target of a site in a given contract. It is the only place where these
rules live: the parser binds references through it, and the IR keeps the site of each call
target (`InternalCall.dispatch`, `HighLevelCall.dispatch` for `this.f()`) and of each function
value (`Node.dispatch_sites`). Clients do not resolve sites: the calls of a binding carry their
targets (`slither.core.declarations.binding.Call.target`).
"""

from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from slither.core.declarations.contract import Contract
    from slither.core.declarations.function import Function
    from slither.core.declarations.function_contract import FunctionContract


class Dispatch(Enum):
    VIRTUAL = "virtual"
    STATIC = "static"
    SUPER = "super"


@dataclass(frozen=True, slots=True)
class DispatchSite:
    """A reference to a contract's function or modifier, the same in every contract running
    the body that holds it.

    target: the declaration solc binds the reference to, seen from `declarer` (for SUPER, the
        function `super.f` reaches in `declarer` itself)
    declarer: the contract declaring the body that holds the reference
    """

    target: "FunctionContract"
    kind: Dispatch
    declarer: "Contract"


def resolve_bound(site: DispatchSite, contract: "Contract | None") -> "FunctionContract":
    """The function or modifier site reaches when its body runs in contract, once every
    contract has its functions (memoized by the contract; Call.target). The parser resolves
    with _resolve, as the copies it looks up do not all exist yet."""
    if contract is None:
        return site.target
    targets = contract.dispatch_targets
    target = targets.get(site)
    if target is None:
        target = _resolve(site, contract)
        targets[site] = target
    return target


def _resolve(site: DispatchSite, contract: "Contract | None") -> "FunctionContract":
    """The function or modifier site reaches when its body runs in contract."""
    from slither.core.declarations.function_contract import FunctionContract

    if contract is None:
        return site.target
    if site.kind is Dispatch.SUPER:
        found = super_target(site.target.full_name, contract, site.declarer)
        return site.target if found is None else bound_in(contract, found)
    target = site.target
    if site.kind is Dispatch.STATIC:
        return bound_in(contract, target)
    if target.contract_declarer not in contract.inheritance:
        # Not inherited: the body runs in the contract declaring the function
        return target
    override = _available(contract, target).get(target.full_name)
    return override if isinstance(override, FunctionContract) else target


def bound_in(contract: "Contract", declaration: "FunctionContract") -> "FunctionContract":
    """The function or modifier of contract for declaration (itself if contract lacks it)."""
    from slither.core.declarations.modifier import Modifier

    members = contract.modifiers if isinstance(declaration, Modifier) else contract.functions
    if declaration in members or declaration.id in (None, 0):
        # Generated functions (slitherConstructorVariables, ...) have no AST id and no copies
        return declaration
    return next((f for f in members if f.id == declaration.id), declaration)


def declaration_of(function: "FunctionContract") -> "FunctionContract":
    """The declaration a function or modifier of a contract is a copy of (itself if it is not
    a copy)."""
    return bound_in(function.contract_declarer, function)


def super_target(
    full_name: str, contract: "Contract", declarer: "Contract"
) -> "FunctionContract | None":
    """The function or modifier `super.<full_name>` reaches from a body declared in declarer,
    running in contract: the next implementation after declarer in its linearization (solc
    skips the declarations without a body, of interfaces and abstract contracts)."""
    linearization = contract.inheritance
    start = linearization.index(declarer) + 1 if declarer in linearization else 0
    for base in linearization[start:]:
        for candidate in base.functions_declared + base.modifiers_declared:
            if candidate.full_name == full_name and candidate.is_implemented:
                return candidate
    return None


def _available(contract: "Contract", target: "FunctionContract") -> dict[str, "Function"]:
    from slither.core.declarations.modifier import Modifier

    if isinstance(target, Modifier):
        return dict(contract.available_modifiers_as_dict())
    return contract.available_functions_as_dict()
