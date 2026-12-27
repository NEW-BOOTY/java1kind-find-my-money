"""Authenticated encryption for secrets at rest (connector credentials, CSV data).

Construction (stdlib only, no third-party crypto dependency):
  - Master key: FMM_ENCRYPTION_KEY env var (base64 or hex or raw passphrase),
    otherwise a key file at DATA_DIR/.encryption_key (mode 0600), generated
    on first use. The key never lives in the database.
  - Per-value: random 16-byte nonce. Keystream blocks are
    HMAC-SHA256(enc_key, nonce || counter); ciphertext = plaintext XOR keystream.
  - Tag: HMAC-SHA256(mac_key, nonce || ciphertext) (encrypt-then-MAC),
    verified in constant time before decryption.
  - enc_key / mac_key are domain-separated derivations of the master key.

Values are stored as "v1:<base64(nonce || tag || ciphertext)>". Anything not
carrying the prefix is treated as legacy plaintext and returned unchanged, so
pre-1.2 databases keep working and are re-encrypted on next write.

Copyright © 2026 Devin B. Royal. All Rights Reserved.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets

from . import config

_PREFIX = "v1:"
_NONCE_LEN = 16
_TAG_LEN = 32


def _master_key() -> bytes:
    env = os.environ.get("FMM_ENCRYPTION_KEY", "")
    if env:
        for decoder in (lambda s: base64.b64decode(s, validate=True),
                        lambda s: bytes.fromhex(s)):
            try:
                raw = decoder(env.strip())
                if len(raw) >= 16:
                    return raw
            except Exception:
                pass
        return hashlib.sha256(env.encode("utf-8")).digest()
    key_file = config.DATA_DIR / ".encryption_key"
    if key_file.exists():
        return key_file.read_bytes().strip()
    raw = secrets.token_bytes(32)
    key_file.write_bytes(raw)
    try:
        key_file.chmod(0o600)
    except OSError:
        pass
    return raw


def _subkeys() -> tuple[bytes, bytes]:
    master = _master_key()
    enc = hmac.new(master, b"fmm-vault-enc", hashlib.sha256).digest()
    mac = hmac.new(master, b"fmm-vault-mac", hashlib.sha256).digest()
    return enc, mac


def _keystream(enc_key: bytes, nonce: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        out.extend(hmac.new(enc_key, nonce + counter.to_bytes(8, "big"),
                            hashlib.sha256).digest())
        counter += 1
    return bytes(out[:length])


def encrypt_text(plaintext: str) -> str:
    if plaintext is None:
        return ""
    if plaintext.startswith(_PREFIX):
        return plaintext
    enc_key, mac_key = _subkeys()
    nonce = secrets.token_bytes(_NONCE_LEN)
    data = plaintext.encode("utf-8")
    stream = _keystream(enc_key, nonce, len(data))
    cipher = bytes(a ^ b for a, b in zip(data, stream))
    tag = hmac.new(mac_key, nonce + cipher, hashlib.sha256).digest()
    return _PREFIX + base64.b64encode(nonce + tag + cipher).decode("ascii")


def decrypt_text(value: str) -> str:
    if not value or not value.startswith(_PREFIX):
        return value or ""
    enc_key, mac_key = _subkeys()
    try:
        blob = base64.b64decode(value[len(_PREFIX):], validate=True)
    except Exception as exc:
        raise ValueError("vault value is not valid base64") from exc
    nonce, tag, cipher = blob[:_NONCE_LEN], blob[_NONCE_LEN:_NONCE_LEN + _TAG_LEN], blob[_NONCE_LEN + _TAG_LEN:]
    expect = hmac.new(mac_key, nonce + cipher, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expect):
        raise ValueError("vault value failed integrity check (wrong key or tampered data)")
    stream = _keystream(enc_key, nonce, len(cipher))
    return bytes(a ^ b for a, b in zip(cipher, stream)).decode("utf-8")


def is_encrypted(value: str) -> bool:
    return bool(value) and value.startswith(_PREFIX)


# Keys inside a connection config that carry secrets or bulk private data.
SECRET_CONFIG_KEYS = ("token", "api_key", "csv_text")


def encrypt_config(cfg: dict) -> dict:
    out = dict(cfg)
    for key in SECRET_CONFIG_KEYS:
        if out.get(key):
            out[key] = encrypt_text(str(out[key]))
    return out


def decrypt_config(cfg: dict) -> dict:
    out = dict(cfg)
    for key in SECRET_CONFIG_KEYS:
        if out.get(key):
            out[key] = decrypt_text(str(out[key]))
    return out
