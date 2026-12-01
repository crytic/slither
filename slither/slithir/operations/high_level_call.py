from slither.core.declarations import Contract, FunctionContract
from slither.core.solidity_types import ContractType
from slither.slithir.operations.call import Call
from slither.slithir.utils.utils import CallArgumentValue, LVALUE
from slither.slithir.operations.lvalue import OperationWithLValue
from slither.core.variables.state_variable import StateVariable
from slither.core.variables.variable import Variable
from slither.core.declarations.solidity_variables import SolidityVariable
from slither.core.declarations.function import Function

from slither.slithir.utils.utils import is_valid_lvalue
from slither.slithir.variables.constant import Constant
from slither.slithir.variables.reference import ReferenceVariable
from typing import TYPE_CHECKING
import warnings
from weakref import WeakKeyDictionary

if TYPE_CHECKING:
    from slither.core.declarations.dispatch import DispatchSite


class HighLevelCall(Call, OperationWithLValue[Variable | None]):
    """
    High level message call
    """

    __slots__ = (
        "_call_gas",
        "_call_value",
        "_destination",
        "_function_instance",
        "_function_name",
        "_nbr_arguments",
        "_type_call",
        "call_default",
        "dispatch",
        "skip_contract_check",
    )

    def __init__(
        self,
        destination: Variable | SolidityVariable | Contract,
        function_name: Constant,
        nbr_arguments: int,
        result: LVALUE | None,
        type_call: str,
        names: list[str] | None = None,
    ) -> None:
        """
        #### Parameters
        names -
            For calls of the form f({argName1 : arg1, ...}), the names of parameters listed in call order.
            Otherwise, None.
        """
        assert isinstance(function_name, Constant)
        assert is_valid_lvalue(result) or result is None
        self._check_destination(destination)
        super().__init__(names=names)
        # Contract is only possible for library call, which inherits from highlevelcall
        self._destination: Variable | SolidityVariable | Contract = destination
        self._function_name = function_name
        self._nbr_arguments = nbr_arguments
        self._type_call = type_call
        self._lvalue = result
        self._function_instance: Function | StateVariable | None = None
        # this.f(): the binding-invariant form of the target (slither.core.declarations.dispatch)
        self.dispatch: DispatchSite | None = None

        self._call_value: Variable | SolidityVariable | None = None
        self._call_gas: Variable | SolidityVariable | None = None
        # Vyper: the value of the call when the callee returns no data (default_return_value)
        self.call_default: Variable | None = None
        # Vyper: the call does not revert when the callee has no code (skip_contract_check)
        self.skip_contract_check = False

    # Development function, to be removed once the code is stable
    # It is overridden by LibraryCall
    def _check_destination(self, destination: Variable | SolidityVariable | Contract) -> None:
        assert isinstance(destination, (Variable, SolidityVariable))

    @property
    def call_value(self) -> Variable | SolidityVariable | None:
        return self._call_value

    @call_value.setter
    def call_value(self, v: Variable | SolidityVariable | None) -> None:
        self._call_value = v

    @property
    def call_gas(self) -> Variable | SolidityVariable | None:
        return self._call_gas

    @call_gas.setter
    def call_gas(self, v: Variable | SolidityVariable | None) -> None:
        self._call_gas = v

    @property
    def read(self) -> list[CallArgumentValue]:
        all_read: list[CallArgumentValue | None] = [
            self.destination,
            self.call_gas,
            self.call_value,
            *self._unroll(self.arguments),
            self.call_default,
        ]
        # remove None
        return [x for x in all_read if x is not None]

    @property
    def destination(self) -> Variable | SolidityVariable | Contract:
        """
        Return a variable or a solidityVariable
        Contract is only possible for LibraryCall

        Returns:

        """
        return self._destination

    @property
    def destination_contract(self) -> Contract | None:
        """The contract the call targets: the library of a library call, the calling contract
        for `this`, or the contract type of the destination. None when the destination is not
        a contract (for example `this` in a top level function).

        Deprecated: use `Call.target_contract` (slither.core.declarations.binding), which takes
        `this` from the binding the call runs in, not from the node's function."""
        warnings.warn(
            "HighLevelCall.destination_contract is deprecated: use Call.target_contract "
            "(slither.core.declarations.binding)",
            DeprecationWarning,
            stacklevel=2,
        )
        destination = self._destination
        if isinstance(destination, Contract):
            return destination
        if destination == SolidityVariable("this"):
            function = self.node.function
            return function.contract if isinstance(function, FunctionContract) else None
        dest_type = destination.type
        return dest_type.type if isinstance(dest_type, ContractType) else None

    @property
    def function_name(self) -> Constant:
        return self._function_name

    def set_target(self, target: Function | StateVariable | None) -> None:
        """Resolve the callee: a function, or a public state variable whose getter is called"""
        assert target is None or isinstance(target, (Function, StateVariable))
        self._function_instance = target

    @property
    def is_resolved(self) -> bool:
        """The callee is known: a function or a getter"""
        return self._function_instance is not None

    @property
    def called_function(self) -> Function | None:
        """The called function, or None if the call targets a state variable getter."""
        target = self._function_instance
        return target if isinstance(target, Function) else None

    @property
    def called_getter(self) -> StateVariable | None:
        """The state variable whose getter is called, or None if the call targets a function."""
        target = self._function_instance
        return target if isinstance(target, StateVariable) else None

    @property
    def nbr_arguments(self) -> int:
        return self._nbr_arguments

    @property
    def type_call(self) -> str:
        return self._type_call

    ###################################################################################
    ###################################################################################
    # region Analyses
    ###################################################################################
    ###################################################################################
    def is_static_call(self) -> bool:
        # If solidity >0.5, STATICCALL is used
        if self.compilation_unit.solc_version and self.compilation_unit.solc_version >= "0.5.0":
            function = self.called_function
            if function is not None and (function.view or function.pure):
                return True
            if self.called_getter is not None:
                return True
        return False

    def can_reenter(self, callstack: list[Function | Variable] | None = None) -> bool:
        """
        Must be called after slithIR analysis pass
        For Solidity > 0.5, filter access to public variables and constant/pure/view
        For call to this. check if the destination can re-enter
        :param callstack: check for recursion
        :return: bool
        """
        if self.is_static_call():
            return False
        if self.destination == SolidityVariable("this"):
            return self._this_call_can_reenter(callstack)
        destination = self.destination
        if isinstance(destination, ReferenceVariable):
            # An element or member of an annotated variable (`_tokens[i].f()`, #1800)
            origin = destination.points_to_origin
            if isinstance(origin, Variable) and not origin.is_reentrant:
                return False
        if isinstance(destination, Variable):
            if not destination.is_reentrant:
                return False
            if _is_cheatcode_address(destination):
                return False

        return True

    def _this_call_can_reenter(self, callstack: list[Function | Variable] | None) -> bool:
        """A call through `this` can reenter unless it calls a getter or recurses"""
        if self.called_getter is not None:
            return False
        function = self.called_function
        if function is not None:
            callstack = [] if callstack is None else callstack
            if function in callstack:
                return False
            # The answer does not depend on the callee, but this computes (and caches) whether
            # the callee can reenter while the callstack still tells its recursion
            function.can_reenter([*callstack, function])
        return True

    def can_send_eth(self) -> bool:
        """
        Must be called after slithIR analysis pass
        :return: bool
        """
        return self._call_value is not None

    # endregion
    ###################################################################################
    ###################################################################################
    # region Built in
    ###################################################################################
    ###################################################################################

    def __str__(self) -> str:
        value = ""
        gas = ""
        if self.call_value:
            value = f"value:{self.call_value}"
        if self.call_gas:
            gas = f"gas:{self.call_gas}"
        arguments = []
        if self.arguments:
            arguments = self.arguments

        txt = "{}HIGH_LEVEL_CALL, dest:{}({}), function:{}, arguments:{} {} {}"
        if not self.lvalue:
            lvalue = ""
        elif isinstance(self.lvalue.type, (list,)):
            lvalue = f"{self.lvalue}({','.join(str(x) for x in self.lvalue.type)}) = "
        else:
            lvalue = f"{self.lvalue}({self.lvalue.type}) = "
        destination = self.destination
        # A Contract destination only happens for LibraryCall, which overrides __str__
        assert not isinstance(destination, Contract)
        return txt.format(
            lvalue,
            destination,
            destination.type,
            self.function_name,
            [str(x) for x in arguments],
            value,
            gas,
        )


# Foundry's and HEVM's cheatcodes: address(uint160(uint256(keccak256("hevm cheat code")))). They
# are implemented by the test environment, which does not call back the caller
_CHEATCODES = 0x7109709ECFA91A80626FF3989D68F67F5B1DD12D


_cheatcode_variables: "WeakKeyDictionary[Variable, bool]" = WeakKeyDictionary()


def _is_cheatcode_address(destination: Variable) -> bool:
    """A constant state variable holding the cheatcode address (forge-std's `vm`)."""
    from slither.analyses.storage_pointer.propagation import folded_constant
    from slither.core.variables.state_variable import StateVariable

    if not isinstance(destination, StateVariable) or not destination.is_constant:
        return False
    known = _cheatcode_variables.get(destination)
    if known is None:
        value = folded_constant(destination)
        known = value is not None and value & ((1 << 160) - 1) == _CHEATCODES
        _cheatcode_variables[destination] = known
    return known
