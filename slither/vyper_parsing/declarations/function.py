"""
Parsing of a Vyper function definition (or interface function declaration).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from slither.core.declarations.visibility import Visibility
from slither.core.declarations.function import FunctionType, ModifierStatements
from slither.core.declarations.function_contract import FunctionContract
from slither.core.declarations.modifier import Modifier
from slither.core.expressions.expression import Expression
from slither.vyper_parsing.ast.types import (
    ASTNode,
    Call,
    DeclRef,
    EllipsisNode,
    Expr,
    FunctionDef,
    Name,
    Pass,
    Tuple,
)
from slither.vyper_parsing.expressions.context import ExpressionContext
from slither.vyper_parsing.expressions.expression_parsing import parse_expression
from slither.vyper_parsing.type_parsing import parse_return_annotation
from slither.vyper_parsing.variables.local_variable import new_local_variable

if TYPE_CHECKING:
    from slither.vyper_parsing.declarations.contract import ContractVyper

# Name of the modifier that models Vyper's reentrancy lock. Vyper >= 0.4 has a single lock
# shared by every ``@nonreentrant`` function of the contract.
NONREENTRANT_LOCK = "nonreentrant"

_MUTABILITIES = ("view", "pure", "payable", "nonpayable")


def _decorator_names(definition: FunctionDef) -> list[str]:
    names: list[str] = []
    for decorator in definition.decorators:
        if isinstance(decorator, Name):
            names.append(decorator.id)
        elif isinstance(decorator, Call) and isinstance(decorator.func, Name):
            names.append(decorator.func.id)
    return names


def is_internal_definition(definition: FunctionDef) -> bool:
    """Functions are internal unless decorated with ``@external`` or ``@deploy``."""
    names = _decorator_names(definition)
    return "external" not in names and "deploy" not in names


def _interface_mutability(definition: FunctionDef) -> str | None:
    """Inline interfaces declare the mutability in the body (``def f(): view``)."""
    for statement in definition.body:
        if isinstance(statement, Expr) and isinstance(statement.value, Name):
            if statement.value.id in _MUTABILITIES:
                return statement.value.id
    return None


def _is_empty(body: list[ASTNode]) -> bool:
    for statement in body:
        if isinstance(statement, Pass):
            continue
        if isinstance(statement, Expr) and isinstance(statement.value, (Name, EllipsisNode)):
            continue
        return False
    return True


class FunctionVyper:  # pylint: disable=too-many-instance-attributes
    def __init__(
        self,
        function: FunctionContract,
        definition: FunctionDef,
        module: ContractVyper,
        contract_parser: ContractVyper,
        arity: int | None = None,
    ) -> None:
        self._function = function
        self._definition = definition
        self.module = module
        self.contract_parser = contract_parser
        # Interface functions with default arguments have one ABI function per number of
        # arguments (``f(a)`` and ``f(a,b)`` have different selectors): arity selects one. A
        # call passes every argument of the selected function: the callee supplies the others,
        # so interface defaults (``...`` since Vyper 0.5) are not values
        self._arguments = definition.args.args[:arity]
        self._defaults = definition.args.defaults if arity is None else []
        function.name = definition.name
        function.id = definition.node_id
        function.has_documentation = definition.doc_string is not None
        self.context = ExpressionContext(
            module=module, contract=function.contract, function=function
        )
        self.is_nonreentrant = False
        self._parse_decorators()
        self._set_function_type()
        module.unit.register_function_parser(function, self)

    @property
    def underlying_function(self) -> FunctionContract:
        return self._function

    @property
    def definition(self) -> FunctionDef:
        return self._definition

    def _parse_decorators(self) -> None:
        names = _decorator_names(self._definition)
        function = self._function
        in_interface = not self.module.is_module
        if "external" in names or "deploy" in names or in_interface:
            function.visibility = Visibility.EXTERNAL
        else:
            function.visibility = Visibility.INTERNAL
        mutability = next((n for n in names if n in _MUTABILITIES), None)
        if mutability is None and in_interface:
            mutability = _interface_mutability(self._definition)
        function.view = mutability == "view"
        function.pure = mutability == "pure"
        function.payable = mutability == "payable"
        function.returns_raw = "raw_return" in names
        self.is_nonreentrant = self._nonreentrant(names, mutability == "pure")

    def _nonreentrant(self, names: list[str], is_pure: bool) -> bool:
        if is_pure or not self.module.is_module:
            return False
        if self.module.nonreentrancy_by_default and self._function.visibility == "external":
            return "reentrant" not in names and self._definition.name != "__init__"
        return "nonreentrant" in names

    def _set_function_type(self) -> None:
        if self._definition.name == "__init__":
            self._function.function_type = FunctionType.CONSTRUCTOR
        elif self._definition.name == "__default__":
            self._function.function_type = FunctionType.FALLBACK
        else:
            self._function.function_type = FunctionType.NORMAL

    # region Signature

    def analyze_params(self) -> None:
        compilation_unit = self._function.compilation_unit
        arguments = self._definition.args
        self._function.parameters_src().set_offset(arguments.src, compilation_unit)
        for arg in self._arguments:
            variable = new_local_variable(arg.arg, arg.annotation, self.module, arg.src)
            variable.set_function(self._function)
            self._function.add_parameters(variable)
            self._function.variables_as_dict[arg.arg] = variable
            self.context.locals_by_decl[
                DeclRef(source_id=self.module.source_id, node_id=arg.node_id)
            ] = variable
            self.context.locals_by_name[arg.arg] = variable
        self._function._default_args_as_expressions = self.default_arguments()

        returns = self._definition.returns
        if returns is None:
            return
        self._function.returns_src().set_offset(returns.src, compilation_unit)
        elements = returns.elements if isinstance(returns, Tuple) else [returns]
        for element, return_type in zip(
            elements, parse_return_annotation(returns, self.module), strict=True
        ):
            variable = new_local_variable("", return_type, self.module, element.src)
            variable.set_function(self._function)
            self._function.add_return(variable)

    def default_arguments(self) -> list[Expression]:
        """Default values of the trailing parameters, lowered in the module that declares them."""
        context = self.module.declaration_context()
        return [parse_expression(d, context) for d in self._defaults]

    # endregion
    # region Body

    def analyze_content(self) -> None:
        from slither.vyper_parsing.cfg.builder import CFGBuilder

        body = self._definition.body
        # Functions of modules are implemented, even when their body is only `pass` (a hook
        # meant to be left empty); interface functions only declare a signature
        self._function.is_empty = _is_empty(body)
        self._function.is_implemented = self.module.is_module
        if not self.module.is_module:
            return
        CFGBuilder(self).build(body)
        if self.is_nonreentrant:
            self._add_lock_modifier()

    def _add_lock_modifier(self) -> None:
        entry_point = self._function.entry_point
        assert entry_point is not None
        self._function.add_modifier(
            ModifierStatements(
                modifier=self._lock_modifier(), entry_point=entry_point, nodes=[entry_point]
            )
        )

    def _lock_modifier(self) -> Modifier:
        """The reentrancy lock of the contract, which the contract declares on first use"""
        contract = self._function.contract
        modifiers = {modifier.full_name: modifier for modifier in contract.modifiers}
        lock = modifiers.get(f"{NONREENTRANT_LOCK}()")
        if lock is not None:
            return lock
        compilation_unit = contract.compilation_unit
        lock = Modifier(compilation_unit)
        lock.name = NONREENTRANT_LOCK
        lock.visibility = Visibility.INTERNAL
        lock.set_offset(self._definition.src, compilation_unit)
        lock.set_contract(contract)
        lock.set_contract_declarer(contract)
        modifiers[lock.full_name] = lock
        contract.set_modifiers(modifiers)
        compilation_unit.add_modifier(lock)
        return lock

    # endregion
