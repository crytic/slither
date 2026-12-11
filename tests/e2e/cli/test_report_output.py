import json
import subprocess
import sys


def test_sarif_stdout_with_json_filter_and_profiling(tmp_path, solc_binary_path):
    contract = tmp_path / "contract.sol"
    contract.write_text("pragma solidity 0.8.28; contract lowercase {}")
    json_path = tmp_path / "report.json"
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "slither",
            str(contract),
            "--solc",
            solc_binary_path("0.8.28"),
            "--detect",
            "naming-convention",
            "--fail-none",
            "--sarif",
            "-",
            "--json",
            str(json_path),
            "--json-types",
            "list-printers",
            "--timing",
            "--perf",
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(result.stdout)["runs"][0]["results"]
    assert set(json.loads(json_path.read_text())["results"]) == {"list-printers"}
