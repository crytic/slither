from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from slither.core.declarations.contract import Contract
from slither.core.declarations.function_contract import FunctionContract
from slither.core.variables.local_variable import LocalVariable
from slither.vyper_parsing.ast.types import DeclRef

if TYPE_CHECKING:
    from slither.core.compilation_unit import SlitherCompilationUnit
    from slither.vyper_parsing.declarations.contract import ContractVyper


@dataclass(frozen=True)
class ExpressionContext:
    """
    Where an expression is lowered.

    ``module`` is the module the code is written in: it resolves ``self.x``, constants and
    imports. ``contract`` is the contract the code is analyzed in, which differs from the
    module's contract for the code of an imported module. The local variables are filled by
    the function parser as declarations are lowered.
    """

    module: ContractVyper
    contract: Contract
    function: FunctionContract | None
    locals_by_decl: dict[DeclRef, LocalVariable] = field(default_factory=dict)
    locals_by_name: dict[str, LocalVariable] = field(default_factory=dict)

    @property
    def compilation_unit(self) -> SlitherCompilationUnit:
        return self.contract.compilation_unit

    def find_local(self, name: str, decl: DeclRef | None) -> LocalVariable | None:
        if decl is not None and decl in self.locals_by_decl:
            return self.locals_by_decl[decl]
        return self.locals_by_name.get(name)
