# Task 7.6.1 · Protected managed PDF ingestion

`ingest_managed_document(document, storage=…, session_factory=…, submitted_locator=…)` in `src.ingestion.managed` accepts an existing PostgreSQL document ID or a detached `PersistedDocument`. A short, read-only session retrieves the registered row. Any supplied reference must match that row exactly. The session closes before file verification and extraction. The caller supplies a configured local storage adapter and a fresh-session factory. The optional submitted locator is caller-sanitized provenance and is never opened.

## Protected source and resource lifetime

1. Check the registered digest and positive byte length, the supported local backend, and the canonical key's agreement with the digest.
2. Open one `storage.resolve(registered.managed)` context. The adapter verifies full SHA-256 and exact byte length under a Windows protected read handle.
3. Run the existing ingestion pipeline inside that context. The loader reads the managed path and closes its in-memory PyMuPDF document after extracting text. Check that its path and digest match the verified source before statement detection or geometry extraction.
4. The table extractor opens the same managed path in pdfplumber and PyMuPDF. Its context managers close both readers before extraction returns or propagates an error. The storage context releases the protective handle after the pipeline exits, including on failure.

The path-based loader and table extractor normally open the source separately. Mutable submitted bytes could change between these opens and attach geometry to the wrong document identity. A single protected managed read context holds the verified original stable across both opens. The existing NTFS sharing policy denies ordinary writes, replacement and deletion. Private root and ancestor ACLs remain operator responsibilities, and privileged changes remain outside this protection. The entry point uses no unmanaged temporary copy or submitted-path fallback. [Storage design](document_storage_design.md#ingestion-integration-and-compatibility)

## Results and failures

`ManagedIngestionResult` carries the authoritative registered identity, existing `IngestionResult`, and separate submitted locator. The registered ID is a database integer. The ingestion document ID is the original lowercase SHA-256. Both path fields in the detached ingestion result carry the relative storage key for display. In the managed serialization those fields use the canonical forward-slash key, and `managed_source` carries the backend, key, digest and byte length. Consumers that need file access should open a new protected context using the registered reference.

Failed metadata lookup, a stale reference, invalid metadata, missing or corrupt managed bytes, a loader identity mismatch, and a PDF loader failure raise `ManagedIngestionError` without returning registered ingestion evidence. A verified source with a downstream stage failure can return the usual partial result, preserving stage status, error code and exception type along with available text, detections, geometry and warnings. Managed diagnostics omit raw parser exception messages that may contain private paths. Page numbering, run-scoped statement-set keys, rotations, cell classification and eligibility use the existing pipeline behavior.

Existing callers continue using `ingest_document(path)` and its original path and error semantics. The managed entry point performs only the metadata read. Ingestion evidence persistence, company binding and financial approval remain separate work. [Database design](database_design.md)

Task 7.6.2 adds a caller-owned mapping for run, page and statement evidence from this detached result. Complete graph persistence and retry integration are later steps. [Ingestion persistence](ingestion_persistence.md)

## Offline verification

The full suite passed with **746 passed and two skipped**, with SQLAlchemy warnings treated as errors. The skips were opt-in PostgreSQL connectivity and unavailable Windows symbolic-link creation. `pip check` passed. Managed-ingestion tests use real synthetic NTFS fixtures and mocked database metadata. They verify parser open and close order, Windows sharing restrictions, exact evidence parity with path-based ingestion and cleanup on failure.

Both local Mold-Tek reports passed read-only path-based replay. Serialized ingestion evidence matched the saved JSON after excluding timings with the existing evaluation helper.

| Report | Pages | Primary statements | Table blocks | Classified value slots | Eligible | Ineligible |
|---|---:|---:|---:|---:|---:|---:|
| FY 2023–24 | 198 | 4 | 10 | 567 | 205 | 362 |
| FY 2024–25 | 202 | 4 | 10 | 451 | 199 | 252 |
| **Total** | **400** | **8** | **20** | **1,018** | **404** | **614** |
