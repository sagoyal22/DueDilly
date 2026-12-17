"""Identify and verify document bytes without managing their storage."""

import hashlib
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import BinaryIO


DEFAULT_CHUNK_SIZE = 1024 * 1024
MAX_CHUNK_SIZE = 8 * DEFAULT_CHUNK_SIZE
_MAX_BYTE_LENGTH = (1 << 63) - 1  # PostgreSQL bigint
_DIGEST = re.compile(r"[0-9a-f]{64}")
_KEY = re.compile(r"sha256/([0-9a-f]{2})/([0-9a-f]{2})/([0-9a-f]{64})\.pdf")


class DocumentIdentityError(ValueError):
    """The digest or length is outside the document identity contract."""


class StorageKeyError(ValueError):
    """The key is outside the canonical managed document namespace."""


class SourceMissingError(FileNotFoundError):
    """The source could not be found."""


class SourceInaccessibleError(OSError):
    """The source could not be opened for binary reading."""


class SourceReadError(OSError):
    """A binary source did not read successfully to EOF."""


class ContentMismatchError(DocumentIdentityError):
    """The content differs in digest, length, or both."""

    def __init__(self, *, digest_mismatch: bool, length_mismatch: bool) -> None:
        self.digest_mismatch = digest_mismatch
        self.length_mismatch = length_mismatch
        fields = []
        if digest_mismatch:
            fields.append("SHA-256 digest")
        if length_mismatch:
            fields.append("byte length")
        super().__init__(f"Content does not match the expected {' and '.join(fields)}.")


def _validate_digest(sha256_hex: str) -> None:
    if not isinstance(sha256_hex, str) or _DIGEST.fullmatch(sha256_hex) is None:
        raise DocumentIdentityError("SHA-256 must be 64 lowercase hexadecimal characters.")


@dataclass(frozen=True, slots=True)
class ContentIdentity:
    """Canonical SHA-256 and positive byte length, independent of provenance."""

    sha256_hex: str
    byte_length: int

    def __post_init__(self) -> None:
        _validate_digest(self.sha256_hex)
        if type(self.byte_length) is not int or not 1 <= self.byte_length <= _MAX_BYTE_LENGTH:
            raise DocumentIdentityError("Document byte length must be a positive PostgreSQL bigint.")

    @classmethod
    def from_digest(cls, digest: bytes, byte_length: int) -> "ContentIdentity":
        """Construct an identity from a PostgreSQL BYTEA digest."""
        if not isinstance(digest, bytes) or len(digest) != 32:
            raise DocumentIdentityError("Raw SHA-256 must contain exactly 32 bytes.")
        return cls(digest.hex(), byte_length)

    @property
    def digest(self) -> bytes:
        """Return the 32-byte digest suitable for PostgreSQL BYTEA."""
        return bytes.fromhex(self.sha256_hex)


def hash_stream(stream: BinaryIO, *, chunk_size: int = DEFAULT_CHUNK_SIZE) -> tuple[str, int]:
    """Hash from the current position through EOF. Never seek or close the stream.

    Generic byte hashing accepts empty streams. Use compute_identity for the
    positive length required for documents.
    """
    return _hash_stream(stream, chunk_size=chunk_size)


def _hash_stream(
    stream: BinaryIO, *, chunk_size: int, write_chunk: Callable[[bytes], None] | None = None,
) -> tuple[str, int]:
    """Optionally write each chunk before including it in the identity."""
    if type(chunk_size) is not int or not 1 <= chunk_size <= MAX_CHUNK_SIZE:
        raise ValueError("Chunk size must be a positive integer no larger than 8 MiB.")
    read = getattr(stream, "read", None)
    if not callable(read):
        raise TypeError("A readable binary stream is required.")

    digest = hashlib.sha256()
    length = 0
    while True:
        try:
            chunk = read(chunk_size)
        except Exception:
            raise SourceReadError("Could not read the binary source.") from None
        if not isinstance(chunk, bytes):
            raise TypeError("The binary stream must return bytes from read().")
        if len(chunk) > chunk_size:
            raise SourceReadError("The binary stream returned more than the requested chunk.")
        if not chunk:
            return digest.hexdigest(), length
        if write_chunk is not None:
            write_chunk(chunk)
        digest.update(chunk)
        length += len(chunk)


def compute_identity(stream: BinaryIO, *, chunk_size: int = DEFAULT_CHUNK_SIZE) -> ContentIdentity:
    """Identify a nonempty document stream without interpreting its format."""
    return ContentIdentity(*hash_stream(stream, chunk_size=chunk_size))


def verify_content(
    stream: BinaryIO, expected: ContentIdentity, *, chunk_size: int = DEFAULT_CHUNK_SIZE,
) -> ContentIdentity:
    """Read through EOF and return the expected identity only on an exact match."""
    if not isinstance(expected, ContentIdentity):
        raise TypeError("An expected ContentIdentity is required.")
    sha256_hex, length = hash_stream(stream, chunk_size=chunk_size)
    digest_mismatch = sha256_hex != expected.sha256_hex
    length_mismatch = length != expected.byte_length
    if digest_mismatch or length_mismatch:
        raise ContentMismatchError(digest_mismatch=digest_mismatch, length_mismatch=length_mismatch)
    return expected


def _open_source(path: str | os.PathLike[str]) -> BinaryIO:
    path_text = os.fspath(path)
    if not isinstance(path_text, str):
        raise TypeError("A string or string-valued path is required.")
    if not path_text or "\x00" in path_text:
        raise ValueError("A nonempty source path without NUL characters is required.")
    try:
        return open(path_text, "rb")
    except FileNotFoundError:
        raise SourceMissingError("The binary source was not found.") from None
    except OSError:
        raise SourceInaccessibleError("Could not open the source for binary reading.") from None


def compute_file_identity(path: str | os.PathLike[str], *, chunk_size: int = DEFAULT_CHUNK_SIZE) -> ContentIdentity:
    """Open a file at its beginning, identify its bytes, and close the handle."""
    with _open_source(path) as stream:
        return compute_identity(stream, chunk_size=chunk_size)


def verify_file(
    path: str | os.PathLike[str], expected: ContentIdentity, *, chunk_size: int = DEFAULT_CHUNK_SIZE,
) -> ContentIdentity:
    """Open a file at its beginning, verify its bytes, and close the handle."""
    with _open_source(path) as stream:
        return verify_content(stream, expected, chunk_size=chunk_size)


def storage_key(sha256_hex: str) -> str:
    """Derive a backend-independent key from the canonical digest."""
    _validate_digest(sha256_hex)
    return f"sha256/{sha256_hex[:2]}/{sha256_hex[2:4]}/{sha256_hex}.pdf"


def digest_from_storage_key(key: str) -> str:
    """Validate the canonical key lexically and return its digest."""
    match = _KEY.fullmatch(key) if isinstance(key, str) else None
    if match is None or key != storage_key(match[3]):
        raise StorageKeyError("Invalid canonical document storage key.")
    return match[3]
