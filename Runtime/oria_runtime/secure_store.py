from __future__ import annotations

import ctypes
import os
from ctypes import wintypes
from pathlib import Path


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]


class WindowsDPAPI:
    """User-scoped Windows DPAPI storage; protected data is not portable to another Windows account."""

    CRYPTPROTECT_UI_FORBIDDEN = 0x1

    @staticmethod
    def _blob(data: bytes):
        buffer = ctypes.create_string_buffer(data)
        blob = _DATA_BLOB(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_byte)))
        return blob, buffer

    @classmethod
    def protect(cls, data: bytes) -> bytes:
        if os.name != "nt":
            raise OSError("Le stockage sécurisé Oria nécessite Windows.")
        source, source_buffer = cls._blob(data)
        output = _DATA_BLOB()
        crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        crypt32.CryptProtectData.argtypes = [
            ctypes.POINTER(_DATA_BLOB), wintypes.LPCWSTR, ctypes.POINTER(_DATA_BLOB),
            wintypes.LPVOID, wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(_DATA_BLOB),
        ]
        crypt32.CryptProtectData.restype = wintypes.BOOL
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p
        ok = crypt32.CryptProtectData(
            ctypes.byref(source), "Oria Runtime", None, None, None,
            cls.CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(output),
        )
        _ = source_buffer
        if not ok:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            return ctypes.string_at(output.pbData, output.cbData)
        finally:
            kernel32.LocalFree(output.pbData)

    @classmethod
    def unprotect(cls, data: bytes) -> bytes:
        if os.name != "nt":
            raise OSError("Le stockage sécurisé Oria nécessite Windows.")
        source, source_buffer = cls._blob(data)
        output = _DATA_BLOB()
        crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        crypt32.CryptUnprotectData.argtypes = [
            ctypes.POINTER(_DATA_BLOB), ctypes.POINTER(wintypes.LPWSTR),
            ctypes.POINTER(_DATA_BLOB), wintypes.LPVOID, wintypes.LPVOID,
            wintypes.DWORD, ctypes.POINTER(_DATA_BLOB),
        ]
        crypt32.CryptUnprotectData.restype = wintypes.BOOL
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p
        ok = crypt32.CryptUnprotectData(
            ctypes.byref(source), None, None, None, None,
            cls.CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(output),
        )
        _ = source_buffer
        if not ok:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            return ctypes.string_at(output.pbData, output.cbData)
        finally:
            kernel32.LocalFree(output.pbData)


class SecretFile:
    def __init__(self, path: str | Path, protector=WindowsDPAPI):
        self.path = Path(path)
        self.protector = protector

    def write(self, secret: bytes) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        protected = self.protector.protect(secret)
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        temporary.write_bytes(protected)
        os.replace(temporary, self.path)

    def read(self) -> bytes:
        return self.protector.unprotect(self.path.read_bytes())

    def exists(self) -> bool:
        return self.path.is_file()
