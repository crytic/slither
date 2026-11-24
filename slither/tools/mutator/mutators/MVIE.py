from slither.tools.mutator.mutators.abstract_mutator import AbstractMutator
from slither.tools.mutator.utils.initialization import remove_initializations
from slither.tools.mutator.utils.patch import MutationResult


class MVIE(AbstractMutator):
    NAME = "MVIE"
    HELP = "variable initialization using an expression"

    def _mutate(self) -> MutationResult:
        return remove_initializations(self, literal=False)
