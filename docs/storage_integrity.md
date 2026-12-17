# Task 7.5.7 · Storage integrity and failure recovery

The integrity service compares registered identity with managed bytes on local Windows NTFS. It uses the existing canonical key parser and protected file access, which streams the full SHA-256 and counts bytes through EOF. Inspection preserves files, staging artifacts and database rows. Authenticity, issuer verification, reviewed company binding, financial interpretation, approval and report supersession require separate evidence and authority. [Storage design](document_storage_design.md) · [Document lifecycle](document_lifecycle.md)

## Interfaces and scope

- `inspect_document(document, storage=…)` takes a `PersistedDocument` from an existing lookup. It validates the reference and checks the current file. Its result reflects the supplied database reference. Obtain a fresh lookup when current metadata matters.
- `audit_storage(storage=…, session_factory=…, max_documents=10000, max_entries=50000)` inspects one configured root and one database. Use a fresh session factory and pair the root with the database segment that actually owns it. Operators manage the root, its ancestors and its ACLs. The root is the entire local storage namespace for the selected database.
- `IntegrityFinding` carries an outcome, inspection scope, recovery category and available identifiers. Canonical keys, digests and internal document IDs can appear in findings. Arbitrary filesystem names, submitted locators, absolute paths, credentials and raw driver errors are excluded. `StorageAudit` exposes findings, counts by outcome, `complete`, and any issues that prevented completion.

The audit enumerates the root, the canonical `sha256/<first pair>/<second pair>/` hierarchy and direct `.staging` entries. It reports unexpected entries at the boundary and does not descend into their directories. It rejects unsafe entries, including symlinks, junctions, other reparse points, and hard-linked files. A single bounded SQL SELECT reads document metadata, and the session closes before per-document file hashing. Configurable limits cap work at up to 100,000 rows and 500,000 entries. The audit hashes one file at a time. These limits bound entries and memory use. Total time still depends on file sizes and I/O.

The database statement and directory scan observe different points in time. A file without a matching row in that observation is a **potential orphan**. An upload may have published it before committing the row. The inventory verifies the canonical naming and filesystem type of such a candidate. Its bytes need separate verification during reconciliation. A known registered digest or local canonical locator blocks orphan classification even if the row has conflicting metadata. Quiesce uploads when a coordinated manifest is required.

A failed or truncated directory scan or database read yields an incomplete audit and suppresses cross-store conclusions. A registered file that cannot be read produces an access finding and suppresses healthy and orphan conclusions for that audit. No overall clean bill of health follows from an incomplete result. The filesystem scan relies on the configured private NTFS root and operator-protected ancestors. Privileged filesystem modification remains outside its protection.

## Outcomes and operator recovery

| Outcome | What it means and how to proceed |
|---|---|
| `healthy` | The registered reference and protected bytes matched in full during inspection. |
| `missing` | The configured root was accessible, and the registered file could not be found. Use a stable copy of the exact original. Check its full digest and length against the expected identity before resubmitting those same bytes through registration. After publication and verification, confirm reuse of the existing document ID. |
| `digest_mismatch`, `length_mismatch`, `digest_and_length_mismatch` | Verification established which dimensions differed. Preserve the existing bytes and use a separately authorized repair procedure. Normal registration refuses to overwrite the existing object. |
| `invalid_metadata` | The identity or canonical locator is invalid or disagrees with the digest. Stop and investigate the metadata and storage configuration. Preserve both sources of evidence. |
| `unsupported_backend` | The row refers to a backend outside local inspection. Use the appropriate configured verifier when one exists. |
| `unsafe_object`, `unexpected_path` | Inspect the affected namespace with appropriate operator access. Unexpected paths confer no document status. Preserve the contents. |
| `access_failure` or incomplete database or filesystem audit | Resolve the access or I/O problem, then inspect again. An unreadable object supplies no evidence of corruption. Incomplete evidence supplies no orphan conclusion. |
| `potential_orphan` | Recheck by digest and canonical locator in a fresh database session. Verify the exact bytes and consider active uploads. If registration is appropriate, use the existing registration service and PDF policy. A missing row supplies no proof of abandonment. |
| `staging_artifact` | Inspect the publication state with the operator. An in-progress upload and abandoned staging can both leave a visible artifact. |
| Uncertain commit | Use the existing document lookup and upload reconciliation in fresh sessions, then verify actual stored bytes and exact metadata and association intent. Preserve managed evidence. [Upload recovery](document_lifecycle.md#recovery-and-reconciliation) |

The service performs no registration, repair, overwrite, deletion, or background monitoring. Backup and restore must coordinate PostgreSQL with the complete managed store. Restore into isolation, then verify each referenced file and review unreferenced candidates before reopening writers. Deployment still needs backup schedules, retention, recovery targets and authorized repair procedures. Windows directory metadata durability after power loss remains unverified. Reviewed revision writes remain deferred. [Registration recovery](document_registration.md#duplicate-and-recovery-behavior) · [Known limitations](known_limitations.md)

## Verification scope

Offline tests use synthetic PDFs on temporary NTFS and mock database access. They exercise observation and preservation of healthy, missing, mismatched, unexpected, staging, hard-link and junction fixtures. They also exercise bounded scans, denied access and failed database results.

The full offline suite finished with **729 passed and two skipped**, with SQLAlchemy warnings treated as errors. The skips were opt-in PostgreSQL connectivity and unavailable Windows symbolic-link creation. `pip check` found no broken requirements.

The authorized Task 7.5.8 run passed on PostgreSQL 18.7 at port `55433`. It verified the actual PostgreSQL projection, inventory findings, absent-file recovery and preservation of the deliberate mismatch. All fixture rows rolled back, leaving revision `003` and all 18 empty application tables intact. The seven retained artifacts include verified PDFs, intentionally mismatched bytes and a staging artifact. Database and traversal failures, denied access, bounds, unsupported backends and unsafe objects remain covered by the offline suite. Independent commits and publication races remain outside the rollback-only evidence. [End-to-end verification](managed_storage_verification.md)
