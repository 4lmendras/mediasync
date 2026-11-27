"""Encryption helpers for locally stored Arr API credentials."""
import os

from cryptography.fernet import Fernet, InvalidToken


def _fernet():
    key = os.getenv("MEDIASYNC_CREDENTIALS_KEY", "").strip()
    if not key:
        raise RuntimeError("MEDIASYNC_CREDENTIALS_KEY is not configured")
    try:
        return Fernet(key.encode("ascii"))
    except (ValueError, UnicodeEncodeError) as exc:
        raise RuntimeError("MEDIASYNC_CREDENTIALS_KEY must be a Fernet key") from exc


def encrypt_secret(value: str) -> str:
    return _fernet().encrypt(value.encode("utf-8")).decode("ascii")


def decrypt_secret(value: str) -> str:
    try:
        return _fernet().decrypt(value.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError, UnicodeEncodeError) as exc:
        raise RuntimeError("Stored Arr credential cannot be decrypted") from exc
