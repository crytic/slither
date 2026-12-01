"""
The bindings of inherited functions and modifiers.

A function or modifier declared in D is parsed, lowered to SlithIR and put in SSA form once,
as the declaration. Every contract inheriting it lists a binding of it (`Contract.functions`,
`Contract.modifiers`): a view of the declaration with its own contract. The body (nodes,
variables, parameters, IR, SSA) is the declaration's, so `node.function` is the declaration.
What depends on the contract the body runs in is the binding's own: the targets of its calls
and what follows them (`_calls`, the `_all_*` caches), its SSA links, its analysis context,
its overrides and shadowing, and the functions it is reached from.
"""

from typing import Any

from slither.analyses.manager import AnalysisContext
from slither.core.declarations.contract import Contract
from slither.core.declarations.function_contract import FunctionContract
from slither.core.declarations.modifier import Modifier
from slither.core.declarations.solidity_variables import SolidityVariable
from slither.slithir.operations import HighLevelCall

_BINDING_FIELDS = frozenset(
    {
        "_contract",
        "_declaration",
        "_context",
        "_ssa_links",
        "_calls",
        "_is_shadowed",
        "_shadows",
        "_overrides",
        "_overridden_by",
        "_reachable_from_nodes",
        "_reachable_from_functions",
        "_is_protected",
        "_can_reenter",
        "_can_send_eth",
    }
)


def _is_binding_field(name: str) -> bool:
    return name in _BINDING_FIELDS or name.startswith("_all_")


class _Bound:
    """Reads the attributes it does not hold from the declaration, and writes them there."""

    has_own_body = False

    def __getattr__(self, name: str) -> Any:
        if _is_binding_field(name):
            # A cache of the binding not computed yet (the _all_* ones start as None)
            if name.startswith("_all_"):
                return None
            raise AttributeError(name)
        return getattr(object.__getattribute__(self, "_declaration"), name)

    def __setattr__(self, name: str, value: Any) -> None:
        # A property's setter runs on the binding, and writes its fields as they are routed
        if _is_binding_field(name) or isinstance(getattr(type(self), name, None), property):
            object.__setattr__(self, name, value)
        else:
            setattr(object.__getattribute__(self, "_declaration"), name, value)


class BoundFunction(_Bound, FunctionContract):
    """The binding of a function declared in a base contract."""

    @property
    def high_level_calls(self) -> list[tuple[Contract, HighLevelCall]]:
        """Deprecated (`Function.high_level_calls`): the body's calls to `this` reach the
        binding's contract."""
        this = SolidityVariable("this")
        return [
            (self.contract if ir.destination == this else contract, ir)
            for contract, ir in FunctionContract.high_level_calls.fget(self)
        ]


class BoundModifier(_Bound, Modifier):
    """The binding of a modifier declared in a base contract."""


def bind(declaration: FunctionContract, contract: Contract) -> FunctionContract:
    """The binding of declaration (a function or modifier of a base of contract) in contract."""
    cls = BoundModifier if isinstance(declaration, Modifier) else BoundFunction
    binding = object.__new__(cls)
    object.__setattr__(binding, "_declaration", declaration)
    binding._contract = contract
    binding._context = AnalysisContext(declaration.compilation_unit)
    binding._ssa_links = None
    binding._calls = None
    binding._is_shadowed = False
    binding._shadows = False
    binding._overrides = []
    binding._overridden_by = []
    binding._reachable_from_nodes = set()
    binding._reachable_from_functions = set()
    binding._is_protected = None
    binding._can_reenter = None
    binding._can_send_eth = None
    return binding
