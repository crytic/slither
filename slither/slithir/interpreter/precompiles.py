"""The precompiled contracts that calls can reach (ecrecover, sha256, ripemd160, identity,
modexp). The others are not modelled."""

import hashlib
from collections.abc import Callable

from slither.slithir.interpreter.errors import Unsupported

SECP256K1_ORDER = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
# Addresses up to this one are precompiles (or reserved for them) in the latest EVM versions
LAST_PRECOMPILE = 0x11


def _word(data: bytes, index: int) -> int:
    return int.from_bytes(data[32 * index : 32 * index + 32].ljust(32, b"\0"), "big")


def ecrecover(digest: bytes, v: int, r: int, s: int) -> int | None:
    """The signer of `digest`, None for an invalid signature."""
    from eth_keys import KeyAPI
    from eth_keys.exceptions import BadSignature

    if v not in (27, 28) or not 0 < r < SECP256K1_ORDER or not 0 < s < SECP256K1_ORDER:
        return None
    try:
        signature = KeyAPI.Signature(vrs=(v - 27, r, s))
        public_key = signature.recover_public_key_from_msg_hash(digest)
    except BadSignature:
        return None
    return int.from_bytes(public_key.to_canonical_address(), "big")


def _ecrecover(data: bytes) -> bytes:
    data = data[:128].ljust(128, b"\0")
    signer = ecrecover(data[:32], _word(data, 1), _word(data, 2), _word(data, 3))
    return b"" if signer is None else signer.to_bytes(32, "big")


def _sha256(data: bytes) -> bytes:
    return hashlib.sha256(data).digest()


def _ripemd160(data: bytes) -> bytes:
    from Crypto.Hash import RIPEMD160

    return RIPEMD160.new(data).digest().rjust(32, b"\0")


def _identity(data: bytes) -> bytes:
    return data


def _modexp(data: bytes) -> bytes:
    base_size, exponent_size, modulus_size = (_word(data, i) for i in range(3))
    if max(base_size, exponent_size, modulus_size) > 1024:
        raise Unsupported("modexp with operands of more than 1024 bytes")
    body = data[96:].ljust(base_size + exponent_size + modulus_size, b"\0")
    base = int.from_bytes(body[:base_size], "big")
    exponent = int.from_bytes(body[base_size : base_size + exponent_size], "big")
    modulus = int.from_bytes(body[base_size + exponent_size :][:modulus_size], "big")
    result = pow(base, exponent, modulus) if modulus else 0
    return result.to_bytes(modulus_size, "big") if modulus_size else b""


PRECOMPILES: dict[int, Callable[[bytes], bytes]] = {
    1: _ecrecover,
    2: _sha256,
    3: _ripemd160,
    4: _identity,
    5: _modexp,
}


def run_precompile(address: int, data: bytes) -> bytes:
    precompile = PRECOMPILES.get(address)
    if precompile is None:
        raise Unsupported(f"call to the precompile at {address:#x}")
    return precompile(data)


def is_precompile(address: int) -> bool:
    return 0 < address <= LAST_PRECOMPILE
