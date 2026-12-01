from slither.core.cfg.node import Node
from slither.core.declarations import Function, FunctionContract
from slither.slithir.operations import HighLevelCall
from slither.detectors.abstract_detector import (
    AbstractDetector,
    DetectorClassification,
    DETECTOR_INFO,
)
from slither.utils.output import Output


_TICKET_FUNCTIONS = (
    "createRetryableTicket",
    "outboundTransferCustomRefund",
    "unsafeCreateRetryableTicket",
)


class OutOfOrderRetryable(AbstractDetector):
    ARGUMENT = "out-of-order-retryable"
    HELP = "Out-of-order retryable transactions"
    IMPACT = DetectorClassification.MEDIUM
    CONFIDENCE = DetectorClassification.MEDIUM

    WIKI = "https://github.com/crytic/slither/wiki/Detector-Documentation#out-of-order-retryable-transactions"

    WIKI_TITLE = "Out-of-order retryable transactions"
    WIKI_DESCRIPTION = "Out-of-order retryable transactions"

    # region wiki_exploit_scenario
    WIKI_EXPLOIT_SCENARIO = """
```solidity
contract L1 {
    function doStuffOnL2() external {
        // Retryable A
        IInbox(inbox).createRetryableTicket({
            to: l2contract,
            l2CallValue: 0,
            maxSubmissionCost: maxSubmissionCost,
            excessFeeRefundAddress: msg.sender,
            callValueRefundAddress: msg.sender,
            gasLimit: gasLimit,
            maxFeePerGas: maxFeePerGas,
            data: abi.encodeCall(l2contract.claim_rewards, ())
        });
        // Retryable B
        IInbox(inbox).createRetryableTicket({
            to: l2contract,
            l2CallValue: 0,
            maxSubmissionCost: maxSubmissionCost,
            excessFeeRefundAddress: msg.sender,
            callValueRefundAddress: msg.sender,
            gasLimit: gas,
            maxFeePerGas: maxFeePerGas,
            data: abi.encodeCall(l2contract.unstake, ())
        });
    }
}

contract L2 {
    function claim_rewards() public {
        // rewards is computed based on balance and staking period
        uint unclaimed_rewards = _compute_and_update_rewards();
        token.safeTransfer(msg.sender, unclaimed_rewards);
    }

    // Call claim_rewards before unstaking, otherwise you lose your rewards
    function unstake() public {
        _free_rewards(); // clean up rewards related variables
        balance = balance[msg.sender];
        balance[msg.sender] = 0;
        staked_token.safeTransfer(msg.sender, balance);
    }
}
```
Bob calls `doStuffOnL2` but the first retryable ticket calling `claim_rewards` fails. The second retryable ticket calling `unstake` is executed successfully. As a result, Bob loses his rewards."""
    # endregion wiki_exploit_scenario

    WIKI_RECOMMENDATION = "Do not rely on the order or successful execution of retryable tickets."

    @staticmethod
    def _tickets(node: Node) -> int:
        """The retryable tickets node creates, itself or in the functions it calls"""
        operations = list(node.irs)
        for ir in node.internal_calls:
            if isinstance(ir.function, Function):
                operations += ir.function.all_slithir_operations()
        return sum(
            1
            for ir in operations
            if isinstance(ir, HighLevelCall)
            and ir.called_function is not None
            and ir.called_function.name in _TICKET_FUNCTIONS
        )

    @staticmethod
    def _multiple_tickets(function: FunctionContract) -> list[tuple[Node, ...]]:
        """The ticket-creating nodes of the paths of function creating more than one ticket,
        up to the second ticket of each path (loops included)"""
        found: list[tuple[Node, ...]] = []
        entry = function.entry_point
        if entry is None:
            return found
        seen: set[tuple[Node, tuple[Node, ...]]] = set()
        worklist: list[tuple[Node, tuple[Node, ...]]] = [(entry, ())]
        while worklist:
            node, tickets = worklist.pop(0)
            if (node, tickets) in seen:
                continue
            seen.add((node, tickets))
            created = OutOfOrderRetryable._tickets(node)
            if len(tickets) + created > 1:
                path = tuple(dict.fromkeys(tickets + (node,) * min(created, 1)))
                if path not in found:
                    found.append(path)
                continue
            if created:
                tickets = (*tickets, node)
            worklist += [(son, tickets) for son in node.sons]
        return found

    def _detect(self) -> list[Output]:
        results = []
        found: list[tuple[Node, ...]] = []
        for contract in self.compilation_unit.contracts:
            for function in contract.functions:
                if function.is_implemented and function.contract_declarer == contract:
                    found += self._multiple_tickets(function)

        for multiple_tickets in found:
            info: DETECTOR_INFO = ["Multiple retryable tickets created in the same function:\n"]

            for x in multiple_tickets:
                info += ["\t -", x, "\n"]

            json = self.generate_result(info)
            results.append(json)

        return results
