"""
Module printing the call graph

The call graph shows for each function,
what are the contracts/functions called.
The output is a dot file named filename.dot
"""

from collections import defaultdict
from collections.abc import Sequence

from slither.core.declarations import Contract, FunctionContract
from slither.core.declarations.binding import Call
from slither.core.declarations.function import Function
from slither.core.declarations.function_top_level import FunctionTopLevel
from slither.slithir.operations import HighLevelCall, InternalCall, SolidityCall
from slither.core.declarations.solidity_variables import SolidityFunction
from slither.core.variables.state_variable import StateVariable
from slither.core.variables.variable import Variable
from slither.printers.abstract_printer import AbstractPrinter
from slither.utils.output import Output


def _contract_subgraph(contract: Contract) -> str:
    return f"cluster_{contract.id}_{contract.name}"


# return unique id for contract function to use as node name
def _function_node(contract: Contract, function: Function | Variable) -> str:
    # Use full_name for Functions to distinguish overloaded functions
    if isinstance(function, Function):
        return f"{contract.id}_{function.full_name}"
    # Variables use solidity_signature which includes parameter types
    return f"{contract.id}_{function.solidity_signature}"


# return unique id for solidity function to use as node name
def _solidity_function_node(solidity_function: SolidityFunction) -> str:
    return f"{solidity_function.name}"


# return unique id for top level function to use as node name
def _toplevel_function_node(function: Function) -> str:
    return f"toplevel_{function.full_name}"


# return dot language string to add graph edge
def _edge(from_node: str, to_node: str) -> str:
    return f'"{from_node}" -> "{to_node}"'


# return dot language string to add graph node (with optional label)
def _node(node: str, label: str | None = None) -> str:
    return " ".join(
        (
            f'"{node}"',
            f'[label="{label}"]' if label is not None else "",
        )
    )


def _process_internal_call(
    contract: Contract | None,
    function: Function,
    internal_call: InternalCall | SolidityCall,
    contract_calls: dict[Contract, set[str]],
    solidity_functions: set[str],
    solidity_calls: set[str],
    toplevel_functions: set[str],
    toplevel_calls: set[str],
) -> None:
    # Determine the caller's node
    # contract is None only for top-level functions (see _process_functions)
    if isinstance(function, FunctionTopLevel) or contract is None:
        caller_node = _toplevel_function_node(function)
    else:
        caller_node = _function_node(contract, function)

    if isinstance(internal_call.function, FunctionTopLevel):
        # Call to a top-level function
        toplevel_functions.add(
            _node(
                _toplevel_function_node(internal_call.function),
                internal_call.function.full_name,
            ),
        )
        toplevel_calls.add(_edge(caller_node, _toplevel_function_node(internal_call.function)))
    elif isinstance(internal_call.function, FunctionContract) and contract is not None:
        # Call to a contract function
        contract_calls[contract].add(
            _edge(
                caller_node,
                _function_node(contract, internal_call.function),
            )
        )
    elif isinstance(internal_call.function, SolidityFunction):
        solidity_functions.add(
            _node(_solidity_function_node(internal_call.function)),
        )
        solidity_calls.add(
            _edge(
                caller_node,
                _solidity_function_node(internal_call.function),
            )
        )


def _render_external_calls(external_calls: set[str]) -> str:
    return "\n".join(external_calls)


def _render_internal_calls(
    contract: Contract,
    contract_functions: dict[Contract, set[str]],
    contract_calls: dict[Contract, set[str]],
) -> str:
    lines = []

    lines.append(f"subgraph {_contract_subgraph(contract)} {{")
    lines.append(f'label = "{contract.name}"')

    lines.extend(contract_functions[contract])
    lines.extend(contract_calls[contract])

    lines.append("}")

    return "\n".join(lines)


def _render_solidity_calls(solidity_functions: set[str], solidity_calls: set[str]) -> str:
    lines = []

    lines.append("subgraph cluster_solidity {")
    lines.append('label = "[Solidity]"')

    lines.extend(solidity_functions)
    lines.extend(solidity_calls)

    lines.append("}")

    return "\n".join(lines)


def _render_toplevel_calls(toplevel_functions: set[str], toplevel_calls: set[str]) -> str:
    lines = []

    lines.append("subgraph cluster_toplevel {")
    lines.append('label = "[Top Level]"')

    lines.extend(toplevel_functions)
    lines.extend(toplevel_calls)

    lines.append("}")

    return "\n".join(lines)


def _process_external_call(
    contract: Contract,
    function: Function,
    external_call: Call,
    contract_functions: dict[Contract, set[str]],
    external_calls: set[str],
    all_contracts: set[Contract],
) -> None:
    external_contract = external_call.target_contract
    target = external_call.target
    if external_contract is None or external_contract not in all_contracts:
        return
    if not isinstance(target, (Function, StateVariable)):
        return

    # add variable as node to respective contract
    getter = target if isinstance(target, StateVariable) else None
    if getter is not None:
        contract_functions[external_contract].add(
            _node(
                _function_node(external_contract, getter),
                getter.solidity_signature,  # Use signature for consistency with node ID
            )
        )

    external_calls.add(
        _edge(
            _function_node(contract, function),
            _function_node(external_contract, target),
        )
    )


def _process_function(
    contract: Contract | None,
    function: Function,
    contract_functions: dict[Contract, set[str]],
    contract_calls: dict[Contract, set[str]],
    solidity_functions: set[str],
    solidity_calls: set[str],
    external_calls: set[str],
    all_contracts: set[Contract],
    toplevel_functions: set[str],
    toplevel_calls: set[str],
) -> None:
    if isinstance(function, FunctionTopLevel):
        toplevel_functions.add(
            _node(_toplevel_function_node(function), function.full_name),
        )
    elif contract is not None:
        # Use full_name as label to distinguish overloaded functions
        contract_functions[contract].add(
            _node(_function_node(contract, function), function.full_name),
        )

    for internal_call in [*function.internal_calls, *function.solidity_calls]:
        _process_internal_call(
            contract,
            function,
            internal_call,
            contract_calls,
            solidity_functions,
            solidity_calls,
            toplevel_functions,
            toplevel_calls,
        )
    # Skip external call processing for top-level functions as they cannot make
    # high-level calls to contracts (only low-level calls), and contract=None
    # would crash _process_external_call
    if contract is not None:
        for external_call in [call for call in function.calls if call.is_high_level]:
            _process_external_call(
                contract,
                function,
                external_call,
                contract_functions,
                external_calls,
                all_contracts,
            )


def _process_functions(functions: Sequence[Function]) -> str:
    contract_functions: dict[Contract, set[str]] = defaultdict(
        set
    )  # contract -> contract functions nodes
    contract_calls: dict[Contract, set[str]] = defaultdict(set)  # contract -> contract calls edges

    solidity_functions: set[str] = set()  # solidity function nodes
    solidity_calls: set[str] = set()  # solidity calls edges
    external_calls: set[str] = set()  # external calls edges
    toplevel_functions: set[str] = set()  # top level function nodes
    toplevel_calls: set[str] = set()  # top level calls edges

    all_contracts: set[Contract] = set()

    for function in functions:
        if isinstance(function, FunctionContract):
            all_contracts.add(function.contract_declarer)

    for function in functions:
        if isinstance(function, FunctionContract):
            _process_function(
                function.contract_declarer,
                function,
                contract_functions,
                contract_calls,
                solidity_functions,
                solidity_calls,
                external_calls,
                all_contracts,
                toplevel_functions,
                toplevel_calls,
            )
        elif isinstance(function, FunctionTopLevel):
            _process_function(
                None,
                function,
                contract_functions,
                contract_calls,
                solidity_functions,
                solidity_calls,
                external_calls,
                all_contracts,
                toplevel_functions,
                toplevel_calls,
            )

    render_internal_calls = ""
    for contract in all_contracts:
        render_internal_calls += _render_internal_calls(
            contract, contract_functions, contract_calls
        )

    render_solidity_calls = _render_solidity_calls(solidity_functions, solidity_calls)

    render_external_calls = _render_external_calls(external_calls)

    render_toplevel_calls = _render_toplevel_calls(toplevel_functions, toplevel_calls)

    return (
        render_internal_calls
        + render_solidity_calls
        + render_external_calls
        + render_toplevel_calls
    )


class PrinterCallGraph(AbstractPrinter):
    ARGUMENT = "call-graph"
    HELP = "Export the call-graph of the contracts to a dot file"

    WIKI = "https://github.com/trailofbits/slither/wiki/Printer-documentation#call-graph"

    def output(self, filename: str) -> Output:
        """
        Output the graph in filename
        Args:
            filename(string)
        """

        all_contracts_filename = ""
        if not filename.endswith(".dot"):
            if filename in ("", "."):
                filename = ""
            else:
                filename += "."
            all_contracts_filename = f"{filename}all_contracts.call-graph.dot"

        if filename == ".dot":
            all_contracts_filename = "all_contracts.dot"

        info = ""
        results = []
        with open(all_contracts_filename, "w", encoding="utf8") as f:
            info += f"Call Graph: {all_contracts_filename}\n"

            # Avoid duplicate functions due to different compilation unit
            all_functionss = [
                compilation_unit.functions for compilation_unit in self.slither.compilation_units
            ]
            all_functions = [item for sublist in all_functionss for item in sublist]
            all_functions_as_dict = {
                function.canonical_name: function for function in all_functions
            }
            content = "\n".join(
                ["strict digraph {"]
                + ['rankdir="LR"']
                + ["node [shape=box]"]
                + [_process_functions(list(all_functions_as_dict.values()))]
                + ["}"]
            )
            f.write(content)
            results.append((all_contracts_filename, content))

        for derived_contract in self.slither.contracts_derived:
            derived_output_filename = f"{filename}{derived_contract.name}.call-graph.dot"
            with open(derived_output_filename, "w", encoding="utf8") as f:
                info += f"Call Graph: {derived_output_filename}\n"
                content = "\n".join(
                    ["strict digraph {"]
                    + ['rankdir="LR"']
                    + ["node [shape=box]"]
                    + [_process_functions(derived_contract.functions)]
                    + ["}"]
                )
                f.write(content)
                results.append((derived_output_filename, content))

        self.info(info)
        res = self.generate_output(info)
        for filename_result, content in results:
            res.add_file(filename_result, content)

        return res
