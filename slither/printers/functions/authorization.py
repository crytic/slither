"""
Module printing summary of the contract
"""

from slither.printers.abstract_printer import AbstractPrinter
from slither.core.cfg.node import Node
from slither.core.declarations.function import Function
from slither.utils.myprettytable import MyPrettyTable
from slither.utils.output import Output
from slither.core.declarations.binding import CallKind


def _reads_msg_sender(node: Node) -> bool:
    return "msg.sender" in [v.name for v in node.solidity_variables_read]


class PrinterWrittenVariablesAndAuthorization(AbstractPrinter):
    ARGUMENT = "vars-and-auth"
    HELP = "Print the state variables written and the authorization of the functions"

    WIKI = "https://github.com/trailofbits/slither/wiki/Printer-documentation#variables-written-and-authorization"

    @staticmethod
    def get_msg_sender_checks(function: Function) -> list[str]:
        callees = [
            call.target
            for call in function.all_calls()
            if call.kind is CallKind.INTERNAL and isinstance(call.target, Function)
        ]
        all_functions = list(dict.fromkeys([*callees, function]))

        all_nodes = [node for f in all_functions for node in f.nodes]

        # A condition lowered into several nodes (`require(msg.sender == owner && ...)`) reads
        # msg.sender in a node of its statement before the one deciding
        reads_sender = {n for n in all_nodes if _reads_msg_sender(n)}
        groups = {n.expression_control_flow for n in reads_sender} - {None}
        all_conditional_nodes = [
            n for n in all_nodes if n.contains_if() or n.contains_require_or_assert()
        ]
        all_conditional_nodes_on_msg_sender = list(
            dict.fromkeys(
                n.source_text
                for n in all_conditional_nodes
                if n in reads_sender or n.expression_control_flow in groups
            )
        )
        return all_conditional_nodes_on_msg_sender

    def output(self, filename: str) -> Output:
        """
        filename is not used
        Args:
            filename(string)
        """

        txt = ""
        all_tables = []
        for contract in self.contracts:
            txt += f"\nContract {contract.name}\n"
            table = MyPrettyTable(
                ["Function", "State variables written", "Conditions on msg.sender", "Protected"]
            )
            for function in contract.functions:
                # The functions initializing state variables are no source functions (crytic/slither#865)
                if function.is_constructor_variables:
                    continue
                state_variables_written = [
                    v.name
                    for v in function.all_state_variables_written()
                    if v.name is not None and v.name != ""
                ]
                msg_sender_condition = self.get_msg_sender_checks(function)
                table.add_row(
                    [
                        function.name,
                        str(sorted(state_variables_written)),
                        str(sorted(msg_sender_condition)),
                        "yes" if function.is_protected() else "no",
                    ]
                )
            all_tables.append((contract.name, table))
            txt += str(table) + "\n"

        self.info(txt)
        res = self.generate_output(txt)
        for name, table in all_tables:
            res.add_pretty_table(table, name)

        return res
