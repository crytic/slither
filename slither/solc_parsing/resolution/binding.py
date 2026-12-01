"""
Binding of resolved names to slither's declarations.

The resolver (slither.solc_parsing.resolution.resolver) gives every name the AST id of the
declaration it denotes. Binding maps that id to the slither object created for the declaration
(DeclarationTable), then applies the two rules that depend on the contract a body is analyzed in,
and that are not name resolution (slither.core.declarations.dispatch implements them; the
parser records the DispatchSite of each reference so the IR can keep it):

- Virtual dispatch. slither analyzes an inherited function once per contract inheriting it. solc
  binds a call to "f" to the most derived "f" visible from the contract declaring the body, while
  in a derived contract the call reaches the most derived override in that contract's
  linearization. A function or modifier that is not private is rebound to its override in the
  contract the body is analyzed in; a private one to its copy in that contract.
- super. "super.f" reaches the next "f" after the contract declaring the body, in the
  linearization of the contract the body is analyzed in.

Local variables are bound through the function parser, as each copy of an inherited function
has its own local variables.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from slither.core.declarations.contract import Contract
from slither.core.declarations.contract_level import ContractLevel
from slither.core.declarations.dispatch import (
    Dispatch,
    DispatchSite,
    _resolve as resolve_site,
    bound_in,
    super_target,
)
from slither.core.declarations.function_contract import FunctionContract
from slither.core.declarations.solidity_variables import (
    SOLIDITY_FUNCTIONS,
    SOLIDITY_VARIABLES,
    SolidityFunction,
    SolidityVariable,
)
from slither.core.declarations.top_level import TopLevel
from slither.core.variables.variable import Variable
from slither.solc_parsing.ast import nodes as n
from slither.solc_parsing.exceptions import VariableNotFound

if TYPE_CHECKING:
    from slither.core.declarations import Function
    from slither.solc_parsing.declarations.caller_context import CallerContextExpression

# What a name can denote: a declaration, or a builtin
Bound = Variable | TopLevel | ContractLevel | Contract | SolidityVariable | SolidityFunction


class DeclarationTable:
    """The slither object of each declaration, by AST id."""

    def __init__(self, uses: dict[int, int] | None = None) -> None:
        self._objects: dict[int, object] = {}
        # The number of names bound to each declaration, by id() of its object
        self._uses: dict[int, int] = {} if uses is None else uses

    def register(self, ast_id: int | None, declaration: object) -> None:
        if ast_id is not None:
            self._objects[ast_id] = declaration

    def get(self, ast_id: int | None) -> object | None:
        if ast_id is None:
            return None
        return self._objects.get(ast_id)

    def use(self, ast_id: int | None) -> object | None:
        """get, counting a use of the declaration: a name of the source bound to it"""
        declaration = self.get(ast_id)
        if declaration is not None:
            self._uses[id(declaration)] = self._uses.get(id(declaration), 0) + 1
        return declaration


def bind(reference: int | None, name: str | None, caller_context: CallerContextExpression) -> Bound:
    """
    The declaration a resolved name denotes, in the context it is analyzed in.
    name is only used for builtins, which have no declaration.
    """
    return bind_with_site(reference, name, caller_context)[0]


def bind_with_site(
    reference: int | None, name: str | None, caller_context: CallerContextExpression
) -> tuple[Bound, DispatchSite | None]:
    """bind, and the dispatch site of the name if it denotes a function or modifier of a
    contract (see slither.core.declarations.dispatch)."""
    local = _local_variable(reference, caller_context)
    if local is not None:
        return local, None
    declaration = caller_context.slither_parser.declarations.use(reference)
    if declaration is not None:
        return dispatch(declaration, caller_context), dispatch_site(declaration, caller_context)
    if name is not None:
        builtin = builtin_of(name)
        if builtin is not None:
            return builtin, None
    raise VariableNotFound(
        f"{name} (declaration {reference}) is not declared in the context of "
        f"{_describe(caller_context)}"
    )


def bind_function(path: n.IdentifierPath, caller_context: CallerContextExpression) -> Function:
    """The free or library function a path of "using {f} for T" names."""
    from slither.core.declarations import Function

    function = caller_context.slither_parser.declarations.use(path.referenced_declaration)
    if not isinstance(function, Function):
        raise VariableNotFound(
            f"{path.name} at {path.src} does not name a function (declaration "
            f"{path.referenced_declaration}) in the context of {_describe(caller_context)}"
        )
    return function


def _local_variable(
    reference: int | None, caller_context: CallerContextExpression
) -> Variable | None:
    from slither.solc_parsing.declarations.function import FunctionSolc

    if reference is None or not isinstance(caller_context, FunctionSolc):
        return None
    local = caller_context.variables_renamed.get(reference)
    return None if local is None else local.underlying_variable


def builtin_of(name: str) -> SolidityVariable | SolidityFunction | None:
    """A builtin; functions are named with their parameter types, as in "require(bool)"."""
    if name in SOLIDITY_VARIABLES:
        return SolidityVariable(name)
    if name in SOLIDITY_FUNCTIONS:
        return SolidityFunction(name)
    return None


def analyzed_contract(caller_context: CallerContextExpression) -> Contract | None:
    """The contract a body is analyzed in: the most derived contract for an inherited body."""
    from slither.solc_parsing.declarations.contract import ContractSolc
    from slither.solc_parsing.declarations.function import FunctionSolc

    if isinstance(caller_context, ContractSolc):
        return caller_context.underlying_contract
    if isinstance(caller_context, FunctionSolc):
        function = caller_context.underlying_function
        if isinstance(function, FunctionContract):
            return function.contract
    return None


def body_declarer(caller_context: CallerContextExpression) -> Contract | None:
    """The contract declaring the body being analyzed (the contract itself outside functions)."""
    from slither.solc_parsing.declarations.contract import ContractSolc
    from slither.solc_parsing.declarations.function import FunctionSolc

    if isinstance(caller_context, ContractSolc):
        return caller_context.underlying_contract
    if isinstance(caller_context, FunctionSolc):
        function = caller_context.underlying_function
        if isinstance(function, FunctionContract):
            return function.contract_declarer
    return None


def dispatch_site(
    declaration: object, caller_context: CallerContextExpression, kind: Dispatch = Dispatch.VIRTUAL
) -> DispatchSite | None:
    """The site of a reference to declaration, if it is a function or modifier of a contract
    referenced from a contract's body."""
    if not isinstance(declaration, FunctionContract):
        return None
    declarer = body_declarer(caller_context)
    if declarer is None:
        return None
    if declaration.visibility == "private":
        # A private function is never overridden
        kind = Dispatch.STATIC
    return DispatchSite(declaration, kind, declarer)


def dispatch(declaration: object, caller_context: CallerContextExpression) -> Bound:
    """Rebind a function or modifier to its implementation in the analyzed contract."""
    if not isinstance(declaration, (Variable, TopLevel, ContractLevel, Contract)):
        # An imported module, which only qualifies a name (M.X)
        raise VariableNotFound(
            f"{declaration} is not a value in the context of {_describe(caller_context)}"
        )
    site = dispatch_site(declaration, caller_context)
    if site is None:
        return declaration
    return resolve_site(site, analyzed_contract(caller_context))


def static_site(
    reference: int | None, caller_context: CallerContextExpression
) -> DispatchSite | None:
    """
    The site of the function or modifier a qualified path such as `A.m` names: the declaration
    itself, with no virtual dispatch. None if reference is not a function.
    """
    declaration = caller_context.slither_parser.declarations.get(reference)
    return dispatch_site(declaration, caller_context, Dispatch.STATIC)


def bind_static(reference: int | None, caller_context: CallerContextExpression) -> Bound | None:
    """The function or modifier a qualified path such as `A.m` names, in the analyzed contract."""
    caller_context.slither_parser.declarations.use(reference)
    site = static_site(reference, caller_context)
    if site is None:
        declaration = caller_context.slither_parser.declarations.get(reference)
        return declaration if isinstance(declaration, FunctionContract) else None
    return resolve_site(site, analyzed_contract(caller_context))


def super_site(full_name: str, caller_context: CallerContextExpression) -> DispatchSite | None:
    """The site of "super.<full_name>": its target is what it reaches in the declaring contract."""
    from slither.solc_parsing.declarations.function import FunctionSolc

    assert isinstance(caller_context, FunctionSolc)
    function = caller_context.underlying_function
    assert isinstance(function, FunctionContract)
    declarer = function.contract_declarer
    target = super_target(full_name, declarer, declarer)
    if target is None:
        return None
    return DispatchSite(target, Dispatch.SUPER, declarer)


def bind_super(full_name: str, caller_context: CallerContextExpression) -> FunctionContract | None:
    """The function or modifier "super.<full_name>" reaches in the analyzed contract."""
    from slither.solc_parsing.declarations.function import FunctionSolc

    assert isinstance(caller_context, FunctionSolc)
    function = caller_context.underlying_function
    assert isinstance(function, FunctionContract)
    target = super_target(full_name, function.contract, function.contract_declarer)
    return None if target is None else bound_in(function.contract, target)


def _describe(caller_context: CallerContextExpression) -> str:
    contract = analyzed_contract(caller_context)
    if contract is not None and contract.source_mapping is not None:
        return f"{contract.name} ({contract.source_mapping.to_detailed_str()})"
    return type(caller_context).__name__
