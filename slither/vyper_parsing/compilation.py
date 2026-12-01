"""
Compilation of Vyper targets for Slither.

The Vyper frontend relies on the annotated (typed) AST of the target and of every module it
imports, and on the storage layout. crytic-compile's Vyper platform returns them for Vyper >= 0.4
from the release that defines VYPER_MODULES_MIN_VERSION; with older releases, which only request
the untyped AST of the target and fail on the object source map of Vyper >= 0.4, this platform
compiles the target itself.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import crytic_compile.platform.vyper as crytic_compile_vyper
from crytic_compile.compilation_unit import CompilationUnit
from crytic_compile.compiler.compiler import CompilerVersion
from crytic_compile.platform.exceptions import InvalidCompilation
from crytic_compile.platform.solc_standard_json import SolcStandardJson
from crytic_compile.platform.vyper import VyperStandardJson
from crytic_compile.utils.naming import Filename, convert_filename
from crytic_compile.utils.natspec import Natspec

if TYPE_CHECKING:
    from crytic_compile import CryticCompile

MIN_VYPER_VERSION = (0, 4, 0)

# Whether the installed crytic-compile compiles Vyper >= 0.4 modules with their annotated ASTs
CRYTIC_COMPILE_COMPILES_MODULES = hasattr(crytic_compile_vyper, "VYPER_MODULES_MIN_VERSION")

# One line of JSON (or hex) is printed per requested output, in this order
_OUTPUT_FORMATS = (
    "annotated_ast",
    "abi",
    "bytecode",
    "bytecode_runtime",
    "source_map_runtime",
    "devdoc",
    "userdoc",
    "layout",
)

_VERSION_RE = re.compile(r"(\d+)\.(\d+)\.(\d+)((?:a|b|rc)\d+)?")


@dataclass(frozen=True)
class VyperVersion:
    major: int
    minor: int
    patch: int
    pre_release: str | None
    text: str

    @property
    def is_supported(self) -> bool:
        return (self.major, self.minor, self.patch) >= MIN_VYPER_VERSION

    def __str__(self) -> str:
        return self.text


def parse_vyper_version(text: str) -> VyperVersion:
    match = _VERSION_RE.search(text)
    if match is None:
        raise InvalidCompilation(f"Could not read the Vyper version from {text!r}")
    return VyperVersion(
        major=int(match.group(1)),
        minor=int(match.group(2)),
        patch=int(match.group(3)),
        pre_release=match.group(4),
        text=match.group(0),
    )


def unsupported_version_message(version: VyperVersion, vyper_bin: str) -> str:
    minimum = ".".join(str(x) for x in MIN_VYPER_VERSION)
    return (
        f"Vyper {version} ({vyper_bin}) is not supported: Slither requires Vyper >= {minimum}, "
        "whose typed AST and module system the Vyper frontend relies on. "
        "Install a newer compiler (pip install vyper) and put it first on PATH, "
        "or pass its path with --vyper (vyper= in the Slither Python API). "
        "Slither 0.11.6 is the last release that analyzes Vyper 0.3.x."
    )


def _run(cmd: list[str], cwd: str | None = None) -> str:
    executable = shutil.which(cmd[0])
    if executable is None:
        raise InvalidCompilation(f"Vyper compiler not found: {cmd[0]}")
    process = subprocess.run(
        [executable, *cmd[1:]], capture_output=True, text=True, check=False, cwd=cwd
    )
    if process.returncode != 0:
        raise InvalidCompilation(
            f"Vyper compilation failed ({' '.join(cmd)}):\n{process.stderr.strip()}"
        )
    return process.stdout


def vyper_platform_for(target: str, kwargs: dict[str, Any]) -> VyperPlatform | None:
    """The platform compiling target, when target is a Vyper file Slither compiles itself."""
    if kwargs.get("vyper_ignore") or kwargs.get("compile_force_framework") not in (None, "vyper"):
        return None
    if not (target.endswith(".vy") and os.path.isfile(target)):
        return None
    return VyperPlatform(Path(target))


def compile_targets(target: str, kwargs: dict[str, Any]) -> list[CryticCompile]:
    """
    crytic-compile's compile_all, with the Vyper files compiled by VyperPlatform: a Vyper
    file, or each Vyper file of a directory that no framework supports (each is a separate
    compilation target).
    """
    from crytic_compile import CryticCompile as CryticCompileClass, compile_all

    from slither.solc_parsing.compiler_output import solc_json_platform_for

    platform = vyper_platform_for(target, kwargs) or solc_json_platform_for(target, kwargs)
    if platform is not None:
        return [CryticCompileClass(platform, **kwargs)]
    vyper_files = _vyper_files_of_directory(target, kwargs)
    if not vyper_files:
        return compile_all(target, **kwargs)
    solidity_files = sorted(str(f) for f in Path(target).glob("*.sol"))
    compilations = _solidity_compilations(solidity_files, kwargs)
    for vyper_file in vyper_roots(vyper_files, Path(target)):
        platform = VyperPlatform(vyper_file)
        platform.search_paths = [Path(target)]
        compilations.append(CryticCompileClass(platform, **kwargs))
    return compilations


# Directories of tools and dependencies, not of the project's sources
_SKIPPED_DIRECTORIES = {"node_modules", "venv", ".venv", "lib", "site-packages"}


def _vyper_files_of_directory(target: str, kwargs: dict[str, Any]) -> list[Path]:
    """The Vyper files under target when it is a directory that no framework supports, or
    when the Vyper framework is forced (``--compile-force-framework vyper``)."""
    from crytic_compile.crytic_compile import is_supported

    if kwargs.get("vyper_ignore") or not os.path.isdir(target):
        return []
    forced = kwargs.get("compile_force_framework")
    if forced not in (None, "vyper") or (forced is None and is_supported(target)):
        return []
    root = Path(target)
    return sorted(
        path
        for path in root.rglob("*.vy")
        if not any(
            part in _SKIPPED_DIRECTORIES or part.startswith(".")
            for part in path.relative_to(root).parts[:-1]
        )
    )


_IMPORT = re.compile(r"^[ \t]*import[ \t]+([\w.]+)", re.MULTILINE)
_FROM_IMPORT = re.compile(
    r"^[ \t]*from[ \t]+(\.*)([\w.]*)[ \t]+import[ \t]+([\w \t,]+)", re.MULTILINE
)


def _imported_paths(path: Path, root: Path) -> set[Path]:
    """The files that the imports of a Vyper file may name: ``import a.b`` and
    ``from a import b`` search the root, ``from . import b`` the directory of the file."""
    text = path.read_text(encoding="utf-8", errors="replace")
    names: list[tuple[Path, str]] = [(root, match.group(1)) for match in _IMPORT.finditer(text)]
    for dots, package, imported in _FROM_IMPORT.findall(text):
        base = root
        if dots:
            base = path.parent
            for _ in range(len(dots) - 1):
                base = base.parent
        for name in imported.split(","):
            name = name.split(" as ")[0].strip()
            if name:
                names.append((base, f"{package}.{name}" if package else name))
    return {
        (base / dotted.replace(".", "/")).with_suffix(".vy").resolve() for base, dotted in names
    }


def vyper_roots(files: list[Path], root: Path) -> list[Path]:
    """
    The Vyper files of a directory that no other file imports. A module imported elsewhere is
    analyzed with the contracts that import it: alone, it may not even compile (a module that
    ``uses:`` another one needs a contract that ``initializes:`` it).
    """
    imported: set[Path] = set()
    for path in files:
        imported |= _imported_paths(path, root)
    return [path for path in files if path.resolve() not in imported]


def _solidity_compilations(files: list[str], kwargs: dict[str, Any]) -> list[CryticCompile]:
    from crytic_compile import CryticCompile as CryticCompileClass

    if kwargs.get("solc_standard_json") and files:
        standard_json = SolcStandardJson()
        standard_json.add_source_files(files)
        return [CryticCompileClass(standard_json, **kwargs)]
    return [CryticCompileClass(f, **kwargs) for f in files]


def vyper_version(vyper_bin: str) -> VyperVersion:
    return parse_vyper_version(_run([vyper_bin, "--version"]))


def run_vyper(
    vyper_bin: str, target: str, search_paths: list[Path] | None = None
) -> dict[str, Any]:
    """Return the requested outputs of compiling target, keyed by output name."""
    paths = [option for path in search_paths or [] for option in ("-p", str(path))]
    # Decimals are opt-in; enabling them does not change the compilation of other code
    stdout = _run([vyper_bin, "--enable-decimals", *paths, "-f", ",".join(_OUTPUT_FORMATS), target])
    lines = [line for line in stdout.splitlines() if line.strip()]
    if len(lines) != len(_OUTPUT_FORMATS):
        raise InvalidCompilation(f"Unexpected output of {vyper_bin} for {target}")
    outputs: dict[str, Any] = {}
    for name, line in zip(_OUTPUT_FORMATS, lines, strict=True):
        outputs[name] = line if name.startswith("bytecode") else json.loads(line)
    return outputs


def _strip_0x(value: str) -> str:
    return value[2:] if value.startswith("0x") else value


def _runtime_source_map(raw: Any) -> list[str]:
    if isinstance(raw, dict):
        raw = raw.get("pc_pos_map_compressed", "")
    return str(raw).split(";") if raw else []


class VyperPlatform(VyperStandardJson):
    """
    Vyper (>= 0.4) platform producing the annotated AST of every compiled module: crytic-compile's
    own when it supports Vyper 0.4 modules, else compiling the target itself.
    """

    HIDE = True
    # Where the compiler looks for imported modules, besides its defaults
    search_paths: list[Path] | None = None

    def compile(self, crytic_compile: CryticCompile, **kwargs: str) -> None:
        vyper_bin = kwargs.get("vyper") or "vyper"
        version = vyper_version(vyper_bin)
        if not version.is_supported:
            raise InvalidCompilation(unsupported_version_message(version, vyper_bin))
        if CRYTIC_COMPILE_COMPILES_MODULES:
            # Decimals are opt-in; enabling them does not change the compilation of other code.
            # crytic-compile annotates its options as str, whatever their type
            options: dict[str, Any] = {**kwargs, "vyper_enable_decimals": True}
            super().compile(crytic_compile, **options)
            return

        outputs = run_vyper(vyper_bin, self._target, self.search_paths)
        compilation_unit = CompilationUnit(crytic_compile, self._target)
        compilation_unit.compiler_version = CompilerVersion(
            compiler="vyper", version=version.text, optimized=None, via_ir=False
        )

        annotated = outputs["annotated_ast"]
        main_ast: dict[str, Any] = annotated["ast"]
        filename = _register_module(compilation_unit, crytic_compile, main_ast)
        # Vyper does not pack storage: the layout comes from the compiler
        compilation_unit.create_source_unit(filename).ast["layout"] = outputs["layout"]
        for module_ast in annotated.get("imports", []):
            _register_module(compilation_unit, crytic_compile, module_ast)

        source_unit = compilation_unit.create_source_unit(filename)
        name = Path(self._target).stem
        source_unit.add_contract_name(name)
        compilation_unit.filename_to_contracts[filename].add(name)
        source_unit.abis[name] = outputs["abi"]
        source_unit.bytecodes_init[name] = _strip_0x(outputs["bytecode"])
        source_unit.bytecodes_runtime[name] = _strip_0x(outputs["bytecode_runtime"])
        # Vyper does not provide the source mapping of the init bytecode
        source_unit.srcmaps_init[name] = []
        source_unit.srcmaps_runtime[name] = _runtime_source_map(outputs["source_map_runtime"])
        source_unit.natspec[name] = Natspec(outputs["userdoc"], outputs["devdoc"])


def _module_filename(crytic_compile: CryticCompile, module_ast: dict[str, Any]) -> Filename:
    resolved = str(module_ast.get("resolved_path") or module_ast.get("path") or module_ast["name"])
    if os.path.isfile(resolved):
        return convert_filename(resolved, lambda p: p, crytic_compile)
    # Interfaces bundled inside a compiled Vyper binary have no file on disk
    return Filename(absolute=resolved, used=resolved, relative=resolved, short=resolved)


def _register_module(
    compilation_unit: CompilationUnit, crytic_compile: CryticCompile, module_ast: dict[str, Any]
) -> Filename:
    filename = _module_filename(crytic_compile, module_ast)
    source_unit = compilation_unit.create_source_unit(filename)
    source_unit.ast = {"ast": module_ast, "id": module_ast.get("source_id", 0)}
    return filename
