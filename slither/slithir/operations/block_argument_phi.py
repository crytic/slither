from typing import TYPE_CHECKING

from slither.slithir.exceptions import SlithIRError
from slither.slithir.operations.phi import Phi
from slither.slithir.variables.local_variable import LocalIRVariable
from slither.slithir.variables.state_variable import StateIRVariable

if TYPE_CHECKING:
    from slither.core.cfg.node import Node


class BlockArgumentPhi(Phi):
    """Phi view of one SSA block parameter of a node.

    The parameter is the lvalue; the rvalues are the arguments that the
    predecessors of the node pass for it (Node.ssa_jump_args), in the order of
    Node.fathers. The block parameters and jump arguments are the source of
    truth: this view cannot be modified.
    """

    def __init__(self, parameter: LocalIRVariable | StateIRVariable, node: "Node") -> None:
        super().__init__(parameter, set(node.fathers))
        self._block = node
        self._parameter = parameter

    @property
    def block(self) -> "Node":
        return self._block

    @property
    def parameter(self) -> LocalIRVariable | StateIRVariable:
        return self._parameter

    @property
    def rvalues(self) -> list[LocalIRVariable | StateIRVariable]:
        position = next(
            i for i, param in enumerate(self._block.ssa_block_params) if param is self._parameter
        )
        values: list[LocalIRVariable | StateIRVariable] = []
        seen: set[Node] = set()
        for father in self._block.fathers:
            if father in seen:
                continue
            seen.add(father)
            args = father.ssa_jump_args(self._block)
            if args is not None:
                values.append(args[position])
        return values

    @rvalues.setter
    def rvalues(self, vals: list[LocalIRVariable | StateIRVariable]) -> None:
        raise SlithIRError(
            f"{self.lvalue} is a block parameter: set the jump arguments of its predecessors"
        )
