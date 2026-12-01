"""World state of the interpreter: accounts, storage, logs and the block environment."""

from dataclasses import dataclass, field

from eth_utils.crypto import keccak

from slither.core.declarations.contract import Contract
from slither.core.variables.state_variable import StateVariable
from slither.slithir.interpreter.memory import Memory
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

    def block_hash(self, number: int) -> bytes:
        """Hashes of the 256 previous blocks, as revm defines them without a database
        (keccak256 of the decimal block number); 0 for other blocks."""
        if not self.number - 256 <= number < self.number:
            return bytes(32)
        return keccak(text=str(number))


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
    # The deployed code, when it is not the contract's (a minimal proxy running its target)
    code: bytes | None = None


@dataclass
class CallContext:
    """What a message call has of its own: its memory and the data its last call returned."""

    memory: Memory = field(default_factory=Memory)
    returndata: bytes = b""
    # Bounds on the words of the EVM stack that its running internal calls use (see
    # Interpreter.stack_frame), and the activations of each function
    stack_low: int = 0
    stack_high: int = 0
    active: dict[object, int] = field(default_factory=dict)


@dataclass(frozen=True)
class TxResult:
    success: bool
    output: bytes
    logs: tuple[Log, ...]


@dataclass
class Snapshot:
    storages: dict[int, dict[int, int]]
    transient_storages: dict[int, dict[int, int]]
    immutables: dict[int, dict[StateVariable, Value]]
    instances: dict[int, ContractInstance]
    balances: dict[int, int]
    nonces: dict[int, int]
    log_count: int
    # The number of storage writes of each account so far
    writes: dict[int, int]
    destroyed: set[int]
    locks: set[int]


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


def create2_address(sender: int, salt: bytes, init_code: bytes) -> int:
    """Address of a contract created with CREATE2 by `sender`."""
    data = b"\xff" + sender.to_bytes(20, "big") + salt + keccak(init_code)
    return int.from_bytes(keccak(data)[12:], "big")


def _nonzero(words: dict[int, int]) -> dict[int, int]:
    return {slot: word for slot, word in words.items() if word}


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
        # contracts created in the current transaction (selfdestruct deletes only those)
        self.created: set[int] = set()
        # contracts deleted by selfdestruct at the end of the transaction
        self.destroyed: set[int] = set()
        # contracts whose (transient) Vyper reentrancy lock is taken
        self.locks: set[int] = set()

    def snapshot(self) -> Snapshot:
        return Snapshot(
            storages={a: dict(i.storage.words) for a, i in self.instances.items()},
            transient_storages={
                a: dict(i.storage.transient_words) for a, i in self.instances.items()
            },
            immutables={a: dict(i.immutables) for a, i in self.instances.items()},
            instances=dict(self.instances),
            balances=dict(self.balances),
            nonces=dict(self.nonces),
            log_count=len(self.logs),
            writes={a: i.storage.writes for a, i in self.instances.items()},
            destroyed=set(self.destroyed),
            locks=set(self.locks),
        )

    def restore(self, snapshot: Snapshot) -> None:
        """Roll the world back to `snapshot`.

        Storage and immutables are restored in place: the frames running on an account, and
        the delegate calls sharing its storage, keep seeing its current state.
        """
        self.instances = dict(snapshot.instances)
        for address, instance in self.instances.items():
            instance.storage.words = dict(snapshot.storages[address])
            instance.storage.transient_words = dict(snapshot.transient_storages[address])
            # A reverted write is no write: a static call around the reverted call may go on
            instance.storage.writes = snapshot.writes[address]
            instance.immutables.clear()
            instance.immutables.update(snapshot.immutables[address])
        self.balances = dict(snapshot.balances)
        self.nonces = dict(snapshot.nonces)
        self.destroyed = set(snapshot.destroyed)
        self.locks = set(snapshot.locks)
        del self.logs[snapshot.log_count :]

    def storage_writes(self) -> int:
        return sum(instance.storage.writes for instance in self.instances.values())

    def changed_since(self, snapshot: Snapshot) -> bool:
        """Whether the state changed since `snapshot`, or storage was written (what a static
        call may not do)."""
        if len(self.logs) != snapshot.log_count or self.balances != snapshot.balances:
            return True
        if self.storage_writes() != sum(snapshot.writes.values()):
            return True
        if set(self.instances) != set(snapshot.instances):
            return True
        for address, instance in self.instances.items():
            storage = instance.storage
            if _nonzero(storage.words) != _nonzero(snapshot.storages[address]):
                return True
            if _nonzero(storage.transient_words) != _nonzero(snapshot.transient_storages[address]):
                return True
        return self.destroyed != snapshot.destroyed

    def end_transaction(self) -> None:
        for instance in self.instances.values():
            # EIP-1153: the transient storage is cleared at the end of the transaction
            instance.storage.transient_words.clear()
        for address in self.destroyed:
            self.instances.pop(address, None)
            self.balances.pop(address, None)
        self.destroyed.clear()
        self.created.clear()
        self.locks.clear()

    def transfer(self, sender: int, receiver: int, value: int) -> bool:
        if value == 0:
            return True
        if self.balances.get(sender, 0) < value:
            return False
        self.balances[sender] -= value
        self.balances[receiver] = self.balances.get(receiver, 0) + value
        return True
