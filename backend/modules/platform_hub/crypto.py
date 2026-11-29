"""Encryption for secrets the platform registry stores (tenant DB passwords).

Fernet (AES-128-CBC + HMAC) with a key derived from NEXORA_PLATFORM_SECRET_KEY,
falling back to UNINEX_JWT_SECRET so a box that already has a strong JWT
secret needs no new setting. Changing whichever key is in use makes stored
passwords undecryptable -- they then have to be re-entered on the Tenants
screen (decrypt() returns None rather than raising).
"""
from __future__ import annotations

import base64
import hashlib
import os

from cryptography.fernet import Fernet, InvalidToken


def _fernet() -> Fernet:
    secret = (os.getenv("NEXORA_PLATFORM_SECRET_KEY", "").strip()
              or os.getenv("UNINEX_JWT_SECRET", "").strip()
              or "dev-only-insecure-secret-change-me")
    key = base64.urlsafe_b64encode(hashlib.sha256(f"nexora-platform-hub:{secret}".encode("utf-8")).digest())
    return Fernet(key)


def encrypt(value: str | None) -> str | None:
    if not value:
        return None
    return _fernet().encrypt(value.encode("utf-8")).decode("ascii")


def decrypt(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return _fernet().decrypt(value.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError):
        return None
