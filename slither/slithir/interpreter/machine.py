"""World state of the interpreter: accounts, storage, logs and the block environment."""

from dataclasses import dataclass, field

from eth_utils.crypto import keccak

from slither.core.declarations.contract import Contract
from slither.core.variables.state_variable import StateVariable
from slither.slithir.interpreter.storage import Storage
from slither.slithir.interpreter.values import Value


@dataclass(frozen=True)
class BlockEnv:
    number: int = 1
    timestamp: int = 1_700_000_000
    coinbase: int = 0xC0FFEE
    chain_id: int = 1
    base_fee: int = 0
    gas_limit: int = 30_000_000
    prevrandao: int = 0
    gas_price: int = 0


@dataclass(frozen=True)
class Log:
    address: int
    topics: tuple[bytes, ...]
    data: bytes


@dataclass(frozen=True)
class Message:
    sender: int
    value: int
    data: bytes
    origin: int


@dataclass
class ContractInstance:
    contract: Contract
    address: int
    storage: Storage = field(default_factory=Storage)
    immutables: dict[StateVariable, Value] = field(default_factory=dict)
    # False while the constructor runs: the account has no code yet
    deployed: bool = True


@dataclass(frozen=True)
class TxResult:
    success: bool
    output: bytes
    logs: tuple[Log, ...]


@dataclass
class Snapshot:
    storages: dict[int, Storage]
    immutables: dict[int, dict[StateVariable, Value]]
    instances: dict[int, ContractInstance]
    balances: dict[int, int]
    nonces: dict[int, int]
    log_count: int


def _rlp_bytes(data: bytes) -> bytes:
    if len(data) == 1 and data[0] < 0x80:
        return data
    return bytes([0x80 + len(data)]) + data


def create_address(sender: int, nonce: int) -> int:
    """Address of a contract created with CREATE by `sender` at `nonce`."""
    nonce_bytes = nonce.to_bytes((nonce.bit_length() + 7) // 8, "big") if nonce else b""
    payload = _rlp_bytes(sender.to_bytes(20, "big")) + _rlp_bytes(nonce_bytes)
    encoded = bytes([0xC0 + len(payload)]) + payload
    return int.from_bytes(keccak(encoded)[12:], "big")


class World:
    """Accounts known to the interpreter."""

    def code_at(self, address: int) -> ContractInstance | None:
        """The contract deployed at `address`, None for accounts without code."""
        instance = self.instances.get(address)
        return instance if instance is not None and instance.deployed else None

    def __init__(self) -> None:
        self.instances: dict[int, ContractInstance] = {}
        self.balances: dict[int, int] = {}
        self.nonces: dict[int, int] = {}
        self.logs: list[Log] = []

    def snapshot(self) -> Snapshot:
        return Snapshot(
            storages={a: i.storage.copy() for a, i in self.instances.items()},
            immutables={a: dict(i.immutables) for a, i in self.instances.items()},
            instances=dict(self.instances),
            balances=dict(self.balances),
            nonces=dict(self.nonces),
            log_count=len(self.logs),
        )

    def restore(self, snapshot: Snapshot) -> None:
        self.instances = dict(snapshot.instances)
        for address, instance in self.instances.items():
            instance.storage = snapshot.storages[address].copy()
            instance.immutables = dict(snapshot.immutables[address])
        self.balances = dict(snapshot.balances)
        self.nonces = dict(snapshot.nonces)
        del self.logs[snapshot.log_count :]

    def transfer(self, sender: int, receiver: int, value: int) -> bool:
        if value == 0:
            return True
        if self.balances.get(sender, 0) < value:
            return False
        self.balances[sender] -= value
        self.balances[receiver] = self.balances.get(receiver, 0) + value
        return True
