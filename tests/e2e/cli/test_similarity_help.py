import subprocess
import sys
from importlib import metadata

import pytest


@pytest.mark.parametrize(
    ("flag", "expected"),
    [("--help", "--filename"), ("--version", metadata.version("slither-analyzer"))],
)
def test_similarity_cli_metadata_without_extras(flag, expected):
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import runpy, sys; sys.modules['fasttext'] = None; "
            "runpy.run_module('slither.tools.similarity.__main__', run_name='__main__')",
            flag,
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert expected in result.stdout
