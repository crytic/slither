from slither.core.declarations import Function, SolidityVariable
from slither.core.declarations.contract import Contract
from slither.core.variables import Variable
from slither.core.solidity_types import UserDefinedType
from slither.slithir.operations import Call, OperationWithLValue
from slither.slithir.utils.utils import CallArgumentValue, LVALUE
from slither.slithir.utils.utils import is_valid_lvalue
from slither.slithir.variables.temporary import TemporaryVariable
from slither.slithir.variables.temporary_ssa import TemporaryVariableSSA


class NewContract(Call, OperationWithLValue):
    def __init__(
        self,
        contract_name: UserDefinedType,
        lvalue: LVALUE,
        names: list[str] | None = None,
    ) -> None:
        """
        #### Parameters
        names -
            For calls of the form f({argName1 : arg1, ...}), the names of parameters listed in call order.
            Otherwise, None.
        """
        assert isinstance(contract_name.type, Contract), (
            f"contract_name is {contract_name} of type {type(contract_name)}"
        )
        assert is_valid_lvalue(lvalue)
        super().__init__(names=names)
        self._contract_name = contract_name
        # todo create analyze to add the contract instance
        self._lvalue = lvalue
        self._call_value: Variable | SolidityVariable | None = None
        self._call_salt: Variable | SolidityVariable | None = None

    @property
    def call_value(self) -> Variable | SolidityVariable | None:
        return self._call_value

    @call_value.setter
    def call_value(self, v: Variable | SolidityVariable | None) -> None:
        self._call_value = v

    @property
    def call_salt(self) -> Variable | SolidityVariable | None:
        return self._call_salt

    @call_salt.setter
    def call_salt(self, s: Variable | SolidityVariable | None) -> None:
        self._call_salt = s

    @property
    def contract_name(self) -> UserDefinedType:
        return self._contract_name

    @property
    def read(self) -> list[CallArgumentValue]:
        all_read: list[CallArgumentValue | None] = [
            self.call_salt,
            self.call_value,
            *self._unroll(self.arguments),
        ]
        # remove None
        return [x for x in all_read if x is not None]

    @property
    def contract_created(self) -> Contract:
        contract = self.contract_name.type
        # Checked in the constructor
        assert isinstance(contract, Contract)
        return contract

    ###################################################################################
    ###################################################################################
    # region Analyses
    ###################################################################################
    ###################################################################################

    def can_reenter(self, callstack: list[Function | Variable] | None = None) -> bool:
        """
        Must be called after slithIR analysis pass
        For Solidity > 0.5, filter access to public variables and constant/pure/view
        For call to this. check if the destination can re-enter
        :param callstack: check for recursion
        :return: bool
        """
        callstack = [] if callstack is None else callstack
        constructor = self.contract_created.constructor
        if constructor is None:
            return False
        if constructor in callstack:
            return False
        callstack = callstack + [constructor]
        return constructor.can_reenter(callstack)

    def can_send_eth(self) -> bool:
        """
        Must be called after slithIR analysis pass
        :return: bool
        """
        return self._call_value is not None

    # endregion

    def __str__(self) -> str:
        options = ""
        if self.call_value:
            options = f"value:{self.call_value} "
        if self.call_salt:
            options += f"salt:{self.call_salt} "
        args = [str(a) for a in self.arguments]
        lvalue = self.lvalue
        assert lvalue is not None
        return f"{lvalue}({lvalue.type}) = new {self.contract_name}({','.join(args)}) {options}"
