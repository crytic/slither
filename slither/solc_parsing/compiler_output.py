"""
solc's JSON as a target (crytic/slither#864, #1003, #2501, #2777).

A `.json` target is routed by its content:

- standard JSON input (`language`, `sources` with `content` or `urls`): compiled, by
  crytic-compile's `SolcStandardJson`;
- standard JSON output (`sources` with an `ast`), the output of `solc --combined-json ast,...`
  (`sources` with an `AST`) or a Hardhat/Foundry build-info (`input`, `output`, `solcVersion`):
  loaded as it is, by `SolcOutput`, without compiling.

The sources the ASTs name must be readable, relative to the JSON file's directory (or
`solc_working_dir`), for the source mappings. Any other JSON is left to crytic-compile (its
own export format, for instance).
"""

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

from crytic_compile.compilation_unit import CompilationUnit
from crytic_compile.compiler.compiler import CompilerVersion
from crytic_compile.platform.abstract_platform import AbstractPlatform
from crytic_compile.platform.exceptions import InvalidCompilation
from crytic_compile.platform.solc import get_version, relative_to_short
from crytic_compile.platform.solc_standard_json import SolcStandardJson
from crytic_compile.platform.types import Type
from crytic_compile.utils.naming import convert_filename, extract_filename, extract_name
from crytic_compile.utils.natspec import Natspec

if TYPE_CHECKING:
    from crytic_compile import CryticCompile


def _load(target: str) -> dict[str, Any] | None:
    try:
        with open(target, encoding="utf8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _is_input(data: dict[str, Any]) -> bool:
    sources = data.get("sources")
    return (
        "language" in data
        and isinstance(sources, dict)
        and all(isinstance(s, dict) and ("content" in s or "urls" in s) for s in sources.values())
    )


def _output_of(data: dict[str, Any]) -> dict[str, Any] | None:
    """The solc output data holds (a build-info wraps it), if it is one"""
    output = data.get("output") if "solcVersion" in data else data
    if not isinstance(output, dict):
        return None
    sources = output.get("sources")
    if not isinstance(sources, dict) or not sources:
        return None
    if all(
        isinstance(s, dict) and ({"ast", "AST", "legacyAST"} & set(s)) for s in sources.values()
    ):
        return output
    return None


def solc_json_platform_for(target: str, kwargs: dict[str, Any]) -> AbstractPlatform | None:
    """The platform for target, when it is a solc JSON file (see the module)"""
    if kwargs.get("compile_force_framework") not in (None, "solc-json", "solc-output"):
        return None
    if not (target.endswith(".json") and Path(target).is_file()):
        return None
    data = _load(target)
    if data is None:
        return None
    if _is_input(data):
        return SolcStandardJson(target)
    output = _output_of(data)
    if output is None:
        return None
    return SolcOutput(target, data, output)


class SolcOutput(AbstractPlatform):
    """solc's output, loaded without compiling: standard JSON output, combined JSON or a
    build-info"""

    NAME = "solc-output"
    PROJECT_URL = "https://docs.soliditylang.org/en/latest/using-the-compiler.html"
    TYPE = Type.SOLC
    HIDE = True

    def __init__(self, target: str, data: dict[str, Any], output: dict[str, Any]) -> None:
        super().__init__(target)
        self._data = data
        self._output = output

    def compile(self, crytic_compile: "CryticCompile", **kwargs: Any) -> None:
        unit = CompilationUnit(crytic_compile, self._target)
        unit.compiler_version = CompilerVersion(
            compiler="solc", version=self._version(kwargs), optimized=None
        )
        working_dir = kwargs.get("solc_working_dir") or str(Path(self._target).resolve().parent)
        for path, info in self._output["sources"].items():
            filename = convert_filename(
                path, relative_to_short, crytic_compile, working_dir=working_dir
            )
            unit.create_source_unit(filename).ast = (
                info.get("ast") or info.get("AST") or info.get("legacyAST")
            )
        self._contracts(unit, crytic_compile, working_dir)

    def _contracts(self, unit: CompilationUnit, crytic_compile: "CryticCompile", wd: str) -> None:
        for key, contracts in _contracts_by_file(self._output.get("contracts", {})):
            filename = convert_filename(key, relative_to_short, crytic_compile, working_dir=wd)
            source_unit = unit.create_source_unit(filename)
            for name, info in contracts.items():
                source_unit.add_contract_name(name)
                unit.filename_to_contracts[filename].add(name)
                abi = info.get("abi", [])
                source_unit.abis[name] = json.loads(abi) if isinstance(abi, str) else abi
                evm = info.get("evm", {})
                init = evm.get("bytecode", {})
                runtime = evm.get("deployedBytecode", {})
                source_unit.bytecodes_init[name] = init.get("object", info.get("bin", ""))
                source_unit.bytecodes_runtime[name] = runtime.get(
                    "object", info.get("bin-runtime", "")
                )
                source_unit.srcmaps_init[name] = init.get("sourceMap", "").split(";")
                source_unit.srcmaps_runtime[name] = runtime.get("sourceMap", "").split(";")
                source_unit.natspec[name] = Natspec(
                    _json_field(info, "userdoc"), _json_field(info, "devdoc")
                )

    def _version(self, kwargs: dict[str, Any]) -> str:
        """From the build-info, the combined JSON, a contract's metadata, else the solc
        binary Slither is given"""
        for value in (self._data.get("solcVersion"), self._output.get("version")):
            if isinstance(value, str) and value:
                return str(value).split("+")[0]
        for _, contracts in _contracts_by_file(self._output.get("contracts", {})):
            for info in contracts.values():
                metadata = info.get("metadata")
                if isinstance(metadata, str) and metadata:
                    version = str(json.loads(metadata)["compiler"]["version"])
                    return version.split("+")[0]
        return get_version(kwargs.get("solc") or "solc", kwargs.get("solc_env"))

    def clean(self, **_kwargs: str) -> None:
        pass

    @staticmethod
    def is_supported(target: str, **kwargs: str) -> bool:
        return solc_json_platform_for(target, dict(kwargs)) is not None

    def is_dependency(self, path: str) -> bool:
        return "node_modules" in Path(path).parts

    def _guessed_tests(self) -> list[str]:
        return []


def _contracts_by_file(contracts: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """(file, {name: info}): the standard output nests by file, combined JSON keys file:name"""
    if all(isinstance(v, dict) and ":" not in k for k, v in contracts.items()) and all(
        all(isinstance(c, dict) for c in v.values()) for v in contracts.values()
    ):
        return sorted(contracts.items())
    by_file: dict[str, dict[str, Any]] = {}
    for key, info in contracts.items():
        by_file.setdefault(extract_filename(key), {})[extract_name(key)] = info
    return sorted(by_file.items())


def _json_field(info: dict[str, Any], key: str) -> dict[str, Any]:
    value = info.get(key, {})
    return json.loads(value) if isinstance(value, str) else value
