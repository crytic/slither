from typing import TYPE_CHECKING

from slither.slithir.utils.utils import is_valid_lvalue
from slither.slithir.operations.phi import Phi
from slither.slithir.variables.local_variable import LocalIRVariable

from slither.slithir.operations.high_level_call import HighLevelCall
from slither.slithir.operations.internal_call import InternalCall
from slither.slithir.operations.internal_dynamic_call import InternalDynamicCall
from slither.slithir.operations.low_level_call import LowLevelCall
from slither.slithir.operations.solidity_call import SolidityCall
from slither.slithir.variables.state_variable import StateIRVariable

if TYPE_CHECKING:
    from slither.core.cfg.node import Node

# An operation after which the state may have changed: a call, or an assembly builtin writing
# storage or calling (slither.slithir.utils.ssa_builder.may_modify_state)
StateChange = InternalCall | HighLevelCall | InternalDynamicCall | LowLevelCall | SolidityCall


class PhiCallback(Phi):
    def __init__(
        self,
        left_variable: StateIRVariable,
        nodes: set["Node"],
        call_ir: StateChange | None,
        rvalue: StateIRVariable,
    ) -> None:
        assert is_valid_lvalue(left_variable)
        assert isinstance(nodes, set)
        super().__init__(left_variable, nodes)
        self._call_ir = call_ir
        self._rvalues = [rvalue]
        self._rvalue_no_callback = rvalue

    @property
    def callee_ir(self) -> StateChange | None:
        """The call after which the state may have changed (None: a modifier's placeholder)"""
        return self._call_ir

    @property
    def rvalue_no_callback(self) -> StateIRVariable:
        """
        rvalue if callback are not considered
        """
        return self._rvalue_no_callback

    def __str__(self) -> str:
        lvalue = self.lvalue
        assert lvalue is not None
        rvalues = [
            v.ssa_name if isinstance(v, (StateIRVariable, LocalIRVariable)) else str(v)
            for v in self._rvalues
        ]
        return f"{lvalue}({lvalue.type}) := \u03d5({rvalues})"
