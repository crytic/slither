"""Export the program dependence graph of each function."""

from pathlib import Path

from slither.analyses.dataflow.pdg import ProgramDependenceGraph, program_dependence_graph
from slither.core.cfg.node import Node
from slither.core.declarations import Function
from slither.printers.abstract_printer import AbstractPrinter
from slither.utils.output import Output


def _label(node: Node) -> str:
    text = node.source_text if node.expression is not None else node.type.value
    return f"{node.node_id}: {text}"


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _value_name(value: object) -> str:
    base = getattr(value, "non_ssa_version", None)
    return str(base if base is not None else value)


def pdg_to_dot(pdg: ProgramDependenceGraph) -> str:
    """Solid edges: data dependence, labeled with the value; dashed edges: control
    dependence. Edges go from the node depended on to the dependent node."""
    lines = ["digraph{"]
    for node in sorted(pdg.function.nodes, key=lambda n: n.node_id):
        lines.append(f'{node.node_id}[label="{_escape(_label(node))}"];')
    for edge in pdg.data:
        label = _escape(_value_name(edge.value))
        lines.append(f'{edge.source.node_id}->{edge.target.node_id}[label="{label}"];')
    for node, deciders in pdg.control.items():
        for decider in deciders:
            lines.append(f"{decider.node_id}->{node.node_id}[style=dashed];")
    lines.append("}")
    return "\n".join(lines) + "\n"


def pdg_to_json(pdg: ProgramDependenceGraph) -> dict[str, object]:
    return {
        "function": pdg.function.canonical_name,
        "nodes": [
            {"id": node.node_id, "type": node.type.value, "source": node.source_text}
            for node in sorted(pdg.function.nodes, key=lambda n: n.node_id)
        ],
        "data": [
            {
                "from": edge.source.node_id,
                "to": edge.target.node_id,
                "value": str(edge.value),
                "variable": _value_name(edge.value),
            }
            for edge in pdg.data
        ],
        "control": [
            {"from": decider.node_id, "to": node.node_id}
            for node, deciders in pdg.control.items()
            for decider in deciders
        ],
    }


class PDG(AbstractPrinter):
    ARGUMENT = "pdg"
    HELP = "Export the program dependence graph of each function"

    WIKI = "https://github.com/trailofbits/slither/wiki/Printer-documentation#pdg"

    def output(self, filename: str) -> Output:
        """Write one dot file per function, named like the cfg printer's with a .pdg.dot
        suffix; the JSON output has every graph."""
        functions: list[tuple[str, Function]] = [
            (f"{contract.name}-{function.full_name}", function)
            for contract in self.contracts
            for function in contract.functions + list(contract.modifiers)
        ]
        functions += [
            (function.full_name, function)
            for unit in self.slither.compilation_units
            for function in unit.functions_top_level
        ]

        info = ""
        files = []
        graphs = []
        for name, function in functions:
            if not function.nodes:
                continue
            pdg = program_dependence_graph(function)
            new_filename = f"{filename}-{name}.pdg.dot" if filename else f"{name}.pdg.dot"
            info += f"Export {new_filename}\n"
            content = pdg_to_dot(pdg)
            Path(new_filename).write_text(content, encoding="utf8")
            files.append((new_filename, content))
            graphs.append(pdg_to_json(pdg))

        self.info(info)
        res = self.generate_output(info, {"graphs": graphs})
        for filename_result, content in files:
            res.add_file(filename_result, content)
        return res
