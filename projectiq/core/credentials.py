"""Credential storage. On Windows, secrets are encrypted with DPAPI for the current Windows user, so the value in
the settings database is unreadable to other accounts or on another PC. Other platforms (development only)
fall back to an unencrypted value, marked as such.
"""
from __future__ import annotations

import base64
import sys

PREFIX_DPAPI = "dpapi:"
PREFIX_PLAIN = "plain:"


def _dpapi(data: bytes, encrypt: bool) -> bytes:
    import ctypes
    from ctypes import wintypes

    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    buf = ctypes.create_string_buffer(data, len(data))
    blob_in = BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    blob_out = BLOB()
    fn = crypt32.CryptProtectData if encrypt else crypt32.CryptUnprotectData
    # 0x1 = CRYPTPROTECT_UI_FORBIDDEN
    ok = fn(ctypes.byref(blob_in), None, None, None, None, 0x1, ctypes.byref(blob_out))
    if not ok:
        raise OSError("Windows could not protect/unprotect the stored credential.")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def protect(secret: str) -> str:
    if not secret:
        return ""
    if sys.platform == "win32":
        return PREFIX_DPAPI + base64.b64encode(_dpapi(secret.encode("utf-8"), True)).decode("ascii")
    return PREFIX_PLAIN + secret


def unprotect(stored: str | None) -> str:
    """Returns the secret, or "" if it can't be decrypted (e.g. the database was copied from another user)."""
    if not stored:
        return ""
    if stored.startswith(PREFIX_DPAPI):
        if sys.platform != "win32":
            return ""
        try:
            return _dpapi(base64.b64decode(stored[len(PREFIX_DPAPI):]), False).decode("utf-8")
        except (OSError, ValueError):
            return ""
    if stored.startswith(PREFIX_PLAIN):
        return stored[len(PREFIX_PLAIN):]
    return stored  # legacy unencrypted value from v1.0; re-saved encrypted by get_secret


def get_secret(db, key: str) -> str:
    stored = db.get_setting(key) or ""
    value = unprotect(stored)
    if value and not stored.startswith((PREFIX_DPAPI, PREFIX_PLAIN)):
        db.set_setting(key, protect(value))  # migrate v1.0 plain-text value
    return value


def set_secret(db, key: str, value: str) -> None:
    db.set_setting(key, protect(value.strip()) if value and value.strip() else None)
