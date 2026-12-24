from pathlib import Path
import threading

from crytic_compile import CryticCompile
from crytic_compile.platform.solc_standard_json import SolcStandardJson
from slither import Slither
from slither.solc_parsing.slither_compilation_unit_solc import SlitherCompilationUnitSolc

TEST_DATA_DIR = Path(__file__).resolve().parent / "test_data" / "inheritance_resolution"


# https://github.com/crytic/slither/issues/2304
def test_inheritance_with_renaming(solc_binary_path) -> None:
    solc_path = solc_binary_path("0.8.0")
    standard_json = SolcStandardJson()
    for source_file in Path(TEST_DATA_DIR / "renaming").rglob("*.sol"):
        standard_json.add_source_file(Path(source_file).as_posix())
    compilation = CryticCompile(standard_json, solc=solc_path)
    slither = Slither(compilation)

    a = slither.get_contract_from_name("A")[0]
    b = slither.get_contract_from_name("B")[0]
    c = slither.get_contract_from_name("C")[0]

    assert len(a.immediate_inheritance) == 1
    assert a.immediate_inheritance[0] == b
    assert len(a.inheritance) == 2
    assert a.inheritance[0] == b
    assert a.inheritance[1] == c
    assert len(a.explicit_base_constructor_calls) == 1
    a_base_constructor_call = a.explicit_base_constructor_calls[0]
    assert a_base_constructor_call == b.constructor

    assert len(b.inheritance) == 1
    assert b.inheritance[0] == c
    assert len(b.immediate_inheritance) == 1
    assert b.immediate_inheritance[0] == c
    assert len(b.explicit_base_constructor_calls) == 0


def test_inheritance_with_duplicate_names(solc_binary_path) -> None:
    solc_path = solc_binary_path("0.8.0")
    Slither(
        Path(TEST_DATA_DIR / "duplicate_names", "contract_with_duplicate_names.sol").as_posix(),
        solc=solc_path,
    )


# https://github.com/crytic/slither/issues/2757
def test_inheritance_name_collision_with_transitive_library(solc_binary_path, tmp_path) -> None:
    solc_path = solc_binary_path("0.8.24")
    (tmp_path / "A_IErrors.sol").write_text(
        "// SPDX-License-Identifier: MIT\n"
        "pragma solidity 0.8.24;\n"
        "interface Errors {\n"
        "    error Bad();\n"
        "}\n"
    )
    # Extra declarations shift the library's AST node ID so `library Errors` overwrites
    # `interface Errors` in `Vault`'s `file_scope.contracts["Errors"]` (matching 0xb78d... in #2757).
    (tmp_path / "Z_LibErrors.sol").write_text(
        "// SPDX-License-Identifier: MIT\n"
        "pragma solidity 0.8.24;\n"
        "error Dummy0();\n"
        "error Dummy1();\n"
        "error Dummy2();\n"
        "error Dummy3();\n"
        "library Errors {\n"
        "    function helper() internal pure returns (uint256) {\n"
        "        return 1;\n"
        "    }\n"
        "}\n"
    )
    (tmp_path / "M_Helper.sol").write_text(
        "// SPDX-License-Identifier: MIT\n"
        "pragma solidity 0.8.24;\n"
        'import {Errors} from "./Z_LibErrors.sol";\n'
        "library Helper {\n"
        "    function f() internal pure returns (uint256) {\n"
        "        return Errors.helper();\n"
        "    }\n"
        "}\n"
    )
    vault_sol = tmp_path / "Vault.sol"
    vault_sol.write_text(
        "// SPDX-License-Identifier: MIT\n"
        "pragma solidity 0.8.24;\n"
        'import {Errors} from "./A_IErrors.sol";\n'
        'import {Helper} from "./M_Helper.sol";\n'
        "contract Vault is Errors {\n"
        "    function g() external pure returns (uint256) {\n"
        "        return Helper.f();\n"
        "    }\n"
        "}\n"
    )

    result: dict[str, object] = {}

    def _run() -> None:
        try:
            result["slither"] = Slither(vault_sol.as_posix(), solc=solc_path)
        except Exception as exc:
            result["error"] = exc

    worker = threading.Thread(target=_run, daemon=True)
    worker.start()
    worker.join(timeout=5.0)
    assert not worker.is_alive(), "Slither hung while parsing colliding interface/library names"
    assert "error" not in result, f"Unexpected error: {result.get('error')}"

    slither = result["slither"]
    assert isinstance(slither, Slither)
    vault = slither.get_contract_from_name("Vault")[0]
    # Confirm the name collision in `file_scope.contracts` actually occurred, yet inheritance
    # resolved via AST node ID to `interface Errors` instead of `library Errors`.
    assert vault.file_scope.contracts["Errors"].is_library
    assert len(vault.inheritance) == 1
    assert vault.inheritance[0].name == "Errors"
    assert vault.inheritance[0].contract_kind == "interface"
    assert not vault.inheritance[0].is_library
    for parser in slither._parsers[0]._underlying_contract_to_parser.values():
        assert parser.is_analyzed


class _DummyContract:
    def __init__(self, name: str, inheritance: list[object]) -> None:
        self.name = name
        self.inheritance = inheritance


class _DummyContractParser:
    def __init__(self, underlying_contract: _DummyContract) -> None:
        self.underlying_contract = underlying_contract
        self._is_analyzed = False
        self.analyze_using_for_calls = 0

    @property
    def is_analyzed(self) -> bool:
        return self._is_analyzed

    def set_is_analyzed(self, is_analyzed: bool) -> None:
        self._is_analyzed = is_analyzed

    def analyze_using_for(self) -> None:
        self.analyze_using_for_calls += 1


def test_analyze_using_for_marks_libraries_analyzed() -> None:
    unit = SlitherCompilationUnitSolc.__new__(SlitherCompilationUnitSolc)
    unit._using_for_top_level_parser = []

    lib_contract = _DummyContract("LibContract", [])
    lib_parser = _DummyContractParser(lib_contract)

    child_contract = _DummyContract("ChildContract", [lib_contract])
    child_parser = _DummyContractParser(child_contract)

    unit._underlying_contract_to_parser = {
        lib_contract: lib_parser,
        child_contract: child_parser,
    }

    worker = threading.Thread(
        target=unit._analyze_using_for,
        args=([child_parser], [lib_parser]),
        daemon=True,
    )
    worker.start()
    worker.join(timeout=2.0)
    assert not worker.is_alive(), "_analyze_using_for hung waiting for library.is_analyzed"
    assert lib_parser.is_analyzed
    assert child_parser.is_analyzed
    assert lib_parser.analyze_using_for_calls == 1
    assert child_parser.analyze_using_for_calls == 1
