from typing import TYPE_CHECKING

from slither.slithir.utils.utils import is_valid_lvalue
from slither.slithir.operations.phi import Phi

from slither.slithir.operations.high_level_call import HighLevelCall
from slither.slithir.operations.internal_call import InternalCall
from slither.slithir.operations.internal_dynamic_call import InternalDynamicCall
from slither.slithir.operations.low_level_call import LowLevelCall
from slither.slithir.variables.state_variable import StateIRVariable

if TYPE_CHECKING:
    from slither.core.cfg.node import Node


class PhiCallback(Phi):
    def __init__(
        self,
        left_variable: StateIRVariable,
        nodes: set["Node"],
        call_ir: InternalCall | HighLevelCall | InternalDynamicCall | LowLevelCall | None,
        rvalue: StateIRVariable,
    ) -> None:
        assert is_valid_lvalue(left_variable)
        assert isinstance(nodes, set)
        super().__init__(left_variable, nodes)
        self._call_ir = call_ir
        self._rvalues = [rvalue]
        self._rvalue_no_callback = rvalue

    @property
    def callee_ir(self) -> InternalCall | HighLevelCall | InternalDynamicCall | LowLevelCall | None:
        """The call after which the state may have changed (None: a modifier's placeholder)"""
        return self._call_ir

    @property
    def read(self) -> list[StateIRVariable]:
        return self.rvalues

    @property
    def rvalues(self):
        return self._rvalues

    @rvalues.setter
    def rvalues(self, vals):
        self._rvalues = vals

    @property
    def rvalue_no_callback(self):
        """
        rvalue if callback are not considered
        """
        return self._rvalue_no_callback

    @property
    def nodes(self):
        return self._nodes

    def __str__(self):
        return f"{self.lvalue}({self.lvalue.type}) := \u03d5({[v.ssa_name for v in self._rvalues]})"
