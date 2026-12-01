from slither.analyses.data_dependency.data_dependency import is_dependent
from slither.analyses.dataflow.explain import Flow, explain_tainted
from slither.core.cfg.node import Node
from slither.core.compilation_unit import SlitherCompilationUnit
from slither.core.declarations import Contract, Function, SolidityVariableComposed, FunctionContract
from slither.core.declarations.binding import CallKind
from slither.core.declarations.solidity_variables import SolidityVariable
from slither.core.variables.variable import Variable
from slither.slithir.operations import HighLevelCall, LibraryCall


def _from_argument(node: Node) -> Variable | None:
    """The `from` argument of node's transferFrom or safeTransferFrom."""
    for ir in node.irs:
        if not isinstance(ir, HighLevelCall) or ir.called_function is None:
            continue
        signature = ir.called_function.solidity_signature
        if signature == "safeTransferFrom(address,address,address,uint256)":
            argument = ir.arguments[1]
        elif signature == "transferFrom(address,address,uint256)":
            argument = ir.arguments[0]
        else:
            continue
        if isinstance(argument, Variable):
            return argument
    return None


def origin_of_from(function: Function, node: Node) -> Flow | None:
    """Where the `from` of node's transfer comes from: the finding rests on it not depending
    on msg.sender or this, so this is the user input it depends on, if any."""
    argument = _from_argument(node)
    return None if argument is None else explain_tainted(argument, function, node)


class ArbitrarySendErc20:
    """Detects instances where ERC20 can be sent from an arbitrary from address."""

    def __init__(self, compilation_unit: SlitherCompilationUnit) -> None:
        self._compilation_unit = compilation_unit
        # The binding and node of each transfer found
        self._no_permit_results: list[tuple[FunctionContract, Node]] = []
        self._permit_results: list[tuple[FunctionContract, Node]] = []

    @property
    def compilation_unit(self) -> SlitherCompilationUnit:
        return self._compilation_unit

    @property
    def no_permit_results(self) -> list[tuple[FunctionContract, Node]]:
        return self._no_permit_results

    @property
    def permit_results(self) -> list[tuple[FunctionContract, Node]]:
        return self._permit_results

    def _detect_arbitrary_from(self, contract: Contract) -> None:
        for f in contract.functions:
            all_high_level_calls = [
                call.target.solidity_signature
                for call in f.calls
                if call.is_high_level and isinstance(call.target, Function)
            ]
            all_library_calls = [
                call.target.solidity_signature
                for call in f.calls
                if call.kind is CallKind.LIBRARY and isinstance(call.target, Function)
            ]
            if (
                "transferFrom(address,address,uint256)" in all_high_level_calls
                or "safeTransferFrom(address,address,address,uint256)" in all_library_calls
            ):
                if (
                    "permit(address,address,uint256,uint256,uint8,bytes32,bytes32)"
                    in all_high_level_calls
                ):
                    ArbitrarySendErc20._arbitrary_from(f, self._permit_results)
                else:
                    ArbitrarySendErc20._arbitrary_from(f, self._no_permit_results)

    @staticmethod
    def _arbitrary_from(
        function: FunctionContract, results: list[tuple[FunctionContract, Node]]
    ) -> None:
        """Finds instances of (safe)transferFrom that do not use msg.sender or address(this) as from parameter."""
        for call in function.calls:
            ir = call.operation
            if not isinstance(ir, HighLevelCall):
                continue
            if (
                isinstance(ir, LibraryCall)
                and ir.function is not None
                and ir.function.solidity_signature
                == "safeTransferFrom(address,address,address,uint256)"
                and isinstance(ir.arguments[1], (Variable, SolidityVariable))
                and not (
                    is_dependent(
                        ir.arguments[1],
                        SolidityVariableComposed("msg.sender"),
                        ir.node,
                    )
                    or is_dependent(
                        ir.arguments[1],
                        SolidityVariable("this"),
                        ir.node,
                    )
                )
            ):
                results.append((function, ir.node))
            elif (
                ir.called_function is not None
                and ir.called_function.solidity_signature == "transferFrom(address,address,uint256)"
                and isinstance(ir.arguments[0], (Variable, SolidityVariable))
                and not (
                    is_dependent(
                        ir.arguments[0],
                        SolidityVariableComposed("msg.sender"),
                        ir.node,
                    )
                    or is_dependent(
                        ir.arguments[0],
                        SolidityVariable("this"),
                        ir.node,
                    )
                )
            ):
                results.append((function, ir.node))

    def detect(self) -> None:
        """Detect transfers that use arbitrary `from` parameter."""
        for c in self.compilation_unit.contracts_derived:
            self._detect_arbitrary_from(c)
