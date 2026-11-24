from slither.tools.mutator.mutators.abstract_mutator import AbstractMutator
from slither.tools.mutator.utils.initialization import remove_initializations
from slither.tools.mutator.utils.patch import MutationResult


class MVIV(AbstractMutator):
    NAME = "MVIV"
    HELP = "variable initialization using a value"

    def _mutate(self) -> MutationResult:
        return remove_initializations(self, literal=True)
