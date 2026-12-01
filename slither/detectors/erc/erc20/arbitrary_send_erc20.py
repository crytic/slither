from slither.analyses.data_dependency.data_dependency import is_dependent
from slither.analyses.dataflow.explain import Flow, explain_tainted
from slither.core.cfg.node import Node
from slither.core.compilation_unit import SlitherCompilationUnit
from slither.core.declarations import Contract, SolidityVariableComposed, FunctionContract
from slither.core.declarations.solidity_variables import SolidityVariable
from slither.core.variables.variable import Variable
from slither.slithir.operations import HighLevelCall, LibraryCall
from slither.slithir.operations.operation import Operation


_SAFE_TRANSFER_FROM = "safeTransferFrom(address,address,address,uint256)"
_TRANSFER_FROM = "transferFrom(address,address,uint256)"


def _from_of(ir: Operation) -> Variable | SolidityVariable | None:
    """The `from` argument of a transferFrom, or of a library safeTransferFrom; None for
    any other operation, or when the argument is a constant."""
    if not isinstance(ir, HighLevelCall) or ir.called_function is None:
        return None
    signature = ir.called_function.solidity_signature
    if signature == _SAFE_TRANSFER_FROM and isinstance(ir, LibraryCall):
        argument = ir.arguments[1]
    elif signature == _TRANSFER_FROM:
        argument = ir.arguments[0]
    else:
        return None
    return argument if isinstance(argument, (Variable, SolidityVariable)) else None


def _from_argument(node: Node) -> Variable | None:
    """The `from` argument of node's transferFrom or safeTransferFrom."""
    for ir in node.irs_of(HighLevelCall):
        if ir.called_function is None:
            continue
        signature = ir.called_function.solidity_signature
        if signature == _SAFE_TRANSFER_FROM:
            argument = ir.arguments[1]
        elif signature == _TRANSFER_FROM:
            argument = ir.arguments[0]
        else:
            continue
        if isinstance(argument, Variable):
            return argument
    return None


def origin_of_from(node: Node) -> Flow | None:
    """Where the `from` of node's transfer comes from: the finding rests on it not depending
    on msg.sender or this, so this is the user input it depends on, if any."""
    argument = _from_argument(node)
    return None if argument is None else explain_tainted(argument, node)


class ArbitrarySendErc20:
    """Detects instances where ERC20 can be sent from an arbitrary from address."""

    def __init__(self, compilation_unit: SlitherCompilationUnit) -> None:
        self._compilation_unit = compilation_unit
        self._no_permit_results: list[Node] = []
        self._permit_results: list[Node] = []

    @property
    def compilation_unit(self) -> SlitherCompilationUnit:
        return self._compilation_unit

    @property
    def no_permit_results(self) -> list[Node]:
        return self._no_permit_results

    @property
    def permit_results(self) -> list[Node]:
        return self._permit_results

    def _detect_arbitrary_from(self, contract: Contract) -> None:
        for f in contract.functions:
            all_high_level_calls = [
                ir.called_function.solidity_signature
                for _, ir in f.high_level_calls
                if ir.called_function is not None
            ]
            all_library_calls = [
                ir.function.solidity_signature for ir in f.library_calls if ir.function is not None
            ]
            if _TRANSFER_FROM in all_high_level_calls or _SAFE_TRANSFER_FROM in all_library_calls:
                if (
                    "permit(address,address,uint256,uint256,uint8,bytes32,bytes32)"
                    in all_high_level_calls
                ):
                    ArbitrarySendErc20._arbitrary_from(f, self._permit_results)
                else:
                    ArbitrarySendErc20._arbitrary_from(f, self._no_permit_results)

    @staticmethod
    def _arbitrary_from(function: FunctionContract, results: list[Node]) -> None:
        """Finds instances of (safe)transferFrom that do not use msg.sender or address(this) as from parameter."""
        for _, ir in function.high_level_calls:
            argument = _from_of(ir)
            if argument is None:
                continue
            if not (
                is_dependent(argument, SolidityVariableComposed("msg.sender"), ir.node)
                or is_dependent(argument, SolidityVariable("this"), ir.node)
            ):
                results.append(ir.node)

    def detect(self) -> None:
        """Detect transfers that use arbitrary `from` parameter."""
        for c in self.compilation_unit.contracts_derived:
            self._detect_arbitrary_from(c)
