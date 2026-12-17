# DueDilly persistence integration

Task 7.10 closes the PostgreSQL implementation milestone at the implemented MVP scope. The public workflow uses the existing storage, ingestion, extraction, validation and retrieval services. Task 7.9 is already complete after its authorized consolidated live verification. There is no integration blocker within the verified workflow. Captures and receipts are explicit stage boundaries so callers can reuse prior work and choose inputs and materialization independently.

## Public workflow

Use a configured local NTFS `DocumentStorage`, a fresh-session factory from `create_session_factory()`, an authorized source stream, and an explicitly selected internal company ID where association is requested. Use credential-safe locators and configuration. The application caller owns authorization and the choice of source reports.

| Stage | Public calls and required inputs | Result and next stage |
|---|---|---|
| Register and associate | `document_lifecycle.upload_document()` takes the source stream, intended company ID, relationship and display name. Use `document_registration.register_document()` for a document without an association, or `company_documents.associate_document()` to add a link to an existing verified document. | `UploadResult` carries the registration and association receipts. The registered document has its internal ID and managed digest, length, backend and key. The link identifies catalog membership and carries no financial authority. |
| Capture and persist ingestion | `ingestion_runs.capture_ingestion(document_id, ...)` takes the exact registered document ID, new ingestion UUID, source locator, pipeline/extractor builds, payload version and explicit configuration. Persist that same object with `persist_ingestion()`. | `CapturedIngestion` has the retry identity and exposes the protected result through `managed_result`. `PersistedIngestion` has the run ID and source maps. Use `get_ingestion_by_id()` or `get_ingestion_by_key()` for sealed persisted evidence. |
| Capture and persist extraction | `financial_graph.capture_extraction(ingestion_capture.managed_result.ingestion, sealed_ingestion)` takes the exact captured input and sealed ingestion graph. Pass its typed result and a `FinancialExtractionRequest` with independent UUID, exact ingestion run ID, locator, build, taxonomy identity and configuration to `persist_extraction()`. | Retain the typed `FinancialPipelineResult` and `PersistedFinancialExtraction` together. The receipt has the extraction ID, parent run ID, exact draft-cell map and request and snapshot fingerprints. `retrieve_extraction()` provides detached stored evidence by ID or UUID. |
| Choose and capture validation | Build a `ValidationRequest` with an independent validation UUID and ordered `ValidationSubmission` entries containing the exact committed extraction IDs, locators and dispositions. Call `capture_validation(request, typed_results, evidence=...)` with matching typed extraction results in submission order. | `ValidationCapture` preserves decisions, configuration, policy and evidence. Use separate captures and identities for runtime and benchmark-assisted validation. A company association does not select the validation inputs. |
| Materialize and persist | Attach explicit `MaterializationIntent` values to the capture using `dataclasses.replace()`. Each intent specifies input ordinal, cell ID, expected head ID and whether a changed interpretation may append. Supply method, actor and reason when requesting materialization. Call `persist_financial_graph()`. | A sealed `FinancialGraph` carries the validation identity, ordered inputs, findings, producers, participants and exact materialized record references. An empty intent list persists the complete validation evidence with no new financial record versions. |
| Retrieve | Use `financial_queries` for current records, exact versions and history, and `financial_evidence` for source citations, producing validation evidence and findings. | Detached read results retain exact IDs and review limitations. See the Task 8 contract below. |

For validation, reuse the typed result already captured for each selected committed extraction. The detached database extraction row is a stored representation and does not reconstruct the typed pipeline result. Native captures are process-local. A durable worker queue or restartable typed capture import remains outside the MVP.

## Transactions, failure and recovery

The managed file is published and verified before the document metadata transaction. The association commits separately. If linking fails after registration, `UploadAssociationError` carries the registration receipt. Use `reconcile_upload()` to compare the exact link intent and managed bytes. If publication survives a metadata failure, retain the file and reconcile by content digest and immutable metadata before retrying. File and database updates are independent.

Protected ingestion capture and financial assembly and validation run outside the write transactions. Each ingestion write commits the complete sealed source graph. Financial extraction commits its immutable snapshot separately. The financial graph transaction commits the validation run, inputs, results, explicitly requested record versions, participant relationships and graph seal together. Previously committed receipts remain usable after a later-stage failure.

Check processing status as well as persistence disposition. Failed ingestion can be retained as failed evidence without a managed result. Stop extraction for that input if `managed_result` is absent. Partial evidence, exclusions and unresolved findings remain available as recorded. Validation can preserve unavailable submissions and partial results. Materialize only observations with exact producing interpretations and an explicit intent. All record versions remain `needs_review`.

| Recovery point | Resume behavior |
|---|---|
| Document or association | Reconcile in a fresh session by managed identity and exact link intent. Resume association or ingestion from the confirmed receipt. |
| Ingestion | After `IngestionCommitUncertain`, use `reconcile_ingestion(identity)`. If retrying, resubmit the original capture. Re-running extraction from the PDF produces a different ingestion capture. |
| Financial extraction | Inspect `retrieve_extraction()` by UUID. If retrying, resubmit the original request and typed result. The UUID claim compares the immutable request and captured snapshot. |
| Integrated validation and materialization | After `FinancialCommitUncertain`, use `reconcile_financial_graph(identity)` in a fresh session. An exact retry returns the original materialization mapping, including historical IDs even after newer versions exist. |

Conflicting UUID reuse fails. Intentional reruns use new UUIDs. A changed financial interpretation also needs explicit append permission and the actual expected predecessor. A missing receipt after an uncertain outcome describes the fresh read at that moment. It does not settle whether the original commit reached the server.

## Task 8 analytical input contract

1. Use `query_financial_records()` with explicit source and compatible financial-dimension filters. Its current-head selection precedes mutable filters. Follow the returned cursor for bounded reads. Pin records with `get_financial_record(record_id)` when reproducing an analysis. Use `query_financial_history(cell_id)` for explicit historical reads and `get_current_financial_record(cell_id)` when the current head is the intended input.
2. Carry the exact record, source-cell, ingestion, extraction and producer identities. Preserve canonical account, reported and normalized Decimal amounts, reported scale, period and fiscal status, metric kind, currency, units, reporting entity and scope, readiness blockers and use restrictions. Keep draft analytical inputs visibly in review.
3. Use `get_financial_source(record_id)` for the original document digest and exact citation. Use `get_validation_producer(record_id)` for the pinned producer and its evidence. Query comparative and reconciliation findings with `query_validation_findings()` scoped to the appropriate validation run and source context. A shared-cell match is evidence about that source. An exact record match requires a stored record participant ID. Draft relationships retain null record IDs.
4. Preserve comparative discrepancies, incomplete periods and missing amounts. Scope, currency, units, period and metric compatibility must be explicit before combining observations. Company association, normalization and benchmark annotations confer no approval or authority to select a report.

[Financial queries and evidence](financial_queries.md)

## Task 7 completion and verification matrix

All ten PostgreSQL subtasks are complete at their implemented MVP scopes.

| Task | Implemented boundary and automated coverage | Recorded live evidence |
|---|---|---|
| 7.1 | Local PostgreSQL setup and connection configuration. Setup and configuration checks. | PostgreSQL 18.7, local SCRAM and development/test authentication after restart. [Setup](database_setup.md) |
| 7.2 | SQLAlchemy engine, session and transaction helpers. `test_database.py` covers lifecycle and rollback. | Helpers used in the authorized isolated rollback and committed runs. [Database design](database_design.md) |
| 7.3 | Final 18-table schema and ORM verification. Metadata, dependency ordering and PostgreSQL DDL compilation tests. | Catalog parity confirmed by Task 7.4. [ORM verification](database_orm_verification.md) |
| 7.4 | Alembic revisions 001–003, admission and integrity harness. Migration and integrity tests. | Seven migration stages, 23 explicit indexes, both producer FKs, 45 valid fixtures and 59 rejections. [Migrations](database_migrations.md) |
| 7.5 | Managed content, registration, links, upload and recovery. Storage, registration and lifecycle tests. | Rollback-only storage and lifecycle verification plus independent committed contention for document registration. [Storage verification](managed_storage_verification.md) |
| 7.6 | Protected ingestion and complete sealed source evidence. Ingestion persistence and verifier tests. | Synthetic and Mold-Tek round trips, exact source-cell mappings, replay and late rollback. [Ingestion verification](ingestion_verification.md) |
| 7.7 | Immutable extraction, validation, versioning and complete graph persistence. Financial persistence, validation and graph tests. | Synthetic historical replay, append and late rollback. Mold-Tek runtime and benchmark reused the same 404 initial versions. [Financial verification](financial_verification.md) |
| 7.8 | Transaction, idempotency and versioning audit. Configuration fingerprint collision regressions. | Consolidated existing evidence from rollback-only and committed modes. [Transaction audit](transaction_idempotency_audit.md) |
| 7.9 | Current and historical queries, exact evidence and index assessment. Query, evidence and verifier tests. | 404 current records and exact citations and producers, findings for both modes and ten representative cached query plans. [Query verification](financial_query_verification.md) |
| 7.10 | Public workflow, stage recovery and Task 8 contract consolidated here. | Reuses the earlier live stages and fixtures. No new implementation boundary or additional live run is needed for closure. |

The recorded Mold-Tek evidence covers two annual reports, 400 pages, eight statements, 20 blocks and 1,490 ingestion cells. It includes 404 eligible slots, 614 ineligible slots and 472 label or note cells. The financial runs verified 404 drafts with zero assembly failures, 404 normalized observations, 385 verified periods and 19 incomplete periods. Each validation mode yielded 875 findings and 1,779 draft participant relationships. Combined, that is 1,750 findings and 3,558 relationships. Each mode preserved four comparative discrepancies, two potential reclassifications and 60 reconciliation findings. Live retrieval verified 404 version-1 records, exact citations and original producers, with zero approved observations. All rollback-only fixture rows were removed and retained files were verified. These counts describe verification evidence rather than a populated analytical database.

The final recorded offline suite is 898 passed and two skipped, with SQLAlchemy warnings treated as errors and `pip check` passed. Task 7.10 changes documentation only.

## Remaining limitations

Reviewed company binding, authorized financial approval, historical import and evaluation of exact historical financial record versions remain deferred. Independent committed ingestion and financial contention and network-level commit acknowledgement loss remain unverified. Current pagination has no cross-page snapshot guarantee under concurrent mutation. Cached plans at fixture size do not establish production performance. Production storage, coordinated backups, power-loss durability and append-only database permissions require deployment work. Task 8 can consume the explicit analytical read contract above when it begins.
