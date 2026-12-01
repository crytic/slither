import hashlib
import json
import logging
import os
import zipfile
from collections import OrderedDict
from importlib import metadata
from typing import Any, TYPE_CHECKING
from zipfile import ZipFile


from slither.core.cfg.node import Node
from slither.core.declarations import (
    Contract,
    Function,
    Enum,
    Event,
    Structure,
    Pragma,
    FunctionContract,
    CustomError,
)
from slither.core.declarations.import_directive import Import
from slither.core.source_mapping.source_mapping import Source, SourceMapping
from slither.core.variables.local_variable import LocalVariable
from slither.core.variables.variable import Variable
from slither.exceptions import SlitherError
from slither.utils.colors import yellow
from slither.utils.myprettytable import MyPrettyTable
from slither.utils.source_mapping import source_of

if TYPE_CHECKING:
    from slither.analyses.dataflow.explain import Flow
    from slither.core.compilation_unit import SlitherCompilationUnit
    from slither.detectors.abstract_detector import AbstractDetector

logger = logging.getLogger("Slither")


class OutputConfig:
    """Configuration settings for output formatting."""

    EXCLUDE_LOCATION: bool = False


def set_exclude_location(exclude: bool) -> None:
    """Set whether to exclude location info from detector messages."""
    OutputConfig.EXCLUDE_LOCATION = exclude


def get_exclude_location() -> bool:
    """Get whether location info should be excluded from detector messages."""
    return OutputConfig.EXCLUDE_LOCATION


###################################################################################
###################################################################################
# region Output
###################################################################################
###################################################################################


def output_to_json(filename: str | None, error: str | None, results: dict[str, Any]) -> None:
    """

    :param filename: Filename where the json will be written. If None or "-", write to stdout
    :param error: Error to report
    :param results: Results to report
    :param logger: Logger where to log potential info
    :return:
    """
    # Create our encapsulated JSON result.
    json_result = {"success": error is None, "error": error, "results": results}

    if filename == "-":
        filename = None

    # Determine if we should output to stdout
    if filename is None:
        # Write json to console
        print(json.dumps(json_result))
    else:
        # Write json to file
        if os.path.isfile(filename):
            logger.info(yellow(f"{filename} exists already, the overwrite is prevented"))
        else:
            with open(filename, "w", encoding="utf8") as f:
                json.dump(json_result, f, indent=2)


def _output_result_to_sarif(
    detector: dict[str, Any],
    detectors_classes: list[type["AbstractDetector"]],
    sarif: dict[str, Any],
) -> None:
    confidence = "very-high"
    if detector["confidence"] == "Medium":
        confidence = "high"
    elif detector["confidence"] == "Low":
        confidence = "medium"
    elif detector["confidence"] == "Informational":
        confidence = "low"

    risk = "0.0"
    if detector["impact"] == "High":
        risk = "8.0"
    elif detector["impact"] == "Medium":
        risk = "4.0"
    elif detector["impact"] == "Low":
        risk = "3.0"

    detector_class = next(d for d in detectors_classes if detector["check"] == d.ARGUMENT)
    check_id = (
        str(detector_class.IMPACT.value)
        + "-"
        + str(detector_class.CONFIDENCE.value)
        + "-"
        + detector["check"]
    )

    rule = {
        "id": check_id,
        "name": detector["check"],
        "properties": {"precision": confidence, "security-severity": risk},
        "shortDescription": {"text": detector_class.WIKI_TITLE},
        "help": {"text": detector_class.WIKI_RECOMMENDATION},
    }
    # Add the rule if does not exist yet
    if len([x for x in sarif["runs"][0]["tool"]["driver"]["rules"] if x["id"] == check_id]) == 0:
        sarif["runs"][0]["tool"]["driver"]["rules"].append(rule)

    if not detector["elements"]:
        logger.info(yellow("Cannot generate Github security alert for finding without location"))
        logger.info(yellow(detector["description"]))
        logger.info(yellow("This will be supported in a future Slither release"))
        return

    # From 3.19.10 (http://docs.oasis-open.org/sarif/sarif/v2.0/csprd01/sarif-v2.0-csprd01.html)
    # The locations array SHALL NOT contain more than one element unless the condition indicated by the result,
    # if any, can only be corrected by making a change at every location specified in the array.
    finding = detector["elements"][0]
    path = finding["source_mapping"]["filename_relative"]
    start_line = finding["source_mapping"]["lines"][0]
    end_line = finding["source_mapping"]["lines"][-1]

    sarif["runs"][0]["results"].append(
        {
            "ruleId": check_id,
            "message": {"text": detector["description"], "markdown": detector["markdown"]},
            "level": "warning",
            "locations": [
                {
                    "physicalLocation": {
                        "artifactLocation": {"uri": path},
                        "region": {"startLine": start_line, "endLine": end_line},
                    }
                }
            ],
            "partialFingerprints": {"id": detector["id"]},
        }
    )


def output_to_sarif(
    filename: str | None,
    results: dict[str, Any],
    detectors_classes: list[type["AbstractDetector"]],
) -> None:
    """

    :param filename:
    :type filename:
    :param results:
    :type results:
    :return:
    :rtype:
    """

    sarif: dict[str, Any] = {
        "$schema": "https://raw.githubusercontent.com/oasis-tcs/sarif-spec/master/Schemata/sarif-schema-2.1.0.json",
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "Slither",
                        "informationUri": "https://github.com/crytic/slither",
                        "version": metadata.version("slither-analyzer"),
                        "rules": [],
                    }
                },
                "results": [],
            }
        ],
    }

    for detector in results.get("detectors", []):
        _output_result_to_sarif(detector, detectors_classes, sarif)

    if filename == "-":
        filename = None

    # Determine if we should output to stdout
    if filename is None:
        # Write json to console
        print(json.dumps(sarif))
    else:
        # Write json to file
        if os.path.isfile(filename):
            logger.info(yellow(f"{filename} exists already, the overwrite is prevented"))
        else:
            with open(filename, "w", encoding="utf8") as f:
                json.dump(sarif, f, indent=2)


# https://docs.python.org/3/library/zipfile.html#zipfile-objects
ZIP_TYPES_ACCEPTED = {
    "lzma": zipfile.ZIP_LZMA,
    "stored": zipfile.ZIP_STORED,
    "deflated": zipfile.ZIP_DEFLATED,
    "bzip2": zipfile.ZIP_BZIP2,
}


def output_to_zip(
    filename: str, error: str | None, results: dict[str, Any], zip_type: str = "lzma"
) -> None:
    """
    Output the results to a zip
    The file in the zip is named slither_results.json
    Note: the json file will not have indentation, as a result the resulting json file will be smaller
    :param zip_type:
    :param filename:
    :param error:
    :param results:
    :return:
    """
    json_result = {"success": error is None, "error": error, "results": results}
    if os.path.isfile(filename):
        logger.info(yellow(f"{filename} exists already, the overwrite is prevented"))
    else:
        with ZipFile(
            filename,
            "w",
            compression=ZIP_TYPES_ACCEPTED.get(zip_type, zipfile.ZIP_LZMA),
        ) as file_desc:
            file_desc.writestr("slither_results.json", json.dumps(json_result).encode("utf8"))


# endregion
###################################################################################
###################################################################################
# region Json generation
###################################################################################
###################################################################################


SupportedOutput = (
    Variable | Contract | Function | Enum | Event | Structure | CustomError | Pragma | Node
)
AllSupportedOutput = str | SupportedOutput


def _format_with_location(name: str, source_mapping: Source | None) -> str:
    """Format name with optional location based on OutputConfig.EXCLUDE_LOCATION."""
    if OutputConfig.EXCLUDE_LOCATION:
        return name
    return f"{name} ({source_mapping})"


def _convert_to_description(d: AllSupportedOutput) -> str:
    if isinstance(d, str):
        return d

    if not isinstance(d, SourceMapping):
        raise SlitherError(f"{d} does not inherit from SourceMapping, conversion impossible")

    if isinstance(d, Node):
        if d.source_text:
            return _format_with_location(d.source_text, d.source_mapping)
        return _format_with_location(str(d), d.source_mapping)

    if hasattr(d, "canonical_name"):
        return _format_with_location(str(d.canonical_name), d.source_mapping)

    if hasattr(d, "name"):
        return _format_with_location(str(d.name), d.source_mapping)

    raise SlitherError(f"{type(d)} cannot be converted (no name, or canonical_name")


def _convert_to_markdown(d: AllSupportedOutput, markdown_root: str) -> str:
    if isinstance(d, str):
        return d

    if not isinstance(d, SourceMapping):
        raise SlitherError(f"{d} does not inherit from SourceMapping, conversion impossible")

    if isinstance(d, Node):
        if d.expression:
            return f"[{d.expression}]({source_of(d).to_markdown(markdown_root)})"
        return f"[{d!s}]({source_of(d).to_markdown(markdown_root)})"

    if hasattr(d, "canonical_name"):
        return f"[{d.canonical_name}]({source_of(d).to_markdown(markdown_root)})"

    if hasattr(d, "name"):
        return f"[{d.name}]({source_of(d).to_markdown(markdown_root)})"

    raise SlitherError(f"{type(d)} cannot be converted (no name, or canonical_name")


def _convert_to_id(d: AllSupportedOutput) -> str:
    """
    Id keeps the source mapping of the node, otherwise we risk to consider two different node as the same
    :param d:
    :return:
    """
    if isinstance(d, str):
        return d

    if not isinstance(d, SourceMapping):
        raise SlitherError(f"{d} does not inherit from SourceMapping, conversion impossible")

    if isinstance(d, Node):
        if d.expression:
            return f"{d.expression} ({d.source_mapping})"
        return f"{d!s} ({d.source_mapping})"

    if isinstance(d, Pragma):
        return f"{d} ({d.source_mapping})"

    if hasattr(d, "canonical_name"):
        return f"{d.canonical_name}"

    if hasattr(d, "name"):
        return f"{d.name}"

    raise SlitherError(f"{type(d)} cannot be converted (no name, or canonical_name")


# endregion
###################################################################################
###################################################################################
# region Internal functions
###################################################################################
###################################################################################


# A JSON object of the output (heterogeneous values)
JsonDict = dict[str, Any]


def _create_base_element(
    custom_type: str,
    name: str | JsonDict | None,
    source_mapping: JsonDict,
    type_specific_fields: JsonDict | None = None,
    additional_fields: JsonDict | None = None,
) -> JsonDict:
    if additional_fields is None:
        additional_fields = {}
    if type_specific_fields is None:
        type_specific_fields = {}
    element: JsonDict = {"type": custom_type, "name": name, "source_mapping": source_mapping}
    if type_specific_fields:
        element["type_specific_fields"] = type_specific_fields
    if additional_fields:
        element["additional_fields"] = additional_fields
    return element


def _create_parent_element(element: SourceMapping) -> JsonDict | None:
    """The element of what contains element: the element Output.add_contract or
    Output.add_function would add for it (without building an Output for it)."""
    from slither.core.declarations.contract_level import ContractLevel

    if isinstance(element, FunctionContract):
        if element.contract_declarer:
            return _contract_element(element.contract_declarer)
    elif isinstance(element, ContractLevel):
        if element.contract:
            return _contract_element(element.contract)
    elif isinstance(element, (LocalVariable, Node)):
        if element.function:
            return _function_element(element.function)
    return None


def _contract_element(contract: Contract) -> JsonDict:
    return _create_base_element("contract", contract.name, source_of(contract).to_json(), {})


def _function_element(function: Function) -> JsonDict:
    type_specific_fields = {
        "parent": _create_parent_element(function),
        "signature": function.full_name,
    }
    return _create_base_element(
        "function", function.name, source_of(function).to_json(), type_specific_fields
    )


# region Flow
###################################################################################


_FLOW_LABELS = {
    "source": "",
    "flow": "",
    "call": "call: ",
    "return": "return: ",
    "store": "store: ",
    "loop": "loop: ",
}


def _produced(flow: "Flow") -> bool:
    """Whether the source is a value an operation produces (a balance read), read at origin."""
    from slither.slithir.variables import ReferenceVariable, TemporaryVariable

    return flow.origin is not None and isinstance(
        flow.source, (TemporaryVariable, ReferenceVariable)
    )


def flow_source_name(flow: "Flow") -> str:
    """A flow's source as a reader names it: a parameter with its function, a value an
    operation produces with the node producing it."""
    source = flow.source
    if isinstance(source, LocalVariable) and source in source.function.parameters:
        return f"{source.name} (parameter of {source.function.canonical_name})"
    if _produced(flow) and flow.origin is not None:
        origin = _format_with_location(flow.origin.source_text, flow.origin.source_mapping)
        return f"the value read at {origin}"
    return str(source)


def flow_description(flow: "Flow", indent: str = "\t\t", heading: str = "flow from ") -> str:
    """The lines a finding prints under the value a flow reaches: the source, then each
    step's source text and location (a call or return names the call site)."""
    steps = list(flow.steps)
    if _produced(flow) and steps and steps[0].node is flow.origin:
        # Named in the first line
        steps = steps[1:]
    colon = ":" if steps else ""
    lines = [f"{indent}{heading}{flow_source_name(flow)}{colon}\n"]
    for step in steps:
        location = _format_with_location(step.node.source_text, step.node.source_mapping)
        lines.append(f"{indent}\t{_FLOW_LABELS.get(step.kind, '')}{location}\n")
    return "".join(lines)


def flow_element(flow: "Flow", sink: Node | None = None) -> JsonDict:
    """A flow as JSON: the source, the node it reaches and each step as a node element
    (with its kind in additional_fields)."""
    steps = [
        _create_base_element(
            "node",
            step.node.source_text,
            source_of(step.node).to_json(),
            {"parent": _create_parent_element(step.node)},
            {"flow_kind": step.kind},
        )
        for step in flow.steps
    ]
    element: JsonDict = {"source": flow_source_name(flow), "steps": steps}
    if sink is not None:
        element["sink"] = _create_base_element(
            "node",
            sink.source_text,
            source_of(sink).to_json(),
            {"parent": _create_parent_element(sink)},
        )
    return element


# endregion
###################################################################################
###################################################################################


class Output:
    def __init__(
        self,
        info_: str | list[str | SupportedOutput],
        additional_fields: JsonDict | None = None,
        markdown_root: str = "",
        standard_format: bool = True,
    ) -> None:
        if additional_fields is None:
            additional_fields = {}

        # Allow info to be a string to simplify the API
        info: list[str | SupportedOutput]
        if isinstance(info_, str):
            info = [info_]
        else:
            info = info_

        self._data: JsonDict = OrderedDict()
        self._data["elements"] = []
        self._data["description"] = "".join(_convert_to_description(d) for d in info)
        self._data["markdown"] = "".join(_convert_to_markdown(d, markdown_root) for d in info)
        self._data["first_markdown_element"] = ""
        self._markdown_root = markdown_root

        id_txt = "".join(_convert_to_id(d) for d in info)
        self._data["id"] = hashlib.sha3_256(id_txt.encode("utf8")).hexdigest()

        if standard_format:
            to_add = [i for i in info if not isinstance(i, str)]

            for add in to_add:
                self.add(add)

        if additional_fields:
            self._data["additional_fields"] = additional_fields

    def add(self, add: SupportedOutput, additional_fields: JsonDict | None = None) -> None:
        if not self._data["first_markdown_element"]:
            self._data["first_markdown_element"] = source_of(add).to_markdown(self._markdown_root)
        if isinstance(add, Variable):
            self.add_variable(add, additional_fields=additional_fields)
        elif isinstance(add, Contract):
            self.add_contract(add, additional_fields=additional_fields)
        elif isinstance(add, Function):
            self.add_function(add, additional_fields=additional_fields)
        elif isinstance(add, Enum):
            self.add_enum(add, additional_fields=additional_fields)
        elif isinstance(add, Event):
            self.add_event(add, additional_fields=additional_fields)
        elif isinstance(add, Structure):
            self.add_struct(add, additional_fields=additional_fields)
        elif isinstance(add, CustomError):
            self.add_custom_error(add, additional_fields=additional_fields)
        elif isinstance(add, Pragma):
            self.add_pragma(add, additional_fields=additional_fields)
        elif isinstance(add, Node):
            self.add_node(add, additional_fields=additional_fields)
        else:
            raise SlitherError(f"Impossible to add {type(add)} to the json")

    @property
    def data(self) -> JsonDict:
        return self._data

    @property
    def elements(self) -> list[JsonDict]:
        return self._data["elements"]

    # endregion
    ###################################################################################
    ###################################################################################
    # region Variables
    ###################################################################################
    ###################################################################################

    def add_variable(self, variable: Variable, additional_fields: JsonDict | None = None) -> None:
        if additional_fields is None:
            additional_fields = {}
        type_specific_fields = {"parent": _create_parent_element(variable)}
        element = _create_base_element(
            "variable",
            variable.name,
            source_of(variable).to_json(),
            type_specific_fields,
            additional_fields,
        )
        self._data["elements"].append(element)

    def add_variables(self, variables: list[Variable]) -> None:
        for variable in sorted(variables, key=lambda x: x.name or ""):
            self.add_variable(variable)

    # endregion
    ###################################################################################
    ###################################################################################
    # region Contract
    ###################################################################################
    ###################################################################################

    def add_contract(self, contract: Contract, additional_fields: JsonDict | None = None) -> None:
        if additional_fields is None:
            additional_fields = {}
        element = _create_base_element(
            "contract", contract.name, source_of(contract).to_json(), {}, additional_fields
        )
        self._data["elements"].append(element)

    # endregion
    ###################################################################################
    ###################################################################################
    # region Functions
    ###################################################################################
    ###################################################################################

    def add_function(self, function: Function, additional_fields: JsonDict | None = None) -> None:
        if additional_fields is None:
            additional_fields = {}
        type_specific_fields = {
            "parent": _create_parent_element(function),
            "signature": function.full_name,
        }
        element = _create_base_element(
            "function",
            function.name,
            source_of(function).to_json(),
            type_specific_fields,
            additional_fields,
        )
        self._data["elements"].append(element)

    def add_functions(
        self, functions: list[Function], additional_fields: JsonDict | None = None
    ) -> None:
        if additional_fields is None:
            additional_fields = {}
        for function in sorted(functions, key=lambda x: x.name):
            self.add_function(function, additional_fields)

    # endregion
    ###################################################################################
    ###################################################################################
    # region Enum
    ###################################################################################
    ###################################################################################

    def add_enum(self, enum: Enum, additional_fields: JsonDict | None = None) -> None:
        if additional_fields is None:
            additional_fields = {}
        type_specific_fields = {"parent": _create_parent_element(enum)}
        element = _create_base_element(
            "enum",
            enum.name,
            source_of(enum).to_json(),
            type_specific_fields,
            additional_fields,
        )
        self._data["elements"].append(element)

    # endregion
    ###################################################################################
    ###################################################################################
    # region Structures
    ###################################################################################
    ###################################################################################

    def add_struct(self, struct: Structure, additional_fields: JsonDict | None = None) -> None:
        if additional_fields is None:
            additional_fields = {}
        type_specific_fields = {"parent": _create_parent_element(struct)}
        element = _create_base_element(
            "struct",
            struct.name,
            source_of(struct).to_json(),
            type_specific_fields,
            additional_fields,
        )
        self._data["elements"].append(element)

    # endregion
    ###################################################################################
    ###################################################################################
    # region Events
    ###################################################################################
    ###################################################################################

    def add_event(self, event: Event, additional_fields: JsonDict | None = None) -> None:
        if additional_fields is None:
            additional_fields = {}
        type_specific_fields = {
            "parent": _create_parent_element(event),
            "signature": event.full_name,
        }
        element = _create_base_element(
            "event",
            event.name,
            source_of(event).to_json(),
            type_specific_fields,
            additional_fields,
        )

        self._data["elements"].append(element)

    # endregion
    ###################################################################################
    ###################################################################################
    # region CustomError
    ###################################################################################
    ###################################################################################

    def add_custom_error(
        self, custom_error: CustomError, additional_fields: JsonDict | None = None
    ) -> None:
        if additional_fields is None:
            additional_fields = {}
        type_specific_fields = {
            "parent": _create_parent_element(custom_error),
            "signature": custom_error.full_name,
        }
        element = _create_base_element(
            "custom_error",
            custom_error.name,
            source_of(custom_error).to_json(),
            type_specific_fields,
            additional_fields,
        )

        self._data["elements"].append(element)

    # endregion
    ###################################################################################
    ###################################################################################
    # region Nodes
    ###################################################################################
    ###################################################################################

    def add_node(self, node: Node, additional_fields: JsonDict | None = None) -> None:
        if additional_fields is None:
            additional_fields = {}
        type_specific_fields = {
            "parent": _create_parent_element(node),
        }
        node_name = node.source_text
        element = _create_base_element(
            "node",
            node_name,
            source_of(node).to_json(),
            type_specific_fields,
            additional_fields,
        )
        self._data["elements"].append(element)

    def add_nodes(self, nodes: list[Node]) -> None:
        for node in sorted(nodes, key=lambda x: x.node_id):
            self.add_node(node)

    # endregion
    ###################################################################################
    ###################################################################################
    # region Pragma
    ###################################################################################
    ###################################################################################

    def add_pragma(self, pragma: Pragma, additional_fields: JsonDict | None = None) -> None:
        if additional_fields is None:
            additional_fields = {}
        type_specific_fields = {"directive": pragma.directive}
        element = _create_base_element(
            "pragma",
            pragma.version,
            source_of(pragma).to_json(),
            type_specific_fields,
            additional_fields,
        )
        self._data["elements"].append(element)

    # endregion
    ###################################################################################
    ###################################################################################
    # region Import
    ###################################################################################
    ###################################################################################

    def add_import(self, directive: Import, additional_fields: JsonDict | None = None) -> None:
        element = _create_base_element(
            "import",
            directive.filename,
            source_of(directive).to_json(),
            {},
            additional_fields or {},
        )
        self._data["elements"].append(element)

    # endregion
    ###################################################################################
    ###################################################################################
    # region File
    ###################################################################################
    ###################################################################################

    def add_file(
        self, filename: str, content: str, additional_fields: JsonDict | None = None
    ) -> None:
        if additional_fields is None:
            additional_fields = {}
        type_specific_fields = {"filename": filename, "content": content}
        # Historical JSON layout: the file information is stored in "name"
        # and the additional fields in "source_mapping"
        element = _create_base_element(
            "file", name=type_specific_fields, source_mapping=additional_fields
        )

        self._data["elements"].append(element)

    # endregion
    ###################################################################################
    ###################################################################################
    # region Pretty Table
    ###################################################################################
    ###################################################################################

    def add_pretty_table(
        self,
        content: MyPrettyTable,
        name: str,
        additional_fields: JsonDict | None = None,
    ) -> None:
        if additional_fields is None:
            additional_fields = {}
        type_specific_fields = {"content": content.to_json(), "name": name}
        # Historical JSON layout: the table is stored in "name"
        # and the additional fields in "source_mapping"
        element = _create_base_element(
            "pretty_table", name=type_specific_fields, source_mapping=additional_fields
        )

        self._data["elements"].append(element)

    # endregion
    ###################################################################################
    ###################################################################################
    # region Others
    ###################################################################################
    ###################################################################################

    def add_other(
        self,
        name: str,
        source_mapping: tuple[str, int, int] | str | SourceMapping | JsonDict,
        compilation_unit: "SlitherCompilationUnit",
        additional_fields: JsonDict | None = None,
    ) -> None:
        # If this a tuple with (filename, start, end), convert it to a source mapping.
        if additional_fields is None:
            additional_fields = {}
        if isinstance(source_mapping, tuple):
            # Parse the source id
            (filename, start, end) = source_mapping
            source_id = next(
                (
                    source_unit_id
                    for (
                        source_unit_id,
                        source_unit_filename,
                    ) in compilation_unit.source_units.items()
                    if source_unit_filename == filename
                ),
                -1,
            )

            # Convert to a source mapping string
            source_mapping = f"{start}:{end}:{source_id}"

        # If this is a source mapping string, parse it.
        if isinstance(source_mapping, str):
            source_mapping_str = source_mapping
            source_mapping = SourceMapping()
            source_mapping.set_offset(source_mapping_str, compilation_unit)

        # If this is a source mapping object, get the underlying source mapping dictionary
        if isinstance(source_mapping, SourceMapping):
            source_mapping = source_of(source_mapping).to_json()

        # Create the underlying element and add it to our resulting json
        element = _create_base_element("other", name, source_mapping, {}, additional_fields)
        self._data["elements"].append(element)
