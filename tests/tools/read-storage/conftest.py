"""
Testing utilities for the read-storage tool
"""

import shutil
import socket
import subprocess
import time
from collections.abc import Generator
from dataclasses import dataclass

import pytest
from web3 import Web3
from web3.types import RPCEndpoint


@dataclass(frozen=True)
class AnvilInstance:
    provider: str
    eth_address: str
    eth_privkey: str


def _free_port() -> int:
    """A port no other process listens on (boxes run several test suites at once)"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_until_up(w3: Web3, process: subprocess.Popen, timeout: float = 30) -> None:
    deadline = time.monotonic() + timeout
    while not w3.is_connected():
        if process.poll() is not None:
            raise RuntimeError(f"anvil exited with status {process.returncode}")
        if time.monotonic() > deadline:
            raise RuntimeError(f"anvil did not answer within {timeout} s")
        time.sleep(0.1)


@pytest.fixture(scope="module", name="anvil")
def fixture_anvil() -> Generator[AnvilInstance, None, None]:
    """Fixture that runs anvil on a free port, with the test account funded"""
    anvil = shutil.which("anvil")
    if anvil is None:
        raise RuntimeError(
            "anvil was not found in PATH, install Foundry: "
            "https://getfoundry.sh/introduction/installation"
        )

    eth_address = "0xae17D2dD99e07CA3bF2571CCAcEAA9e2Aefc2Dc6"
    eth_privkey = (
        "0xe48ba530a63326818e116be262fd39ae6dcddd89da4b1f578be8afd4e8894b8d"  # gitleaks:allow
    )
    port = _free_port()
    provider = f"http://127.0.0.1:{port}"
    # The tests send unsigned transactions from the funded account
    command = [anvil, "--port", str(port), "--chain-id", "1", "--auto-impersonate", "--silent"]
    with subprocess.Popen(command) as process:
        try:
            w3 = Web3(Web3.HTTPProvider(provider, request_kwargs={"timeout": 30}))
            _wait_until_up(w3, process)
            w3.provider.make_request(RPCEndpoint("anvil_setBalance"), [eth_address, hex(10**24)])
            yield AnvilInstance(provider, eth_address, eth_privkey)
        finally:
            process.kill()
            process.wait()


@pytest.fixture(scope="module", name="web3")
def fixture_web3(anvil: AnvilInstance) -> Web3:
    return Web3(Web3.HTTPProvider(anvil.provider, request_kwargs={"timeout": 30}))
