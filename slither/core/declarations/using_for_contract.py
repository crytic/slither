from slither.core.declarations.contract_level import ContractLevel
from slither.utils.using_for import USING_FOR


class UsingForContract(ContractLevel):
    """A `using ... for ...` directive in a contract, with its source mapping.

    using_for maps the type (or "*") to what this directive attaches. Contract.using_for merges
    the contract's directives with the ones it inherits.
    """

    def __init__(self) -> None:
        super().__init__()
        self._using_for: USING_FOR = {}

    @property
    def using_for(self) -> USING_FOR:
        return self._using_for
