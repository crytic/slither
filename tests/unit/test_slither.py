import argparse
import io
import json
import traceback
from unittest import mock

import pytest
from crytic_compile import InvalidCompilation

from slither import Slither
from slither.__main__ import process_all
from slither.exceptions import SlitherError

ADDRESS = "0x0000000000000000000000000000000000000001"
API_KEY = "SECRETKEY0123456789"


@pytest.fixture
def unverified_contract_on_etherscan():
    """Etherscan answers that the contract has no source; crytic-compile raises with its URL."""
    body = json.dumps({"message": "NOTOK", "result": "Contract source code not verified"})
    with mock.patch("urllib.request.urlopen", return_value=io.BytesIO(body.encode())):
        yield


def _assert_api_key_redacted(error: BaseException) -> None:
    report = "".join(traceback.format_exception(error))
    assert "Contract has no public source code" in report
    assert "apikey=<redacted>" in report
    assert API_KEY not in report


@pytest.mark.usefixtures("unverified_contract_on_etherscan")
def test_slither_invalid_compilation_redacts_api_key() -> None:
    with pytest.raises(SlitherError) as exc_info:
        Slither(ADDRESS, etherscan_api_key=API_KEY)
    _assert_api_key_redacted(exc_info.value)


@pytest.mark.usefixtures("unverified_contract_on_etherscan")
def test_cli_invalid_compilation_redacts_api_key() -> None:
    args = argparse.Namespace(etherscan_api_key=API_KEY)
    with pytest.raises(InvalidCompilation) as exc_info:
        process_all(ADDRESS, args, [], [])
    _assert_api_key_redacted(exc_info.value)
