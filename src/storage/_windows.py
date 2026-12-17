"""Windows filesystem and read-sharing primitives for the local adapter."""

import ctypes
from ctypes import wintypes
from functools import lru_cache
import os
from pathlib import Path
import stat
from typing import BinaryIO

from src.storage.base import UnsafeStoragePathError, UnsupportedStorageError
from src.storage.identity import SourceInaccessibleError, SourceMissingError


_DRIVE_FIXED = 3
_FILE_TYPE_DISK = 1
_GENERIC_READ = 0x80000000
_FILE_SHARE_READ = 1
_OPEN_EXISTING = 3
_OPEN_REPARSE_POINT = 0x00200000
_FILE_ATTRIBUTE_TAG_INFO = 9
_INVALID_HANDLE = ctypes.c_void_p(-1).value


class _AttributeTagInfo(ctypes.Structure):
    _fields_ = [("attributes", wintypes.DWORD), ("tag", wintypes.DWORD)]


@lru_cache(maxsize=1)
def _kernel():
    if os.name != "nt":
        raise UnsupportedStorageError("Local document storage requires Windows NTFS.")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    functions = {
        "GetVolumePathNameW": (wintypes.BOOL, wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD),
        "GetDriveTypeW": (wintypes.UINT, wintypes.LPCWSTR),
        "GetVolumeInformationW": (
            wintypes.BOOL, wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD,
            wintypes.LPDWORD, wintypes.LPDWORD, wintypes.LPDWORD, wintypes.LPWSTR, wintypes.DWORD,
        ),
        "CreateFileW": (
            wintypes.HANDLE, wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
            wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
        ),
        "GetFileType": (wintypes.DWORD, wintypes.HANDLE),
        "GetFileInformationByHandleEx": (
            wintypes.BOOL, wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD,
        ),
        "CloseHandle": (wintypes.BOOL, wintypes.HANDLE),
    }
    for name, (result, *arguments) in functions.items():
        function = getattr(kernel, name)
        function.restype = result
        function.argtypes = arguments
    return kernel


def require_local_ntfs(root: Path) -> None:
    kernel = _kernel()
    volume = ctypes.create_unicode_buffer(32768)
    filesystem = ctypes.create_unicode_buffer(32)
    if (
        not kernel.GetVolumePathNameW(str(root), volume, len(volume))
        or kernel.GetDriveTypeW(volume.value) != _DRIVE_FIXED
        or not kernel.GetVolumeInformationW(volume.value, None, 0, None, None, None, filesystem, len(filesystem))
        or filesystem.value != "NTFS"
    ):
        raise UnsupportedStorageError("The storage root must be on a fixed local NTFS volume.")


def open_guarded(path: Path) -> BinaryIO:
    """Open a regular disk file with sharing limited to other readers."""
    kernel = _kernel()
    import msvcrt

    handle = kernel.CreateFileW(
        str(path), _GENERIC_READ, _FILE_SHARE_READ, None, _OPEN_EXISTING, _OPEN_REPARSE_POINT, None,
    )
    if handle == _INVALID_HANDLE:
        if ctypes.get_last_error() in {2, 3}:  # File or path not found
            raise SourceMissingError("The managed source was not found.")
        raise SourceInaccessibleError("The managed source could not be opened with read protection.")

    try:
        attributes = _AttributeTagInfo()
        if not kernel.GetFileInformationByHandleEx(
            handle, _FILE_ATTRIBUTE_TAG_INFO, ctypes.byref(attributes), ctypes.sizeof(attributes),
        ):
            raise SourceInaccessibleError("The managed source's file attributes could not be verified.")
        if kernel.GetFileType(handle) != _FILE_TYPE_DISK or attributes.attributes & (
            stat.FILE_ATTRIBUTE_DIRECTORY | stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise UnsafeStoragePathError("The protected handle does not refer to a regular managed file.")
        try:
            descriptor = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
        except OSError:
            raise SourceInaccessibleError("The protected read handle could not be opened as a binary stream.") from None
        handle = None  # The CRT descriptor owns the Win32 handle now.
        try:
            return os.fdopen(descriptor, "rb")
        except OSError:
            os.close(descriptor)
            raise SourceInaccessibleError("The protected binary stream could not be opened.") from None
    finally:
        if handle is not None:
            kernel.CloseHandle(handle)
