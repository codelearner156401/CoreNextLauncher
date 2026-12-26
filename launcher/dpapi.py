"""Windows DPAPI helpers shared by the account and secret stores.

Data protected here can only be decrypted by the same Windows user on the same
machine. On Linux/macOS these helpers are a transparent pass-through; callers
store the files with 0600 permissions and mark dpapi=false rather than
pretending Windows encryption exists there.
"""

from __future__ import annotations

import ctypes
import os

if os.name == "nt":
    from ctypes import wintypes


    class _DataBlob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]
else:  # no Win32 types or ctypes.windll on Linux/macOS
    _DataBlob = None


def _dpapi(data: bytes, protect: bool) -> bytes:
    if os.name != "nt":
        return data
    buffer = ctypes.create_string_buffer(data)
    source = _DataBlob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    target = _DataBlob()
    function = (
        ctypes.windll.crypt32.CryptProtectData
        if protect
        else ctypes.windll.crypt32.CryptUnprotectData
    )
    if not function(ctypes.byref(source), None, None, None, None, 0, ctypes.byref(target)):
        raise OSError(ctypes.GetLastError(), "Windows DPAPI 调用失败")
    try:
        return ctypes.string_at(target.pbData, target.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(target.pbData)


def protect(data: bytes) -> bytes:
    return _dpapi(data, True)


def unprotect(data: bytes) -> bytes:
    return _dpapi(data, False)
