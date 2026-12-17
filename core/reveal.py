"""Keep Claude's answers out of sight until the coder has answered.

The repository is public, so the answers shown in step 2 are stored encrypted
(``data/reveal/<meeting>.bin``) and the key is kept outside it: in the app's
Streamlit secrets (``reveal_key``), or in ``private/meetings/reveal_key.txt``
when the app runs locally. Without the key the app still collects the blind
answers and simply skips step 2.

Standard library only (the deployed environment is frozen): SHA-256 in counter
mode as the key stream and HMAC-SHA-256 over nonce and ciphertext, with the
nonce derived from the content so that a rebuild gives identical files. This
is meant to stop a coder from reading the answers in the repository, nothing
more demanding.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import zlib

_MAGIC = b"FSR1"
_BLOCK = 8192   # bytes


class RevealError(ValueError):
    """Wrong key, or a damaged file."""


def new_key() -> str:
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii")


def _keys(key: str) -> tuple[bytes, bytes]:
    try:
        raw = base64.urlsafe_b64decode(str(key).strip().encode("ascii"))
    except Exception as exc:
        raise RevealError("The reveal key is not valid.") from exc
    if len(raw) != 32:
        raise RevealError("The reveal key is not valid.")
    return hashlib.sha256(b"encrypt" + raw).digest(), hashlib.sha256(b"authenticate" + raw).digest()


def _xor(data: bytes, key: bytes, nonce: bytes) -> bytes:
    stream = b"".join(hashlib.sha256(key + nonce + i.to_bytes(8, "big")).digest()
                      for i in range((len(data) + 31) // 32))
    return bytes(a ^ b for a, b in zip(data, stream))


def seal(content: object, key: str) -> bytes:
    enc, mac = _keys(key)
    data = zlib.compress(json.dumps(content, ensure_ascii=False, sort_keys=True).encode("utf-8"), 9)
    data += bytes(-len(data) % _BLOCK)   # every file has the same size: the length would be a hint too
    nonce = hmac.new(mac, b"nonce" + data, hashlib.sha256).digest()[:16]
    body = _xor(data, enc, nonce)
    return _MAGIC + nonce + hmac.new(mac, nonce + body, hashlib.sha256).digest() + body


def _checked(blob: bytes, key: str) -> tuple[bytes, bytes, bytes]:
    """The encryption key, the nonce and the body of an intact file that the key fits."""
    enc, mac = _keys(key)
    if blob[:4] != _MAGIC or len(blob) < 52:
        raise RevealError("Not a sealed answers file.")
    nonce, tag, body = blob[4:20], blob[20:52], blob[52:]
    if not hmac.compare_digest(tag, hmac.new(mac, nonce + body, hashlib.sha256).digest()):
        raise RevealError("The reveal key does not fit this file.")
    return enc, nonce, body


def fits(blob: bytes, key: str) -> bool:
    """Whether ``unseal`` would open this file. Nothing is decrypted."""
    try:
        _checked(blob, key)
    except RevealError:
        return False
    return True


def unseal(blob: bytes, key: str) -> object:
    enc, nonce, body = _checked(blob, key)
    return json.loads(zlib.decompress(_xor(body, enc, nonce)).decode("utf-8"))
