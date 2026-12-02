"""Encryption of sensitive settings at rest (Fernet / AES-128-CBC + HMAC)."""
from __future__ import annotations

import os
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken

from .config import get_env
from .db import session_scope
from .models import Secret


@lru_cache
def _fernet() -> Fernet:
    env = get_env()
    key = env.trt_secret_key.strip()
    if not key:
        key_file = env.data_path / "secret.key"
        if key_file.exists():
            key = key_file.read_text().strip()
        else:
            key = Fernet.generate_key().decode()
            key_file.write_text(key)
            try:
                os.chmod(key_file, 0o600)
            except OSError:
                pass
    return Fernet(key.encode())


def set_secret(name: str, value: str) -> None:
    token = _fernet().encrypt(value.encode()).decode()
    with session_scope() as s:
        row = s.get(Secret, name)
        if row:
            row.ciphertext = token
        else:
            s.add(Secret(key=name, ciphertext=token))


def get_secret(name: str) -> str | None:
    with session_scope() as s:
        row = s.get(Secret, name)
        if not row:
            return None
        try:
            return _fernet().decrypt(row.ciphertext.encode()).decode()
        except InvalidToken:
            return None


def delete_secret(name: str) -> None:
    with session_scope() as s:
        row = s.get(Secret, name)
        if row:
            s.delete(row)


def mask(value: str | None, keep: int = 4) -> str:
    if not value:
        return ""
    if len(value) <= keep:
        return "*" * len(value)
    return "*" * (len(value) - keep) + value[-keep:]
