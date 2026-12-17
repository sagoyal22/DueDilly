# Tasks 7.6.2–7.6.4 · Ingestion evidence persistence

`IngestionEvidenceRepository(session)` maps the run, pages, sets, statements, detections and table evidence inside a caller-owned PostgreSQL transaction. The complete-run service coordinates both writers and commits only after verifying the whole graph. Extraction and full file verification happen before opening the write transaction. [Protected managed ingestion](managed_ingestion.md) · [Database design](database_design.md)

## Interfaces

- `IngestionRequest` takes a caller-generated UUID, sanitized submitted locator, actual pipeline and extractor build IDs, payload schema version, JSON configuration, actual timezone-aware start and finish timestamps, and the submitted content identity when known. The caller supplies sanitized options and an explicit locator such as an opaque upload label or a credential-free URL without query or fragment. This native interface requires versions and timestamps. A legacy import with unavailable native inputs needs a separate contract.
- `identify_ingestion_request(request)` returns the versioned manifest and raw 32-byte SHA-256. It uses the compact sorted UTF-8 JSON envelope and encodes finite configuration floats with `float.hex()`. A `configuration_hex_types` entry records the paths and types of floats and identical hexadecimal literals when present. The request identity includes locator, submitted digest and length or the unavailable marker, configuration and build IDs. Invocation UUID, timing and generated result or row IDs are outside the fingerprint. Configuration represents explicit ingestion options only. The endpoint ingests an existing document independently of association writes. [Fingerprint compatibility](transaction_idempotency_audit.md#confirmed-fingerprint-correction)
- `insert_managed(managed, request)` rechecks the authoritative document row and compares the registered digest, canonical key, byte length, submitted identity and available locator with the verified managed result. It validates source ownership and then inserts the source graph. It takes the trusted typed result produced under protected access. It performs no file operations in the transaction.
- `insert_failed(failure, request)` takes a typed `ManagedIngestionError`. It records failure without an accepted document FK, PDF metadata, page count or child rows. It records a failed load and skipped downstream stages with unknown durations. It preserves the failure code and sanitized diagnostic. A known submitted identity in the request manifest remains separate from any accepted document evidence.

## Model mapping

| Table | Mapping and guarantees |
|---|---|
| `ingestion_runs` | Registered database ID, submitted locator, terminal status, request manifest and fingerprint, caller-provided build and configuration data, timestamps and schema version. Retains raw PDF metadata, page count, stage timings, warnings by originating level and safe structured errors. PostgreSQL supplies `recorded_at`. |
| `run_pages` | The new run ID, each original one-based page number, exact text and derived OCR requirement. Requires contiguous one-based coverage and includes blank pages. PDF-level metadata remains on the run. The page result exposes no separate geometry or metadata fields. |
| `statement_sets` | Run and ordinal, emitted set key, reported entity, scope, ambiguity and ordered scope evidence. Each evidence object retains its page, verbatim excerpt, kind, strength, scope, reported entity and period token. Evidence pages must exist in the run. The internal company FK is always null. |
| `statements` | Run and set IDs, emitted statement key, ordinal, type, scope, reported entity, pages, ordered continuation pairs and warnings. Continuations must connect adjacent source pages. Every source page must have an exact same-set, type and scope detection. |
| `statement_detections` | Run and set IDs, ordinal, original page, type, scope, heading, body excerpt, scope strings and ambiguity. Notes have a null statement FK. Unmatched primary detections may retain a null FK after partial extraction. An extracted statement can claim a detection only through a unique same-set, page, type and scope match. |

The period projection parses the detector's canonical ISO date when available. `period_end_raw` preserves the exact emitted token, which may already be normalized by the detector. Verbatim source wording remains in scope excerpts and detection headings. Unrecognized date tokens retain a null date. Detections have no standalone continuation columns. Their linked statement carries continuation pairs. Stage errors retain codes, types and page or block references where available. Raw parser exception messages can contain private paths and are replaced by safe stage descriptions.

A verified partial outcome preserves all available pages, sets, statements and detections, including warnings and unlinked detections. Statement-level warnings and originating warning counts are stored with the source rows. Block and row warning details, geometry and exclusions are written by the table method. Run metrics describe pipeline output. The caller must complete the graph before committing those metrics with the evidence.

## Generated identities and next steps

`IngestionIdentityMap` contains `run_id`, page references keyed by original page number, set IDs keyed by the emitted run-scoped key, `StatementRef` values keyed by `(source_set_key, source_statement_key)`, and detection IDs keyed by `(source_set_key, detection_ordinal)`. Each statement reference carries the run, set, statement and source page identities used to validate its table blocks. These mappings are transaction-local until the complete graph commits.

The repository flushes in dependency order and leaves rollback to the caller. The complete-run service composes both writers in one transaction. Financial and validation rows and reviewed company binding belong to separate workflows.

## Table evidence mapping

Use `insert_tables(managed, identities)` on the same repository with the original verified ingestion result and the identity map returned by `insert_managed()`. It checks the run's document and outcome and compares supplied page, set and statement identities against rows in that run. It validates the whole table source graph before adding rows. It then flushes blocks, rows and columns, and cells in dependency order.

| Table | Mapping |
|---|---|
| `table_blocks` | Run and statement IDs, original source page, extractor block key and one-based ordinal, method, applied rotation and rectangle. Header fragments, currency/unit evidence and raw words use ordered JSONB arrays of text and rectangles. Excluded lines carry the original text, rectangle and reason. Warnings preserve their order. Failed blocks keep their available evidence. |
| `table_rows` | Block ID, extractor row key and one-based ordinal, exact raw label, classification, rectangle, ordered label fragments, indentation, note reference and warnings. Repeated labels retain separate keys and rows. |
| `table_columns` | Block ID, extractor column key and one-based ordinal, role and paired raw period-header text and rectangle when supplied. Repeated header text stays distinct by source key. Dates and periods are left for later interpretation. |
| `table_cells` | Same-block row and column IDs, exact optional token and rectangle, original classification, optional eligibility, exclusion reasons and review indicators. Reported values, explicit zeros, dashes, empty slots, ambiguous slots and failed slots retain their classifications. All emitted slots are mapped, including label and note cells and ineligible values. Structural material remains in the extractor's designated evidence arrays. |

Rectangles stay in the extractor's unrotated MediaBox frame in PDF points. The mapper records the rotation and copies the coordinates. The source carries no independent transformation matrix, column ambiguity field, or cell-level note reference. Available ambiguity remains in status, warnings and review indicators, and note references remain on the row and in emitted note cells. Cell order is represented by each row's column ordinals. Raw evidence is mapped explicitly, with no parser paths or driver exceptions serialized into table rows.

`IngestionTableIdentityMap` carries the run ID and generated IDs. Blocks are keyed by `(set_key, statement_key, block_key)`. Rows and columns are keyed by `(block_key_tuple, local_source_key)`. Cells are keyed by the financial extractor's `CellIdentity`, including digest, set, statement, type, block, row, column and page. Task 7.7 can use that identity and the run ID to resolve the original cell. Generated IDs do not enter the request fingerprint. The repository leaves commit and rollback with the caller.

## Offline verification

The Task 7.6.2 suite finished with **769 passed and two skipped**. The offline tests use synthetic typed results and mocked sessions to check mappings, parent validation, flush boundaries, failed and partial outcomes, and credential-safe failure handling.

The Task 7.6.3 suite finished with **782 passed and two skipped**, with SQLAlchemy warnings treated as errors. The skips were opt-in PostgreSQL connectivity and unavailable Windows symbolic-link creation. `pip check` passed.

Task 7.6.4 finished with **787 passed and two skipped**. Complete-run tests use offline database doubles for the nine-table transaction, SQL conflict arbitration, retrieval, rollback and commit acknowledgement recovery. Task 7.6.5 added live rollback-only PostgreSQL evidence and closed the milestone with **800 passed and two skipped**, SQLAlchemy warnings treated as errors and `pip check` passing.

Both local Mold-Tek reports matched saved ingestion evidence after timings were excluded. The offline mapper accounted for every source identity and compared cell tokens, geometry, classifications, eligibility, exclusions and review indicators. Block, row and column raw evidence also matched.

| Report | Pages | Primary statements | Blocks | Value slots | Eligible | Ineligible | All cell slots |
|---|---:|---:|---:|---:|---:|---:|---:|
| FY 2023–24 | 198 | 4 | 10 | 567 | 205 | 362 | 811 |
| FY 2024–25 | 202 | 4 | 10 | 451 | 199 | 252 | 679 |
| **Total** | **400** | **8** | **20** | **1,018** | **404** | **614** | **1,490** |

The 1,490 slots include 472 label and note cells. Task 7.6.5 subsequently verified the same counts and exact source identities against the retrieved PostgreSQL graphs.

## Complete-run service and source protection

`src.database.ingestion_runs.capture_ingestion(document_id, …)` accepts an existing registered document ID, caller-generated persistence UUID, sanitized source locator, actual pipeline and extractor builds, payload schema version and caller-supplied JSON configuration. The trusted application caller owns authorization. The capture function invokes the protected ingestion entry point and records actual timezone-aware start and finish times. Present ingestion uses the existing parser options. Configuration records supplied ingestion context and participates in request identity.

Keep the returned `CapturedIngestion` for an exact retry. It is issued and recognized within the current process. The service checks its fingerprint again before use. Callers submit the document ID through the capture boundary. Publicly constructed managed result objects carry no authority to persist a run. Process-local issuance protects the application API boundary. It is not a sandbox for arbitrary code running inside the process, and a SHA-256 match establishes file identity rather than validating the correctness of extracted evidence.

`persist_ingestion(capture, storage=…, session_factory=…)` reopens verified managed access before beginning the write transaction and holds it through transaction finalization. The repository rechecks registered metadata in that transaction. Extraction and hashing occur outside the transaction. Replay uses the same checks. Source and table writers share one READ COMMITTED transaction. Before finalization the service reads all nine tables back, compares generated source maps and row counts with the captured graph, and seals the read-back evidence. A parent, child or late flush failure rolls back the whole attempt.

A verified partial result persists every available source row with its original outcome. A managed-source failure yields a failed-attempt row with a safe failure code and no accepted document or child evidence. If capture failed before it established accepted source identity, the request records the unavailable marker. Database errors abort the persistence attempt and produce no substitute failed-source record.

## UUID arbitration and fingerprints

- The existing fingerprint v1 is the canonical request digest. It includes locator, submitted identity or explicit unavailable marker, builds and configuration. Generated IDs and measurement values are excluded.
- The capture fingerprint v1 separately hashes the request digest, payload schema version, registered canonical key when available, actual UTC timestamps, and captured ingestion payload including stage measurements. It uses compact sorted UTF-8 JSON. It preserves array order and distinguishes absent configuration keys, null and empty values. Failure captures include the safe failure code. Replay means resubmitting the same capture, including its original timestamps and measurements. A fresh extraction is a new capture and takes a new UUID for an intentional run, even for identical PDF bytes.
- A versioned reserved entry at `ingestion_runs.configuration._due_dilly_ingestion_snapshot` records the capture digest and the graph seal. The caller's configuration fields remain alongside it. The seal covers persisted evidence and semantic parent keys in deterministic order, excluding generated database IDs, the UUID and PostgreSQL's recording timestamp. The request manifest and request fingerprint retain their existing meaning.

PostgreSQL arbitrates the UUID with `INSERT … ON CONFLICT (persistence_key) DO NOTHING RETURNING id`. The loser reads the winner in a subsequent READ COMMITTED statement. Matching request and capture fingerprints return the winner's generated IDs only after its graph seal verifies. A different capture raises `IngestionSnapshotConflict`. An absent or invalid seal, or a missing or inconsistent graph, raises `IngestionEvidenceIncomplete`. Previously committed runs are neither repaired nor updated on retry.

## Retrieval and commit uncertainty

Use `get_ingestion_by_id()` or `get_ingestion_by_key()` for complete typed stored evidence and both identity maps. The graph uses detached, data-only model instances. Follow the typed maps or returned collections for relations rather than ORM lazy loading. Children are loaded by table, scoped to one run, and ordered by source ordinals and parent order. Cells include every stored value, label and note slot. `list_document_ingestions()` returns a bounded list of detached run rows, newest first by recording time and run ID. It leaves graph loading to the specific lookups.

The stored representation preserves mapped evidence and schema gaps described above. It carries no original private parser path or invented historical fields. Lookup and reconciliation validate the stored database snapshot. Opening current PDF content requires a separate protected storage read.

`persist_ingestion()` returns a detached `PersistedIngestion` receipt with the run ID, `created` or `reused` disposition, retry identity and source and table maps. Finalization failure after obtaining a result raises `IngestionCommitUncertain` with the UUID and both fingerprints. A rollback attempt cannot determine whether a server commit took effect. Use `reconcile_ingestion(identity, session_factory=…)` in a fresh session after uncertain finalization or a lost response. It returns a matching sealed graph or absence, and rejects a conflicting identity. After a process restart, the retained retry identity supports reconciliation. A new extraction cannot recreate an earlier process-local capture with its original measurements. Database diagnostics stay behind the session boundary, and unrelated failures are not retried automatically.

## Task 7.6 live verification and handoff

All five Task 7.6 subtasks are complete at the implemented MVP scope. Both authorized PostgreSQL modes passed. Revision `003` and catalog parity held, all 18 application tables were empty after rollback, and retained managed PDFs were verified. The terminal eligibility-label correction was independent of the successful database assertions. Committed contention and network-level commit acknowledgement loss remain unverified. [Live results and output correction](ingestion_verification.md)

Task 7.7 can consume the sealed graph and its run-scoped `CellIdentity` mapping. Preserve immutable source rows while versioning financial interpretations and retaining validation lineage to exact operands and evidence. Reviewed company binding and financial approval remain separate authorized decisions. [Task 7.7 handoff](ingestion_verification.md#task-77-handoff)
