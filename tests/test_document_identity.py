import hashlib
import traceback
from dataclasses import FrozenInstanceError
from io import BytesIO, StringIO

import pymupdf
import pytest

from src.ingestion.pdf_loader import load_pdf
from src.storage import identity


ABC_DIGEST = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
EMPTY_DIGEST = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
KEY = f"sha256/ba/78/{ABC_DIGEST}.pdf"


@pytest.mark.parametrize("chunk_size", [1, 7, identity.DEFAULT_CHUNK_SIZE, identity.MAX_CHUNK_SIZE])
def test_known_sha256_vector_is_chunk_size_independent(chunk_size):
    assert identity.compute_identity(BytesIO(b"abc"), chunk_size=chunk_size) == identity.ContentIdentity(
        ABC_DIGEST, 3,
    )


def test_generic_empty_hash_and_document_empty_rejection():
    assert identity.hash_stream(BytesIO()) == (EMPTY_DIGEST, 0)
    with pytest.raises(identity.DocumentIdentityError, match="positive"):
        identity.compute_identity(BytesIO())


def test_byte_identity_ignores_filename(tmp_path):
    original = tmp_path / "original.pdf"
    renamed = tmp_path / "renamed.pdf"
    original.write_bytes(b"abc")
    renamed.write_bytes(b"abc")
    before = identity.compute_file_identity(original)
    assert identity.compute_file_identity(str(renamed)) == before
    original.write_bytes(b"xyz")
    assert identity.compute_file_identity(original) != before


def test_identity_is_immutable_and_raw_digest_round_trips():
    raw = b"\x00\x01" + b"\xff" * 30
    value = identity.ContentIdentity.from_digest(raw, 1)
    assert value.digest == raw
    assert value.sha256_hex == "0001" + "ff" * 30
    with pytest.raises(FrozenInstanceError):
        value.byte_length = 2


@pytest.mark.parametrize("digest", [
    ABC_DIGEST.upper(), ABC_DIGEST[:-1], ABC_DIGEST + "0", "g" * 64, ABC_DIGEST + "\n", b"a" * 64, None,
])
def test_rejects_invalid_digest(digest):
    with pytest.raises(identity.DocumentIdentityError, match="lowercase hexadecimal"):
        identity.ContentIdentity(digest, 1)
    with pytest.raises(identity.DocumentIdentityError, match="lowercase hexadecimal"):
        identity.storage_key(digest)


@pytest.mark.parametrize("raw", [b"", bytes(31), bytes(33), bytearray(32), "a" * 32])
def test_rejects_invalid_raw_digest(raw):
    with pytest.raises(identity.DocumentIdentityError, match="32 bytes"):
        identity.ContentIdentity.from_digest(raw, 1)


@pytest.mark.parametrize("length", [True, 0, -1, 1.0, "3", None, 1 << 63])
def test_rejects_invalid_byte_length(length):
    with pytest.raises(identity.DocumentIdentityError, match="positive PostgreSQL bigint"):
        identity.ContentIdentity(ABC_DIGEST, length)


def test_key_round_trip():
    assert identity.storage_key(ABC_DIGEST) == KEY
    assert identity.digest_from_storage_key(KEY) == ABC_DIGEST
    assert identity.storage_key(identity.digest_from_storage_key(KEY)) == KEY


@pytest.mark.parametrize("key", [
    "/" + KEY, "C:" + KEY, "C:/" + KEY, "//host/share/" + KEY,
    r"\\host\share" + KEY, KEY.replace("/", "\\"), "../" + KEY,
    KEY.replace("/ba/", "/../"), KEY.replace("/ba/", "/00/"), KEY.replace("/78/", "/77/"),
    KEY.replace("/ba/", "//ba/"), KEY.replace("/ba/", "/ba/extra/"),
    KEY.replace("/ba/", "/%62a/"), KEY.replace(".pdf", ".PDF"), KEY + ":stream",
    KEY.replace(ABC_DIGEST, ABC_DIGEST.upper()), KEY.replace(ABC_DIGEST, "0" * 63),
    KEY + "\n", KEY.encode(), None,
])
def test_rejects_unsafe_or_noncanonical_keys(key):
    with pytest.raises(identity.StorageKeyError, match="canonical"):
        identity.digest_from_storage_key(key)


def test_bounded_binary_reads_through_short_reads():
    data = bytes(range(256)) * 12

    class ShortReads(BytesIO):
        def read(self, size):
            assert size == 17
            return super().read(3)

    stream = ShortReads(data)
    assert identity.hash_stream(stream, chunk_size=17) == (hashlib.sha256(data).hexdigest(), len(data))
    assert stream.tell() == len(data)
    assert not stream.closed


def test_stream_uses_current_position_and_stays_open_after_verification():
    expected = identity.ContentIdentity(ABC_DIGEST, 3)
    stream = BytesIO(b"prefixabc")
    stream.seek(6)
    assert identity.verify_content(stream, expected) is expected
    assert stream.tell() == 9
    assert not stream.closed


@pytest.mark.parametrize("size", [0, -1, True, 3.0, "3", identity.MAX_CHUNK_SIZE + 1])
def test_rejects_invalid_chunk_sizes_before_reading(size):
    stream = BytesIO(b"abc")
    with pytest.raises(ValueError, match="Chunk size"):
        identity.hash_stream(stream, chunk_size=size)
    assert stream.tell() == 0


@pytest.mark.parametrize("source", [None, b"abc", StringIO("abc")])
def test_rejects_nonbinary_streams(source):
    with pytest.raises(TypeError, match="binary"):
        identity.compute_identity(source)


@pytest.mark.parametrize(("content", "length", "digest_mismatch", "length_mismatch"), [
    (b"xyz", 3, True, False),
    (b"abc", 4, False, True),
    (b"abcd", 3, True, True),
    (b"", 3, True, True),
])
def test_verifier_reports_digest_and_length_issues_independently(content, length, digest_mismatch, length_mismatch):
    stream = BytesIO(content)
    with pytest.raises(identity.ContentMismatchError) as caught:
        identity.verify_content(stream, identity.ContentIdentity(ABC_DIGEST, length))
    assert caught.value.digest_mismatch is digest_mismatch
    assert caught.value.length_mismatch is length_mismatch
    assert not stream.closed


def test_verifier_rejects_invalid_expected_identity_before_reading():
    stream = BytesIO(b"abc")
    with pytest.raises(TypeError, match="expected ContentIdentity"):
        identity.verify_content(stream, ABC_DIGEST)
    assert stream.tell() == 0


def test_missing_or_inaccessible_source_uses_safe_diagnostics(tmp_path):
    expected = identity.ContentIdentity(ABC_DIGEST, 3)
    with pytest.raises(identity.SourceMissingError) as missing:
        identity.verify_file(tmp_path / "private-name.pdf", expected)
    assert "private-name" not in str(missing.value)
    with pytest.raises(identity.SourceInaccessibleError):
        identity.compute_file_identity(tmp_path)
    with pytest.raises(TypeError):
        identity.verify_file(b"private-name.pdf", expected)


def test_read_failure_redacted_and_handle_ownership(monkeypatch):
    class FailingStream(BytesIO):
        def read(self, size):
            if self.tell():
                raise OSError("private diagnostic")
            return super().read(size)

    caller_stream = FailingStream(b"abc")
    with pytest.raises(identity.SourceReadError) as failure:
        identity.compute_identity(caller_stream, chunk_size=1)
    assert "private diagnostic" not in "".join(traceback.format_exception(failure.value))
    assert not caller_stream.closed
    assert caller_stream.tell() == 1

    owned_stream = FailingStream(b"abc")
    monkeypatch.setattr(identity, "open", lambda path, mode: owned_stream, raising=False)
    with pytest.raises(identity.SourceReadError):
        identity.compute_file_identity("sample.pdf", chunk_size=1)
    assert owned_stream.closed


def test_file_helper_closes_handle_on_success(monkeypatch):
    stream = BytesIO(b"abc")
    monkeypatch.setattr(identity, "open", lambda path, mode: stream, raising=False)
    expected = identity.ContentIdentity(ABC_DIGEST, 3)
    assert identity.verify_file("sample.pdf", expected) is expected
    assert stream.closed


def test_identity_matches_the_unchanged_pdf_loader(tmp_path):
    path = tmp_path / "sample.pdf"
    with pymupdf.open() as report:
        report.new_page().insert_text((72, 72), "Synthetic PDF")
        report.save(path)
    actual = identity.compute_file_identity(path, chunk_size=13)
    assert actual.sha256_hex == load_pdf(path).file_id
    assert actual.byte_length == path.stat().st_size
