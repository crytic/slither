import logging
import re
import uuid
from collections import namedtuple
from enum import Enum as PythonEnum
from pathlib import Path
from collections.abc import Sequence

from slither.core.compilation_unit import SlitherCompilationUnit
from slither.core.declarations import SolidityFunction, EnumContract, StructureContract
from slither.core.declarations.contract import Contract
from slither.core.declarations.function_top_level import FunctionTopLevel
from slither.core.declarations.top_level import TopLevel
from slither.core.declarations.solidity_variables import SolidityCustomRevert
from slither.core.solidity_types import MappingType, ArrayType
from slither.core.solidity_types.type import Type
from slither.core.solidity_types.user_defined_type import UserDefinedType, ContractType
from slither.exceptions import SlitherException
from slither.utils.source_mapping import source_of
from slither.slithir.operations import NewContract, TypeConversion, SolidityCall, InternalCall
from slither.tools.flattening.export.export import (
    Export,
    export_as_json,
    save_to_zip,
    save_to_disk,
)

logger = logging.getLogger("Slither-flat")
logger.setLevel(logging.INFO)

# index: where to start
# patch_type:
#   - public_to_external: public to external (external-to-public)
#   - calldata_to_memory: calldata to memory (external-to-public)
#   - line_removal: remove the line (remove-assert)
Patch = namedtuple("Patch", ["index", "patch_type"])


class Strategy(PythonEnum):
    MostDerived = 0
    OneFile = 1
    LocalImport = 2


_SPDX = re.compile(r"SPDX-License-Identifier:\s*([^\s*]+)")

STRATEGIES_NAMES = ",".join([i.name for i in Strategy])

DEFAULT_EXPORT_PATH = Path("crytic-export/flattening")


class Flattening:
    def __init__(
        self,
        compilation_unit: SlitherCompilationUnit,
        external_to_public=False,
        remove_assert=False,
        convert_library_to_internal=False,
        private_to_internal=False,
        export_path: str | None = None,
        pragma_solidity: str | None = None,
    ):
        self._source_codes: dict[Contract, str] = {}
        self._source_codes_top_level: dict[TopLevel, str] = {}
        self._compilation_unit: SlitherCompilationUnit = compilation_unit
        self._external_to_public = external_to_public
        self._remove_assert = remove_assert
        self._use_abi_encoder_v2 = False
        self._convert_library_to_internal = convert_library_to_internal
        self._private_to_internal = private_to_internal
        self._pragma_solidity = pragma_solidity

        self._export_path: Path = DEFAULT_EXPORT_PATH if export_path is None else Path(export_path)

        self._check_abi_encoder_v2()

        for contract in compilation_unit.contracts:
            self._get_source_code(contract)

        self._get_source_code_top_level(compilation_unit.structures_top_level)
        self._get_source_code_top_level(compilation_unit.enums_top_level)
        self._get_source_code_top_level(compilation_unit.events_top_level)
        self._get_source_code_top_level(compilation_unit.custom_errors)
        self._get_source_code_top_level(compilation_unit.variables_top_level)
        self._get_source_code_top_level(compilation_unit.functions_top_level)

    def _get_source_code_top_level(self, elems: Sequence[TopLevel]) -> None:
        for elem in elems:
            self._source_codes_top_level[elem] = source_of(elem).content

    def _check_abi_encoder_v2(self):
        """
        Check if ABIEncoderV2 is required
        Set _use_abi_encorder_v2
        :return:
        """
        for p in self._compilation_unit.pragma_directives:
            if "ABIEncoderV2" in str(p.directive):
                self._use_abi_encoder_v2 = True
                return

    def _get_source_code(self, contract: Contract):
        """
        Save the source code of the contract in self._source_codes
        Patch the source code
        :param contract:
        :return:
        """
        src_mapping = source_of(contract)
        src_bytes = self._compilation_unit.core.source_code[src_mapping.filename.absolute].encode(
            "utf8"
        )

        to_patch = []
        # interface must use external
        if self._external_to_public and not contract.is_interface:
            for f in contract.functions_declared:
                # fallback must be external
                if f.is_fallback or f.is_constructor_variables:
                    continue
                if f.visibility == "external":
                    attributes_start = (
                        source_of(f.parameters_src()).start + source_of(f.parameters_src()).length
                    )
                    attributes_end = source_of(f.returns_src()).start
                    attributes = src_bytes[attributes_start:attributes_end].decode("utf8")
                    regex = re.search(r"((\sexternal)\s+)|(\sexternal)$|(\)external)$", attributes)
                    if regex:
                        to_patch.append(
                            Patch(
                                attributes_start + regex.span()[0] + 1,
                                "public_to_external",
                            )
                        )
                    else:
                        raise SlitherException(f"External keyword not found {f.name} {attributes}")

                    for var in f.parameters:
                        if var.location == "calldata":
                            calldata_start = source_of(var).start
                            calldata_end = calldata_start + source_of(var).length
                            calldata_idx = src_bytes[calldata_start:calldata_end].find(
                                b" calldata "
                            )
                            to_patch.append(
                                Patch(
                                    calldata_start + calldata_idx + 1,
                                    "calldata_to_memory",
                                )
                            )

        if self._convert_library_to_internal and contract.is_library:
            for f in contract.functions_declared:
                visibility = ""
                if f.visibility in ["external", "public"]:
                    visibility = f.visibility
                    attributes_start = (
                        source_of(f.parameters_src()).start + source_of(f.parameters_src()).length
                    )
                    attributes_end = source_of(f.returns_src()).start
                    attributes = src_bytes[attributes_start:attributes_end].decode("utf8")
                    regex = (
                        re.search(r"((\sexternal)\s+)|(\sexternal)$|(\)external)$", attributes)
                        if visibility == "external"
                        else re.search(r"((\spublic)\s+)|(\spublic)$|(\)public)$", attributes)
                    )
                    if regex:
                        to_patch.append(
                            Patch(
                                attributes_start + regex.span()[0] + 1,
                                "external_to_internal"
                                if visibility == "external"
                                else "public_to_internal",
                            )
                        )
                    else:
                        raise SlitherException(
                            f"{visibility} keyword not found {f.name} {attributes}"
                        )

        if self._private_to_internal:
            for variable in contract.state_variables_declared:
                if variable.visibility == "private":
                    attributes_start = source_of(variable).start
                    attributes_end = attributes_start + source_of(variable).length
                    attributes = src_bytes[attributes_start:attributes_end].decode("utf8")
                    regex = re.search(r" private ", attributes)
                    if regex:
                        to_patch.append(
                            Patch(
                                attributes_start + regex.span()[0] + 1,
                                "private_to_internal",
                            )
                        )
                    else:
                        raise SlitherException(
                            f"private keyword not found {variable.name} {attributes}"
                        )

        if self._remove_assert:
            for function in contract.functions_and_modifiers_declared:
                for node in function.nodes:
                    for ir in node.irs_of(SolidityCall):
                        if ir.function == SolidityFunction("assert(bool)"):
                            to_patch.append(Patch(source_of(node).start, "line_removal"))
                            logger.info(
                                f"Code commented: {node.expression} ({node.source_mapping})"
                            )

        to_patch.sort(key=lambda x: x.index, reverse=True)

        content = src_mapping.content.encode("utf8")
        start = src_mapping.start
        for patch in to_patch:
            patch_type = patch.patch_type
            index = patch.index
            index = index - start
            if patch_type == "public_to_external":
                content = content[:index] + b"public" + content[index + len(b"external") :]
            elif patch_type == "external_to_internal":
                content = content[:index] + b"internal" + content[index + len(b"external") :]
            elif patch_type == "public_to_internal":
                content = content[:index] + b"internal" + content[index + len(b"public") :]
            elif patch_type == "private_to_internal":
                content = content[:index] + b"internal" + content[index + len(b"private") :]
            elif patch_type == "calldata_to_memory":
                content = content[:index] + b"memory" + content[index + len(b"calldata") :]
            else:
                assert patch_type == "line_removal"
                content = content[:index] + b" // " + content[index:]

        self._source_codes[contract] = content.decode("utf8")

    def _license(self) -> str:
        """The SPDX line of the flattened file: the licenses of the sources, combined with AND"""
        licenses: list[str] = []
        crytic_unit = self._compilation_unit.crytic_compile_compilation_unit
        for filename in crytic_unit.filenames:
            source = self._compilation_unit.core.source_code.get(filename.absolute, "")
            for found in _SPDX.findall(source):
                if found not in licenses:
                    licenses.append(found)
        if not licenses:
            return ""
        return f"// SPDX-License-Identifier: {' AND '.join(licenses)}\n"

    def _header(self) -> str:
        return self._license() + self._pragmas()

    def _pragmas(self) -> str:
        """
        Return the required pragmas
        :return:
        """
        ret = ""
        if self._pragma_solidity is not None and self._pragma_solidity != "":
            ret += f"pragma solidity {self._pragma_solidity};\n"
        else:
            # TODO support multiple compiler version
            ret += f"pragma solidity {list(self._compilation_unit.crytic_compile.compilation_units.values())[0].compiler_version.version};\n"

        if self._use_abi_encoder_v2:
            ret += "pragma experimental ABIEncoderV2;\n"
        return ret

    def _export_from_type(
        self,
        t: Type,
        contract: Contract,
        exported: set[str],
        list_contract: set[Contract],
        list_top_level: set[TopLevel],
    ):
        if isinstance(t, UserDefinedType):
            t_type = t.type
            if isinstance(t_type, TopLevel):
                list_top_level.add(t_type)
            elif isinstance(t_type, (EnumContract, StructureContract)):
                if t_type.contract != contract and t_type.contract not in exported:
                    self._export_list_used_contracts(
                        t_type.contract, exported, list_contract, list_top_level
                    )
            else:
                assert isinstance(t.type, Contract)
                if t.type != contract and t.type not in exported:
                    self._export_list_used_contracts(
                        t.type, exported, list_contract, list_top_level
                    )
        elif isinstance(t, MappingType):
            self._export_from_type(t.type_from, contract, exported, list_contract, list_top_level)
            self._export_from_type(t.type_to, contract, exported, list_contract, list_top_level)
        elif isinstance(t, ArrayType):
            self._export_from_type(t.type, contract, exported, list_contract, list_top_level)

    def _export_list_used_contracts(
        self,
        contract: Contract,
        exported: set[str],
        list_contract: set[Contract],
        list_top_level: set[TopLevel],
    ):
        if contract.name in exported:
            return
        exported.add(contract.name)
        for inherited in contract.inheritance:
            self._export_list_used_contracts(inherited, exported, list_contract, list_top_level)

        # Find all the external contracts called
        # High level calls already includes library calls
        # We also filter call to itself to avoid infilite loop
        externals = list(
            {
                call.target_contract
                for call in contract.all_calls()
                if call.is_high_level
                and call.target_contract is not None
                and call.target_contract != contract
            }
        )

        for inherited in externals:
            self._export_list_used_contracts(inherited, exported, list_contract, list_top_level)

        for list_libs in contract.using_for.values():
            for lib_candidate_type in list_libs:
                if isinstance(lib_candidate_type, ContractType):
                    self._export_list_used_contracts(
                        lib_candidate_type.type, exported, list_contract, list_top_level
                    )

        # Find all the external contracts use as a base type
        local_vars = []
        for f in contract.functions_declared:
            local_vars += f.variables

        for v in contract.variables + local_vars:
            self._export_from_type(v.type, contract, exported, list_contract, list_top_level)

        for s in contract.structures:
            for elem in s.elems.values():
                elem_type = elem.type
                if isinstance(elem_type, Type):
                    self._export_from_type(
                        elem_type, contract, exported, list_contract, list_top_level
                    )

        # Find all convert and "new" operation that can lead to use an external contract
        for f in contract.functions_declared:
            for ir in f.slithir_operations:
                if isinstance(ir, NewContract):
                    if ir.contract_created != contract and ir.contract_created not in exported:
                        self._export_list_used_contracts(
                            ir.contract_created, exported, list_contract, list_top_level
                        )
                if isinstance(ir, TypeConversion):
                    self._export_from_type(
                        ir.type, contract, exported, list_contract, list_top_level
                    )

                for read in ir.read:
                    if isinstance(read, TopLevel):
                        list_top_level.add(read)
                if isinstance(ir, InternalCall) and isinstance(ir.function, FunctionTopLevel):
                    list_top_level.add(ir.function)
                if (
                    isinstance(ir, SolidityCall)
                    and isinstance(ir.function, SolidityCustomRevert)
                    and isinstance(ir.function.custom_error, TopLevel)
                ):
                    list_top_level.add(ir.function.custom_error)

        list_contract.add(contract)

    def _export_contract_with_inheritance(self, contract) -> Export:
        list_contracts: set[Contract] = set()  # will contain contract itself
        list_top_level: set[TopLevel] = set()
        self._export_list_used_contracts(contract, set(), list_contracts, list_top_level)
        path = Path(self._export_path, f"{contract.name}_{uuid.uuid4()}.sol")

        content = ""
        content += self._header()

        for top_level, top_level_content in self._source_codes_top_level.items():
            if top_level in list_top_level:
                content += top_level_content
                content += "\n"

        for listed_contract in self._inheritance_order(list_contracts):
            content += self._source_codes[listed_contract]
            content += "\n"

        return Export(filename=path, content=content)

    def _export_most_derived(self) -> list[Export]:
        ret: list[Export] = []
        for contract in self._compilation_unit.contracts_derived:
            ret.append(self._export_contract_with_inheritance(contract))
        return ret

    def _export_all(self) -> list[Export]:
        path = Path(self._export_path, "export.sol")

        content = ""
        content += self._header()

        for top_level_content in self._source_codes_top_level.values():
            content += "\n"
            content += top_level_content
            content += "\n"

        for contract in self._inheritance_order(set(self._compilation_unit.contracts)):
            content += "\n"
            content += self._source_codes[contract]
            content += "\n"

        return [Export(filename=path, content=content)]

    def _inheritance_order(self, contracts: set[Contract]) -> list[Contract]:
        """The contracts, each after its bases (solc requires it), else in declaration order.
        Only the inheritance order matters: a contract can use the type of a later one"""
        ordered: list[Contract] = []
        placed: set[Contract] = set()

        def place(contract: Contract) -> None:
            if contract in placed:
                return
            placed.add(contract)
            for base in contract.inheritance:
                if base in contracts:
                    place(base)
            ordered.append(contract)

        for contract in self._compilation_unit.contracts:
            if contract in contracts:
                place(contract)
        return ordered

    def _export_with_import(self) -> list[Export]:
        exports: list[Export] = []
        for contract in self._compilation_unit.contracts:
            list_contracts: set[Contract] = set()  # will contain contract itself
            list_top_level: set[TopLevel] = set()
            self._export_list_used_contracts(contract, set(), list_contracts, list_top_level)

            if list_top_level:
                logger.info(
                    "Top level objects are not yet supported with the local import flattening"
                )
                for elem in list_top_level:
                    logger.info(f"Missing {elem} for {contract.name}")

            path = Path(self._export_path, f"{contract.name}.sol")

            content = ""
            content += self._header()
            for used_contract in list_contracts:
                if used_contract != contract:
                    content += f"import './{used_contract.name}.sol';\n"
            content += "\n"
            content += self._source_codes[contract]
            content += "\n"
            exports.append(Export(filename=path, content=content))
        return exports

    def _export_strategy(self, strategy: Strategy) -> list[Export]:
        if strategy == Strategy.MostDerived:
            return self._export_most_derived()
        if strategy == Strategy.OneFile:
            return self._export_all()
        return self._export_with_import()

    def export(
        self,
        strategy: Strategy,
        target: str | None = None,
        json: str | None = None,
        zip: str | None = None,
        zip_type: str | None = None,
    ):
        if not self._export_path.exists():
            self._export_path.mkdir(parents=True)

        if target is None:
            exports = self._export_strategy(strategy)
        else:
            contracts = self._compilation_unit.get_contract_from_name(target)
            if len(contracts) == 0:
                logger.error(f"{target} not found")
                return
            exports = [self._export_contract_with_inheritance(c) for c in contracts]

        if json is not None and json != "":
            export_as_json(exports, json)

        elif zip is not None and zip != "":
            # save_to_zip falls back to lzma for an unknown type
            save_to_zip(exports, zip, zip_type if zip_type is not None else "lzma")

        else:
            save_to_disk(exports)
