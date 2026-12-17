# DueDilly PostgreSQL database design

**Final architecture · Tasks 7.3.2–7.4.** The 18 core tables have SQLAlchemy declarative mappings and three initial Alembic revisions. The data dictionary remains the schema contract. The ORM and migration tests compile PostgreSQL DDL offline. The isolated PostgreSQL 18.7 migration and live constraint checks passed. Persistence writers and production append-only permissions remain separate work. [Migration revisions](database_migrations.md)

Task 7.1 verified a localhost-only PostgreSQL 18.7 instance on port 5433 with SCRAM-SHA-256 authentication. The `duedilly_app` login owns both `duedilly_dev` and `duedilly_test` and has no superuser, database creation, or role creation privileges. Task 7.2 adds synchronous connection and transaction management with explicit development and test targets. Keep credentials in the ignored local environment file or the process environment. Separate database roles and migration ownership remain deployment work. [Local PostgreSQL setup](database_setup.md)

## Current inputs and storage boundaries

| Ingestion input | Permanent representation |
|---|---|
| `PDFDocument` | One content record with SHA-256, byte length, and a managed file locator. Original bytes live in local file storage during development and S3 in deployment. Each ingestion attempt preserves its input path or URI and observed PDF metadata. |
| `PDFPage` | Original one-based PDF position, extracted Unicode text, and OCR flag per run. Printed page labels, if available later, are separate from PDF positions. |
| `IngestionResult`, `StageResult`, `ProcessingMetrics`, `ProcessingError` | Overall status, versions and timestamps, stage timings and outcomes, metrics at their original granularity, and structured errors with optional page and block references. Partial runs keep the stages that returned evidence. |
| `FinancialStatementSet`, `ReportingScopeEvidence` | Set-level scope, reported entity, period end, ambiguity, and ordered supporting excerpts with their source pages, strength, kind, interpreted scope, and optional entity and date. |
| `StatementDetection`, `FinancialStatement` | Separate page detections and extracted statements. Retain matched heading, body, scope evidence, ambiguity, source pages, continuation links, and statement warnings. Notes detections can exist without an extracted statement. |
| `TableBlock`, `FinancialRow`, `FinancialColumn`, `FinancialCell` | Typed table, row, column, and cell identities. Preserve positions, method, rotation, raw text, note references, header fragments, unit and currency evidence, warnings, word rectangles, excluded lines, raw statuses, and eligibility reasons and indicators. |
| Future normalized observation | A versioned interpretation of one original value cell. Account, period, scope, currency, units, and approval may remain unresolved. |

The two saved ingestion outputs are the basis for this mapping. Each contains one statement set, four extracted primary statements, six primary statement pages, and ten blocks.

| Report | SHA-256 prefix | Loaded pages | All detections | Set scope | Eligible / withheld | Warning / error count |
|---|---|---:|---:|---|---:|---:|
| FY 2023–24 | `ba467f889c84` | 198 | 52 | `unknown` | 205 / 362 | 41 / 0 |
| FY 2024–25 | `b5eafe3bbbac` | 202 | 53 | `standalone` | 199 / 252 | 29 / 0 |

The 404 eligible values may enter normalization. Automated validation can assess readiness. Calculation certification requires future authorized review. The FY 2024–25 scope evidence on PDF p. 45 and the subsidiary-disclosure warning are stored independently.

## Schema and relationships

### ORM implementation

Import `src.database.models` to register the core mappings with `Base.metadata` from `src.database.base`. The `documents`, `ingestion`, `financial` and `validation` modules follow the domain boundaries below. ORM relationships provide read-only traversal. The underlying columns and PostgreSQL foreign keys define write identity. The model package has no settings or engine dependency. Review and external-identity mappings remain deferred.

The metadata uses named `CHECK`, foreign-key, unique and primary-key constraints and named indexes. PostgreSQL expressions enforce rectangle bounds, array shape, finite dates/numbers and JSON container types inline. No SQL helper function must be installed. Optional JSONB columns bind Python `None` as SQL NULL. Explicit JSON null remains distinct and fails an object/array shape check at the top level; nested JSON nulls remain available. Defaults are server-side, and payloads have no shared Python containers.

The two named financial-record producer FKs use `use_alter=True` for late DDL creation; their data constraints remain nondeferrable. Migration group 3 installs both before the controlled writer may materialize versions. The metadata encodes the core `needs_review` status gate and the same-cell and same-batch keys. It does not enforce append-only privileges, consecutive head versions, transaction locking, accepted draft membership inside JSONB, or the exact-value match between operands and their batch interpretations. These remain migration/grant or persistence-service responsibilities.

Offline compilation verifies emitted DDL structure. Live PostgreSQL tests still need to exercise scoped uniqueness and references, deletion restrictions, JSON/array shapes, rectangle and special numeric/date cases, status guards and the ordering of table and constraint installation.

The 18 core tables preserve source evidence, extraction executions, validation executions and materialized financial versions. The deferred nineteenth table, `financial_review_events`, belongs to a later authorized review workflow. Issuer evidence stays inside validation snapshots until an independent registry has an approved lifecycle.

```mermaid
erDiagram
    COMPANIES ||--o{ COMPANY_DOCUMENTS : associates
    DOCUMENTS ||--o{ COMPANY_DOCUMENTS : appears_in
    COMPANY_DOCUMENTS o|--o{ COMPANY_DOCUMENTS : supersedes
    DOCUMENTS o|--o{ INGESTION_RUNS : supplies
    INGESTION_RUNS ||--o{ RUN_PAGES : captures
    INGESTION_RUNS ||--o{ STATEMENT_SETS : detects
    COMPANIES o|--o{ STATEMENT_SETS : optionally_binds
    STATEMENT_SETS ||--o{ STATEMENTS : groups
    STATEMENT_SETS ||--o{ STATEMENT_DETECTIONS : groups
    RUN_PAGES ||--o{ STATEMENT_DETECTIONS : locates
    STATEMENTS o|--o{ STATEMENT_DETECTIONS : materializes
    STATEMENTS ||--o{ TABLE_BLOCKS : contains
    RUN_PAGES ||--o{ TABLE_BLOCKS : locates
    TABLE_BLOCKS ||--o{ TABLE_ROWS : contains
    TABLE_BLOCKS ||--o{ TABLE_COLUMNS : defines
    TABLE_ROWS ||--o{ TABLE_CELLS : contains
    TABLE_COLUMNS ||--o{ TABLE_CELLS : positions
    INGESTION_RUNS o|--o{ FINANCIAL_EXTRACTION_RUNS : feeds
    FINANCIAL_EXTRACTION_RUNS ||--o{ FINANCIAL_RECORDS : originates
    TABLE_CELLS ||--o{ FINANCIAL_RECORDS : anchors
    COMPANIES o|--o{ FINANCIAL_RECORDS : identifies
    FINANCIAL_RECORDS o|--o| FINANCIAL_RECORDS : supersedes
    FINANCIAL_EXTRACTION_RUNS o|--o{ VALIDATION_RUN_INPUTS : supplies
    VALIDATION_RUNS ||--o{ VALIDATION_RUN_INPUTS : receives
    VALIDATION_RUNS ||--o{ VALIDATION_RESULTS : emits
    VALIDATION_RUN_INPUTS o|--o{ VALIDATION_RESULTS : anchors_source
    STATEMENT_SETS o|--o{ VALIDATION_RESULTS : anchors_entity
    TABLE_CELLS o|--o{ VALIDATION_RESULTS : anchors_observation
    COMPANIES o|--o{ VALIDATION_RESULTS : binds
    VALIDATION_RESULTS o|--o{ VALIDATION_RESULTS : groups_pairs
    VALIDATION_RESULTS ||--o{ FINANCIAL_RECORDS : produces
    VALIDATION_RESULTS ||--o{ VALIDATION_RESULT_RECORDS : owns
    VALIDATION_RESULTS ||--o{ VALIDATION_RESULT_RECORDS : supplies_batch_value
    VALIDATION_RUN_INPUTS ||--o{ VALIDATION_RESULT_RECORDS : scopes
    TABLE_CELLS ||--o{ VALIDATION_RESULT_RECORDS : anchors
    FINANCIAL_RECORDS o|--o{ VALIDATION_RESULT_RECORDS : optionally_pins
```

Deferred relationship diagram

```mermaid
erDiagram
    FINANCIAL_RECORDS ||--o| FINANCIAL_REVIEW_EVENTS : prior_version
    FINANCIAL_RECORDS ||--o| FINANCIAL_REVIEW_EVENTS : resulting_version
    VALIDATION_RESULTS ||--o{ FINANCIAL_REVIEW_EVENTS : supplies_assessment
```

### Data dictionary conventions

Columns are **NOT NULL unless marked `?`**. A standalone `id bigint` means `bigint GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY`. Aside from identity generation and expressly listed defaults, columns have no SQL default. Listed PKs and unique constraints supply their own indexes. Additional indexes are nonunique unless specified, with ascending keys unless marked `DESC`. Every FK uses `MATCH SIMPLE ON UPDATE RESTRICT ON DELETE RESTRICT NOT DEFERRABLE`. Every listed uniqueness rule treats nulls as distinct. No routine write path may delete rows, reuse IDs, or update historical rows. All tables are insert-only through the controlled writer, with the sole exception that a catalog maintainer may correct `companies.legal_name` without changing company ID or any historical reported name. Any privileged retention or recovery procedure is separate future work.

Shared CHECK notation below specifies predicates: nonblank means `btrim(value) <> ''` with the service rejecting whitespace-only values under Python rules; finite numeric or float excludes `NaN`, `Infinity` and `-Infinity`; finite dates use `isfinite`. A rectangle is `double precision[]` with exactly one dimension, lower bound 1, four finite nonnull elements, and `b[1] <= b[3] AND b[2] <= b[4]`. Nullable rectangles use an explicit null branch. Coordinates remain in PDF points in unrotated MediaBox space. A JSON object/array means `jsonb_typeof(value) = 'object'/'array'` as specified and excludes JSON null at that level. Nullable containers use SQL NULL for unavailable payloads. Array columns are ordered and contain no null entries; validate element semantics and nested JSON shapes in the writer. CHECKs validate the current row; explicit null guards are required for conditional predicates. [PostgreSQL constraints](https://www.postgresql.org/docs/18/ddl-constraints.html)

### 1. `companies`

- **Purpose and columns:** `id bigint`, `legal_name text`, `created_at timestamptz` defaulting to `now()`.
- **Keys and checks:** PK `id`; no FK or name uniqueness; require a nonblank name. Explicit catalog creation assigns an internal ID. Distinct companies can share a name. Verified linkage to an external entity requires independent evidence before using the ID for a reporting-company binding. [Company identity contract](company_document_associations.md#identity-and-authority)
- **Cardinality and indexes:** One company to many document links, resolved sets, and facts. Start with the PK. Add a name-search index when lookup needs justify it.
- **Example:** `C1`, `Mold-Tek Packaging Limited`.

### 2. `documents`

- **Purpose and columns:** `id bigint`, `content_sha256 bytea`, `byte_length bigint`, `storage_backend text`, `storage_key text`, `created_at timestamptz` defaulting to `now()`. A configured storage adapter resolves the relative key beneath its managed local root or private S3 bucket/prefix. Store neither an expiring URL nor an upload path as the managed key.
- **Keys and checks:** PK `id`; unique `content_sha256` and `(storage_backend,storage_key)`; no FK. Check 32 hash bytes, positive length, and `storage_backend IN ('local','s3')`. Use a canonical key such as `pdf/sha256/<first-two-hex>/<full-hex>.pdf` and validate it against the hash in the writer. The app exposes the hash as 64 lowercase hex characters. Byte length and hash are verified through the storage adapter before registration.
- **Cardinality and indexes:** One content record to many runs and company links. The unique hash supports concurrent deduplication. Store raw PDF metadata per run, since extraction libraries can interpret it differently.
- **Example:** `D25` with hash prefix `b5eafe3bbbac` would use backend `local` and key `pdf/sha256/b5/<full-hash>.pdf` in development. `D24` has prefix `ba467f889c84`. Full hashes come from the ingestion JSON.

### 3. `company_documents`

- **Purpose and columns:** `company_id bigint`, `document_id bigint`, `relationship text`, `display_name text`, `supersedes_document_id bigint?`, `linked_at timestamptz` defaulting to `now()`. One display label per company/PDF link. Input names and paths are retained per run.
- **Keys and checks:** PK `(company_id, document_id)`; FKs to `companies.id` and `documents.id`. Optional composite FK `(company_id, supersedes_document_id)` to this table's PK. Require `relationship IN ('issuer','related')`, nonblank display name and no self-revision. Check longer revision cycles in the service. No additional uniqueness.
- **Cardinality and indexes:** Many-to-many bridge. Company-first PK supports listing company documents. Index `(document_id, company_id)` for reverse lookup, and `(company_id,supersedes_document_id) WHERE supersedes_document_id IS NOT NULL` for revision lookup.
- **Example:** `(C1, D25, 'issuer', 'FY 2024–25 Annual Report', NULL)`. Both annual reports are separate filings. The example establishes no revision link.
- **Task 7.5.5 write boundary:** `issuer` records a caller designation and `related` records a link without that designation. Both roles leave authority and financial approval unresolved. The current service creates links with a null predecessor. It preserves existing links on exact replay and rejects incompatible role, display label or predecessor. [Association persistence](company_document_associations.md)

### 4. `ingestion_runs`

- **Purpose and columns:** `id bigint`, `persistence_key uuid`, `request_fingerprint bytea`, `fingerprint_version smallint` defaulting to 1, `request_manifest jsonb`, `document_id bigint?`, `source_locator text`, `started_at timestamptz?`, `finished_at timestamptz?`, `recorded_at timestamptz` defaulting to `now()`, `status text`, `pipeline_version text?`, `extractor_version text?`, `payload_schema_version integer`, `configuration jsonb`, `pdf_metadata jsonb?`, `page_count integer?`, `stages jsonb`, `metrics jsonb`, `errors jsonb`. Store raw metadata strings. The CLI's monotonic durations belong in stages/metrics and cannot reconstruct wall-clock timestamps.
- **Keys and checks:** PK `id`; unique `persistence_key`; FK `document_id → documents.id`. Apply the shared execution checks in the idempotency section. Require nonblank source locator; pipeline and extractor versions are nonblank if present and required by the service for native writes. The fingerprint is deliberately nonunique. Start and finish are both null for legacy snapshots or both present with `finished_at >= started_at`. Require positive schema version, object-shaped configuration and metrics, array-shaped stages and errors, and current terminal statuses `completed`, `completed_with_warnings`, `partial`, `failed`, `no_statements`. For `failed`, require null document, page count and PDF metadata. For every other status require nonnull document, positive page count and object-shaped PDF metadata. Reconstruct the upstream failed-load top-level page count as zero. The source locator remains available for failed loads. Redact credential-bearing locators.
- **Cardinality and indexes:** A document has many attempts. Index `(document_id, recorded_at DESC, id DESC)` for audit browsing. Persist stage outcomes and errors in arrays; their order and optional page number, block key, exception type and reason are retained. The service checks local references when the target exists.
- **Example:** `R25 → D25`, `completed_with_warnings`, page count 202, metrics containing 199 eligible values and 29 warnings. Existing JSON lacks build versions and absolute run timestamps. Store unknown build versions and timestamps as SQL NULL on legacy import. Never infer timestamps from a PDF creation date or filesystem metadata.

### 5. `run_pages`

- **Purpose and columns:** `run_id bigint`, `page_number integer`, `page_text text`, `needs_ocr boolean`.
- **Keys and checks:** PK `(run_id, page_number)`; FK to `ingestion_runs.id`; `page_number > 0`. The writer validates contiguous coverage against the run's `page_count` when the loader returned all pages. Empty text is valid.
- **Cardinality and indexes:** A run has zero or many pages. The PK supports direct citation and ordered page reads. Use run scope because different text extraction versions can return different page text for identical bytes.
- **Example:** `(R25, 149, <original extracted profit and loss page text>, false)`.

### 6. `statement_sets`

- **Purpose and columns:** `id bigint`, `run_id bigint`, `set_ordinal integer`, `source_set_key text`, `reporting_company_id bigint?`, `reported_entity text?`, `period_end date?`, `period_end_raw text?`, `scope text`, `scope_evidence jsonb`, `ambiguity text[]`.
- **Keys and checks:** PK `id`; FKs to run and optional verified company. Unique `(run_id,set_ordinal)`, `(run_id,source_set_key)` and `(run_id,id)`. Require a positive ordinal, nonblank source key, array-shaped evidence and scope in `standalone`, `consolidated`, `unknown`. The importer checks the key against the emitted ordinal convention and validates each evidence page in the same run. Check finite parsed date where present and require the raw end token if a date is projected. The core requires `reporting_company_id IS NULL` on source-set writes. Keep the original nullable FK reserved and use the validation observation binding for verified associations. Source rows never acquire later validation claims by mutation.
- **Cardinality and indexes:** One run to many sets and one set to many detections/statements. Add an index on `(reporting_company_id)` where present. Evidence is ordered JSONB since it is read as a set and rarely queried globally.
- **Example:** `S25` in `R25`, period end `2025-03-31`, `standalone`, `conflicting_subsidiary_disclosures`. Evidence includes PDF p. 45, kind `annual_report_disclosure`, strength `direct`, and the original excerpt. The older set contains `scope_not_stated`.

### 7. `statements`

- **Purpose and columns:** `id bigint`, `run_id bigint`, `set_id bigint`, `statement_ordinal integer`, `source_statement_key text`, `statement_type text`, `reporting_scope text`, `reported_entity text?`, `period_end date?`, `period_end_raw text?`, `source_pages integer[]`, `continuations jsonb`, `warnings text[]`. Extractor keys are source identifiers, while SQL IDs own the relations.
- **Keys and checks:** PK `id`; FK `(run_id,set_id) → statement_sets(run_id,id)`; unique `(run_id,statement_ordinal)`, `(run_id,id)`, `(run_id,set_id,id)`, `(set_id,source_statement_key)`. Require a positive ordinal, nonempty page array, known scope code, array-shaped continuations, and statement type in `balance_sheet`, `profit_and_loss`, `cash_flow`, `changes_in_equity`. Validate that all pages exist in the run and each continuation links actual adjacent source pages. Require a nonblank source key and positive page entries. Check finite parsed date where present and require the raw end token if a date is projected. Reject duplicate source keys within the owning set and check document hash through the run.
- **Cardinality and indexes:** A set has zero or many extracted statements. Index `(run_id,set_id,statement_type)` for browsing a set by type. Preserve source pages and continuations even if extraction failed on a page.
- **Example:** `P25 → S25`, `profit_and_loss`, `standalone`, `{149}`. The FY 2024–25 cash flow statement retains `{152,153}` and `[[152,153]]`.

### 8. `statement_detections`

- **Purpose and columns:** `id bigint`, `run_id bigint`, `set_id bigint`, `detection_ordinal integer`, `page_number integer`, `statement_id bigint?`, `statement_type text`, `scope text`, `heading text`, `body_evidence text`, `scope_evidence text[]`, `ambiguity text[]`.
- **Keys and checks:** PK `id`; unique `(set_id,detection_ordinal)`; FKs `(run_id,set_id) → statement_sets(run_id,id)`, `(run_id,page_number) → run_pages`, and optional `(run_id,set_id,statement_id) → statements(run_id,set_id,id)`. Require positive ordinal and a recognized scope/type. Notes require a null statement FK. Detections permit `notes` as well as the four extracted statement types. Set the optional statement FK only when an unambiguous mapping is supported by type, scope and source pages.
- **Cardinality and indexes:** Many detections can map to one statement or share a page. Index `(run_id,page_number)` and `(statement_id)` where the latter is present.
- **Example:** `R25 / S25 / p. 149`, heading `STATEMENT OF PROFIT AND LOSS FOR THE YEAR ENDED 31 MARCH, 2025`, with `statement_id=P25`. A notes detection can have no statement FK.

### 9. `table_blocks`

- **Purpose and columns:** `id bigint`, `run_id bigint`, `statement_id bigint`, `page_number integer`, `block_ordinal integer`, `source_block_key text`, `method text`, `rotation_applied smallint`, `bbox double precision[]?`, `header_fragments jsonb`, `currency_unit_evidence jsonb`, `raw_words jsonb`, `excluded_lines jsonb`, `warnings text[]`.
- **Keys and checks:** PK `id`; unique `(statement_id,block_ordinal)`, `(statement_id,source_block_key)`. Composite FKs `(run_id,statement_id) → statements(run_id,id)` and `(run_id,page_number) → run_pages`. Require positive ordinal, nonblank source block key, method `coordinates`, `ruled` or `failed`, rotation in 0/90/180/270, checked nullable rectangle, and JSONB arrays. Keep the method `failed` and raw evidence when the block has no usable table. Verify page membership in its statement.
- **Cardinality and indexes:** A statement and page can each have many blocks; index `(run_id,page_number)` for citation lookup. Words can currently repeat across blocks on the same page. Preserve the extraction output and measure this cost before factoring out shared evidence.
- **Example:** `B25 → P25`, p. 149, method `coordinates`, rotation `0`, warning `unresolved_currency_or_units`. Currency evidence preserves the backtick emitted where the PDF visually displays ₹.

### 10. `table_rows`

- **Purpose and columns:** `id bigint`, `block_id bigint`, `row_ordinal integer`, `source_row_key text`, `kind text`, `raw_text text`, `bbox double precision[]`, `label_fragments jsonb`, `indentation double precision?`, `note_reference text?`, `warnings text[]`.
- **Keys and checks:** PK `id`; FK `block_id → table_blocks.id`; unique `(block_id,row_ordinal)`, `(block_id,id)`, `(block_id,source_row_key)`. Require positive ordinal, nonblank source row key, finite indentation if supplied, valid rectangle, array-shaped label fragments and kind in `account`, `category`, `fragment`, `unresolved`. Note references are text so suffixes, decimals and typography survive. Keep source keys even across algorithm changes.
- **Cardinality and indexes:** A block has many rows. The ordinal index supports page-order reconstruction. No uniqueness on labels.
- **Example:** `ROW25` in `B25`, raw text `Revenue from operations 21 78,131.96 69,864.96`, note `21`, kind `account`.

### 11. `table_columns`

- **Purpose and columns:** `id bigint`, `block_id bigint`, `column_ordinal integer`, `source_column_key text`, `role text`, `period_header_text text?`, `period_header_bbox double precision[]?`. The header stores source evidence. Verified period dates belong to the derived fact.
- **Keys and checks:** PK `id`; FK to block; unique `(block_id,column_ordinal)`, `(block_id,source_column_key)`, `(block_id,id)`. Require positive ordinal, nonblank source column key, role in `label`, `note`, `value`, paired header text/rectangle, and valid rectangle if present.
- **Cardinality and indexes:** A block has many columns. The unique ordinal and source key indexes support reconstruction and import. A position like `value_1` is local to its block and cannot identify an equity category by itself.
- **Example:** `COL25` in `B25`, source key `value_1`, role `value`, header `31 March, 2025`.

### 12. `table_cells`

- **Purpose and columns:** `id bigint`, `block_id bigint`, `row_id bigint`, `column_id bigint`, `raw_text text?`, `bbox double precision[]?`, `status text`, `eligible boolean?`, `exclusion_reasons text[]`, `review_indicators text[]`. `eligible` is null for label/note cells without an eligibility decision.
- **Keys and checks:** PK `id`; unique `(row_id,column_id)`. FKs `(block_id,row_id) → table_rows(block_id,id)` and `(block_id,column_id) → table_columns(block_id,id)`. These enforce same-block identity without trusting application joins. Status in `reported`, `zero`, `dash`, `empty`, `ambiguous`, `failed`. Check a valid rectangle when present; require nonnull text and rectangle for reported/zero/dash; for empty allow SQL NULL or empty string and retain any supplied geometry. For ambiguous or failed retain independently optional token and bounds. If eligibility is absent, require empty exclusion/indicator arrays; if true, require a reported/zero status and no exclusion reasons. The writer verifies token and geometry provenance, column role, and the upstream eligibility decision, including absent eligibility where supplied. Preserve cell order by column ordinal and reject duplicates or invalid column references. Preserve rows with absent amounts and all ineligible cell evidence.
- **Cardinality and indexes:** A row and column can each contain many cells. Index `(block_id,column_id)`. Initial partial source review index `(block_id,id) WHERE eligible IS FALSE OR cardinality(review_indicators)>0`.
- **Example:** `CELL25`, `ROW25 × COL25`, raw `78,131.96`, reported, eligible true, indicator `unresolved_currency_or_units`, bbox approximately `[426.55,147.66,466.55,157.66]`. A printed dash remains a separate status.

### 13. `financial_records`

- **Purpose.** One explicitly materialized interpretation version for a source cell. Replays persist execution snapshots without changing this history.
- **Columns.** `id bigint`, `cell_id bigint`, `version_no integer`, `supersedes_id bigint?`, `extraction_run_id bigint`, `validation_run_id bigint`, `validation_input_ordinal integer`, `producing_result_no integer`, `reporting_company_id bigint?`, `original_account_label text?`, `account_code text?`, `mapping_status text`, `scope text`, `period_kind text?`, `period_start date?`, `period_end date?`, `fiscal_status text`, `column_context text?`, `instant_role text?`, `metric_kind text?`, `currency_code text?`, `currency_verified boolean DEFAULT false`, `reported_unit text?`, `unit_multiplier numeric?`, `reported_amount numeric?`, `reported_scale integer?`, `normalized_amount numeric?`, `normalized_unit text?`, `units_verified boolean DEFAULT false`, `normalization_convention_version text?`, `review_status text DEFAULT 'needs_review'`, `review_reasons text[]`, `interpretation jsonb`, `method_version text`, `actor_ref text`, `change_reason text`, `created_at timestamptz DEFAULT now()`.
- **Keys.** PK `id`; unique `(cell_id,version_no)`, `(cell_id,id)`, and `(supersedes_id)`. FKs `cell_id → table_cells.id`, `extraction_run_id → financial_extraction_runs.id`, `reporting_company_id → companies.id`, `(cell_id,supersedes_id) → financial_records(cell_id,id)`. Group 3 adds `(validation_run_id,validation_input_ordinal,extraction_run_id) → validation_run_inputs(validation_run_id,input_ordinal,extraction_run_id)` and `(validation_run_id,producing_result_no,validation_input_ordinal,cell_id) → validation_results(validation_run_id,result_no,input_ordinal,cell_id)`.
- **CHECKs.** Positive version, input and result ordinals. Version 1 has a null predecessor; higher versions require a nonnull predecessor different from `id`. Core review status is exactly `needs_review`. Method, actor and change reason are nonblank; interpretation is an object. Scope is `standalone`, `consolidated` or `unknown`. Mapping is `unmapped`, `mapped`, `ambiguous` or `unsupported`; mapped requires a nonblank account code. Fiscal status is `verified`, `unverified`, `partial`, `unresolved` or `conflicting`. Optional period kind is `instant` or `interval`. Instant requires null start. Nonnull dates are finite and ordered when both present. Nonnull column context is `current` or `comparative`; nonnull instant role is `as_of`, `opening_instant` or `closing_instant` and requires a nonnull instant period. Optional metric is `monetary`, `per_share`, `share_count`, `percentage` or `ratio`. Optional currency matches `^[A-Z]{3}$`; verified currency requires a code. Optional amounts and multiplier are finite, nonnull multiplier positive, nonnull scale nonnegative.
- **Indexes and cardinality.** Additional `(reporting_company_id,account_code,period_end DESC)`, `(extraction_run_id)`, and `(validation_run_id,producing_result_no)`. A cell has zero or many versions, each with at most one predecessor and successor. Each version cites one extraction and one producing observation result, and can link one verified internal company.
- **Writer.** Copy the actual enriched `ApprovalDecision.interpretation` from the production result, keeping the complete v1 observation including source references, original reported entity, category path, unresolved fields, ambiguities, reported origin and citation evidence. Derive fiscal status from `FiscalPeriodDecision` and require numeric, date, mapping and binding projections to agree with the evidence. Core writes never set approved or rejected status. The future status-only review version keeps the interpretation payload and producing references; the relational review state and event describe the human decision independently.

### 14. `financial_extraction_runs`

- **Columns.** `id bigint`, `persistence_key uuid`, `request_fingerprint bytea`, `fingerprint_version smallint DEFAULT 1`, `request_manifest jsonb`, `ingestion_run_id bigint?`, `source_locator text`, `status text`, `build_id text?`, `payload_schema_version integer`, `started_at timestamptz?`, `finished_at timestamptz?`, `recorded_at timestamptz DEFAULT now()`, `financial_stage jsonb`, `metrics jsonb`, `pipeline_errors jsonb`, `financial_snapshot jsonb?`.
- **Keys and indexes.** PK `id`; unique `persistence_key`; FK `ingestion_run_id → ingestion_runs.id`; additional `(ingestion_run_id,recorded_at DESC,id DESC)`. One ingestion has zero or many financial executions; an execution may have no ingest only for `ingestion_failed`.
- **CHECKs.** Shared execution checks; locator nonblank; build nonblank when supplied. Status is `completed`, `completed_with_warnings`, `no_statements`, `no_eligible_cells`, `partial`, `ingestion_failed` or `financial_extraction_failed`. Stage and metrics are objects, pipeline errors an array, snapshot null or object. Any snapshot requires an ingest. Completed, completed-with-warnings and no-eligible statuses require a snapshot; no-statements and ingestion-failed require null snapshots.
- **Purpose and writer.** Preserve original `FinancialPipelineResult` with its ingest embedded by reference. `financial_snapshot` holds the full v1 `RecordExtractionResult` object with ordered `records`, `exclusions`, `failures`, `summary` and `by_statement_type`. Each array entry is an adapter object with integer `cell_id` and `value` containing the original v1 object. Preserve the original financial stage, reuse flag, elapsed times and distinct assembly errors. When the upstream returns a snapshot, compare its counts and exhaustively reconcile disjoint record, exclusion and failure sets against the ingest's emitted value slots. Ingestion counts keys beginning with `value_`; assembly also recognizes a slot with a supplied eligibility decision. For native extracts require those emitted value positions to agree with the `value` column role and reconcile both populations. Preserve malformed legacy input for diagnosis without importing an inconsistent typed assembly or inventing new slots. A typed extraction failure may still include a snapshot with all eligible slots failed. Null snapshot means no typed extraction result. `(extraction_run_id,cell_id)` identifies one immutable draft only when the cell occurs exactly once in `records`. Validate document hash, run, set, statement, block, row, column, page, original token and bounds against source ancestry; never resolve an exclusion or failure as a draft.

### 15. `validation_runs`

- **Columns.** `id bigint`, `persistence_key uuid`, `request_fingerprint bytea`, `fingerprint_version smallint DEFAULT 1`, `request_manifest jsonb`, `status text`, `comparison_status text`, `build_id text?`, `payload_schema_version integer`, `policy_manifest jsonb`, `effective_evidence jsonb`, `started_at timestamptz?`, `finished_at timestamptz?`, `recorded_at timestamptz DEFAULT now()`, `stages jsonb`, `warnings jsonb`, `errors jsonb`, `metrics jsonb`.
- **Keys, indexes and cardinality.** PK `id`; unique `persistence_key`; no outgoing FK. Initial `(recorded_at DESC,id DESC)`. One independent execution has zero or many ordered inputs and zero or many results.
- **CHECKs and writer.** Shared execution checks; build nonblank when supplied; status in `completed`, `completed_with_unresolved`, `no_observations`, `partial`, `financial_extraction_failed`, `validation_failed`. Comparison status in `single_document`, `multi_document`, `not_evaluated`. Manifests, effective evidence and metrics are objects, and stages/warnings/errors arrays. Retain all typed output, including completed decisions from partial batches. Preserve stage skip reasons and metrics. Reconstruct comparative/reconciliation null versus evaluated empty from stage outcomes and preserve their distinct stage result arrays. Policy/evidence field contracts appear below.

### 16. `validation_run_inputs`

- **Columns.** `validation_run_id bigint`, `input_ordinal integer`, `extraction_run_id bigint?`, `source_locator text`, `disposition text`, `accepted_content_sha256 bytea?`, `diagnostics jsonb`.
- **Keys and indexes.** PK `(validation_run_id,input_ordinal)`; unique `(validation_run_id,input_ordinal,extraction_run_id)` and `(validation_run_id,accepted_content_sha256)`. FKs `validation_run_id → validation_runs.id`, `extraction_run_id → financial_extraction_runs.id`. Additional index `(extraction_run_id,validation_run_id)`. A batch has many submitted inputs; each may reference one extraction, and an extraction can join many batches.
- **CHECKs and writer.** Positive input ordinal, nonblank sanitized locator, diagnostics array. Disposition is `accepted`, `unavailable` or `integrity_rejected`. Accepted requires a real extraction FK and a nonnull 32-byte content digest. All other dispositions require null accepted digest; they may cite a real attempted extraction. Capture submission order, including errors with no `FinancialPipelineResult`. An accepted input passed the upstream source-integrity boundary and had typed ingestion and financial results, even if it assembled no observations. Verify that the digest matches the actual referenced ingestion document. When upstream rejects a duplicate-content batch at source integrity, retain its attempted inputs with integrity-rejected disposition and diagnostics. No result anchor or participant may use those inputs. The unique accepted digest prevents duplicate successful document contents even through different extraction IDs.

### 17. `validation_results`

- **Columns.** `validation_run_id bigint`, `result_no integer`, `family text`, `result_key text`, `input_ordinal integer?`, `cell_id bigint?`, `statement_set_id bigint?`, `reporting_company_id bigint?`, `parent_result_no integer?`, `outcome text?`, `rule_id text?`, `payload_version integer DEFAULT 1`, `payload jsonb`.
- **Keys and indexes.** PK `(validation_run_id,result_no)`; unique `(validation_run_id,family,result_key)` and `(validation_run_id,result_no,input_ordinal,cell_id)`. FKs `validation_run_id → validation_runs.id`, `(validation_run_id,input_ordinal) → validation_run_inputs(validation_run_id,input_ordinal)`, `cell_id → table_cells.id`, `statement_set_id → statement_sets.id`, `reporting_company_id → companies.id` and `(validation_run_id,parent_result_no) → validation_results(validation_run_id,result_no)`. Unique partial index `(validation_run_id,input_ordinal,cell_id) WHERE family = 'observation'`; additional `(validation_run_id,family,outcome,result_no)`, `(validation_run_id,parent_result_no,result_no)`, `(cell_id,validation_run_id)`. A batch has many findings, a group has many pairs, and a source anchor can recur across executions.
- **CHECKs.** Positive result and payload versions/ordinals, nonblank result key, payload object. Nonnull input ordinal positive. Only `observation` rows have cell ID and optional company ID; only `entity` rows have statement set ID. Exactly these two families require input ordinal and their corresponding anchor; all other families have null source-anchor columns. Exactly `comparative_pair` requires a parent result; require `0 < parent_result_no < result_no`. Exactly `reconciliation` requires nonblank rule ID; all other families have null rule ID. Outcome follows the table below, with explicit nonnull guards for families that require it.

| Family | Outcome | Payload and result key |
|---|---|---|
| `observation` | `withheld`, `approval_ready`, or SQL NULL if review unavailable | V1 `ObservationValidation`, including target, currency/units, fiscal decision, normalization trace, account context and optional readiness/checks/restrictions. Key `<input_ordinal>/<cell_id>`. Include a nullable adapter member `comparative_input` holding the exact per-target input sent to comparisons and reconciliation when those stages consume it. |
| `entity` | `verified`, `unresolved`, `conflicting` from entity status | Complete `EntityScopeDecision` including independent scope status, original/verified perimeter, names, identifier, affected targets and supporting/conflicting/contextual/excluded evidence. Key `<input_ordinal>/<statement_set_id>`. |
| `comparative_group` | SQL NULL | `CandidateGroup` with economic key and ordered members; reconstruct its pair list through parent FKs. Key is original finding ID. |
| `comparative_pair` | `repeated_source_reference`, `incompatible_reporting_context`, `ambiguous_economic_equivalence`, `cross_report_agreement`, `primary_supporting_agreement`, `equivalent_distinct_source`, `source_confirmed_restatement`, `source_confirmed_revision`, `cross_report_discrepancy`, `unresolved_discrepancy` | `Comparison` with both values, difference, comparability, rounding possibility and revision evidence. Key is original finding ID. |
| `comparative_withheld` | SQL NULL | `Comparability` with optional key/value and reasons. Key is one-based source array position in decimal. |
| `comparative_repeated_reference` | SQL NULL | Object with original target and count. Key is one-based source array position in decimal. |
| `reclassification` | SQL NULL | `ReclassificationCandidate` with group/pair IDs, targets, method and reasons. Key is original finding ID. |
| `reconciliation` | `exact`, `within_tolerance`, `discrepancy`, `missing`, `ambiguous`, `incompatible`, `unresolved_period`, `not_applicable`, `execution_error` | `ReconciliationResult` including ordered participants/inputs, period and statement context, rule, amounts, residuals, tolerance, unit, evidence and reasons. Key is original finding ID. |

- **Writer.** Allocate dense one-based result numbers in the family order above and in upstream array order, flattening pairs in group order. Verify source ancestry, accepted input ownership, parent group family, finding-key references and payload/projected-field equality. Preserve field-level evidence, exact decimal strings and source citations. Validate company binding independently before setting the optional observation FK. Require an existing internal company ID, validated entity identity, a matching corporate identifier and a reviewed external attestation with `basis = verified_external`, the exact observation target, the internal company ID as claim, and the corporate identifier in the excerpt. Verify authority and provenance in the persistence service; the raw `review.company_binding` field can carry an unsuccessful supplied binding, so its mere presence never sets the FK. Set the financial record company projection from the verified observation FK. Automated entity resolution produces evidence only. Preserve the source-derived finding IDs separately from benchmark labels and independent use restrictions.

### 18. `validation_result_records`

- **Columns.** `validation_run_id bigint`, `result_no integer`, `role text`, `ordinal integer`, `basis_result_no integer`, `input_ordinal integer`, `cell_id bigint`, `financial_record_id bigint?`.
- **Keys and indexes.** PK `(validation_run_id,result_no,role,ordinal)`. FKs `(validation_run_id,result_no) → validation_results(validation_run_id,result_no)`, `(validation_run_id,input_ordinal) → validation_run_inputs(validation_run_id,input_ordinal)`, `(validation_run_id,basis_result_no,input_ordinal,cell_id) → validation_results(validation_run_id,result_no,input_ordinal,cell_id)`, `cell_id → table_cells.id` and `(cell_id,financial_record_id) → financial_records(cell_id,id)`. Additional indexes `(validation_run_id,basis_result_no)`, `(validation_run_id,input_ordinal)`, `(financial_record_id) WHERE financial_record_id IS NOT NULL`. One finding has many participant slots; each slot identifies one observation result and input, one cell, and optionally one exact pre-existing record version.
- **CHECKs.** Positive result, basis, input and participant ordinals. Role in `evaluated`, `affected`, `member`, `left`, `right`, `referenced`, `participant`, `operand`, `reported`. Roles `evaluated`, `left`, `right`, `reported` require ordinal 1.
- **Writer.** Use the following family/role contract, with dense one-based ordinals per role in source order. An observation has one `evaluated` slot pointing to itself. Entity decisions use `affected`. Groups use `member`. Pairs have exactly one `left` and one `right`. Withheld and repeated references have one `referenced` slot each; reclassification uses `referenced` for all targets. Reconciliation uses `participant` for the full affected list, `operand` for selected terms, and `reported` for the final selected reported input when the ordered `SelectedInput` list exists. The final selected item is the reported outcome term in current code, including its coefficient of -1. Missing or ambiguous terms and unavailable equations keep their original reasons without manufactured inputs. Validate role/family/count and result target correspondence in the same transaction.
- **Exact values.** The composite basis FK pins the participant to its batch observation result. Resolve the input's extraction execution and verify the unique draft at `(extraction_run_id,cell_id)`, even when there is no materialized version. A supplied record ID must represent the version actually submitted and must have matching lineage and values; core v1 evaluates extraction drafts, so these version IDs remain null on its participant rows. Verify pair/member and equation inputs against the pinned batch-specific normalization, period, entity and presentation context. Store operator signs, exact amount, increment, tolerance, evidence and residuals in the finding JSON, retaining the original input order. Never substitute a current record head for a historical operand.

### Deferred 19. `financial_review_events`

- **Columns.** `id bigint`, `decision_key uuid`, `cell_id bigint`, `prior_record_id bigint`, `resulting_record_id bigint`, `validation_run_id bigint`, `validation_input_ordinal integer`, `assessment_result_no integer`, `actor_ref text`, `decided_at timestamptz DEFAULT now()`, `action text`, `reason text`, `policy_version text`, `evidence jsonb`.
- **Keys and indexes.** PK `id`; unique `decision_key`, `prior_record_id`, `resulting_record_id`. FKs `cell_id → table_cells.id`, `(cell_id,prior_record_id) → financial_records(cell_id,id)`, `(cell_id,resulting_record_id) → financial_records(cell_id,id)`, `(validation_run_id,assessment_result_no,validation_input_ordinal,cell_id) → validation_results(validation_run_id,result_no,input_ordinal,cell_id)`. Additional `(cell_id,decided_at DESC,id DESC)`. Each event has one prior and one resulting version of the same cell and a primary assessment. Each version can be the prior or result of at most one event in each role.
- **CHECKs.** Distinct prior/result IDs, positive assessment and input ordinals; nonblank actor, reason and policy version, evidence object, action in `approve`, `reject`, `revoke`. Store exact reviewed interpretation, authorization proof or its reference, and supporting finding/policy references in evidence.
- **Writer gate.** Enable only with an authenticated, authorized review path. Lock the cell and confirm the prior ID is still the head. Verify the observation assessment applies to that cell, matches the prior interpretation and remains current under the applicable policy and company binding. An approve action requires readiness and all required evidence including eligible reported/zero source, valid scope/window, verified applicable units/currency and authorized actor. Approve transitions `needs_review → approved`; reject transitions `needs_review → rejected`; revoke transitions `approved → needs_review` with the revocation reason. A rejected interpretation can re-enter review via an explicit changed promotion. Insert the successor before its event in one transaction; require predecessor and version increment to agree. Preserve intended-use restrictions independently and keep a revoked or rejected head visible in history. The deferred migration changes the core review CHECK to `needs_review`, `approved` or `rejected` and adds a guarded approved-state CHECK. For approved rows require mapped nonblank account and original label, nonnull company, known scope, verified fiscal status, instant end or complete interval, known metric, nonnull finite reported and normalized amounts and scale, verified units, nonblank normalized unit and convention, positive nonnull factor, and verified currency for monetary and per-share metrics. The migration introduces the controlled write role and certified read path together. Core deployments have neither approved writes nor a certified read interface.

## Query examples

Examples use SQLAlchemy bind parameters. Column aliases in these examples describe query results. They establish neither an API nor a source preference policy.

### Original source retrieval

```sql
SELECT fr.id AS record_id, fr.version_no, fr.extraction_run_id,
       fr.validation_run_id, fr.producing_result_no,
       r.id AS ingestion_run_id, d.storage_backend, d.storage_key,
       encode(d.content_sha256, 'hex') AS source_sha256,
       ss.source_set_key, s.source_statement_key, b.source_block_key,
       tr.source_row_key, tc.source_column_key, tr.note_reference,
       c.raw_text, c.status, c.eligible, c.bbox, b.page_number, p.page_text
FROM financial_records fr
JOIN table_cells c ON c.id = fr.cell_id
JOIN table_rows tr ON (tr.block_id,tr.id) = (c.block_id,c.row_id)
JOIN table_columns tc ON (tc.block_id,tc.id) = (c.block_id,c.column_id)
JOIN table_blocks b ON b.id = c.block_id
JOIN statements s ON (s.run_id,s.id) = (b.run_id,b.statement_id)
JOIN statement_sets ss ON (ss.run_id,ss.id) = (s.run_id,s.set_id)
JOIN run_pages p ON (p.run_id,p.page_number) = (b.run_id,b.page_number)
JOIN ingestion_runs r ON r.id = b.run_id
JOIN documents d ON d.id = r.document_id
WHERE fr.id = :record_id;
```

For an unmaterialized draft, select its source by `table_cells.id` through the same hierarchy and verify membership in the requested assembly's `records` array.

### Extraction execution history

```sql
SELECT id, persistence_key, status, build_id, recorded_at,
       financial_stage, metrics, financial_snapshot -> 'summary' AS assembly_counts
FROM financial_extraction_runs
WHERE ingestion_run_id = :ingestion_run_id
ORDER BY recorded_at DESC, id DESC;
```

### Validation batch membership

```sql
SELECT i.input_ordinal, i.disposition, i.source_locator, i.extraction_run_id,
       e.ingestion_run_id, encode(i.accepted_content_sha256, 'hex') AS accepted_sha256,
       i.diagnostics
FROM validation_run_inputs i
LEFT JOIN financial_extraction_runs e ON e.id = i.extraction_run_id
WHERE i.validation_run_id = :validation_run_id
ORDER BY i.input_ordinal;
```

### Cross-report discrepancies and reconciliation operands

```sql
SELECT f.result_no, f.result_key, p.role, p.ordinal, p.cell_id,
       i.extraction_run_id, e.ingestion_run_id, p.financial_record_id,
       CASE p.role WHEN 'left' THEN f.payload -> 'left'
                   WHEN 'right' THEN f.payload -> 'right' END AS evaluated_value,
       obs.payload -> 'normalization' AS batch_normalization
FROM validation_results f
JOIN validation_result_records p USING (validation_run_id,result_no)
JOIN validation_run_inputs i
  ON (i.validation_run_id,i.input_ordinal) = (p.validation_run_id,p.input_ordinal)
JOIN financial_extraction_runs e ON e.id = i.extraction_run_id
JOIN validation_results obs
  ON (obs.validation_run_id,obs.result_no) = (p.validation_run_id,p.basis_result_no)
WHERE f.validation_run_id = :validation_run_id
  AND f.family = 'comparative_pair' AND f.outcome = 'cross_report_discrepancy'
ORDER BY f.result_no, p.role, p.ordinal;

SELECT f.result_key, f.rule_id, f.outcome, f.payload -> 'reasons' AS reasons,
       x.position, p.role, p.cell_id, p.input_ordinal, p.basis_result_no,
       x.operand ->> 'account' AS account,
       (x.operand ->> 'coefficient')::integer AS coefficient,
       (x.operand ->> 'amount')::numeric AS evaluated_amount
FROM validation_results f
LEFT JOIN LATERAL jsonb_array_elements(f.payload -> 'inputs')
     WITH ORDINALITY AS x(operand,position) ON true
LEFT JOIN validation_result_records p
  ON (p.validation_run_id,p.result_no) = (f.validation_run_id,f.result_no)
 AND ((p.role = 'operand' AND p.ordinal = x.position)
      OR (p.role = 'reported' AND x.position = jsonb_array_length(f.payload -> 'inputs')))
WHERE f.validation_run_id = :validation_run_id AND f.family = 'reconciliation'
ORDER BY f.result_no, x.position;
```

Selected terms precede the reported term. In the second query, null joined values preserve an instance with no selected inputs. The full `participant` links remain available for those outcomes.

### Latest materialized versions and review queues

```sql
WITH ranked AS (
    SELECT fr.*, row_number() OVER (PARTITION BY fr.cell_id ORDER BY fr.version_no DESC) AS position
    FROM financial_records fr
    JOIN table_cells c ON c.id = fr.cell_id
    JOIN table_blocks b ON b.id = c.block_id
    WHERE b.run_id = ANY(CAST(:ingestion_run_ids AS bigint[]))
)
SELECT id, cell_id, version_no, account_code, period_end, normalized_amount,
       review_status, review_reasons, validation_run_id, producing_result_no
FROM ranked
WHERE position = 1
ORDER BY cell_id;

SELECT result_no, input_ordinal, cell_id, outcome, payload -> 'review' AS review
FROM validation_results
WHERE validation_run_id = :validation_run_id AND family = 'observation'
  AND (outcome IN ('approval_ready','withheld') OR outcome IS NULL)
ORDER BY result_no;

SELECT c.id AS cell_id, b.page_number, c.raw_text, c.exclusion_reasons, c.review_indicators
FROM table_cells c
JOIN table_columns tc ON (tc.block_id,tc.id) = (c.block_id,c.column_id)
JOIN table_blocks b ON b.id = c.block_id
WHERE b.run_id = :ingestion_run_id AND tc.role = 'value'
  AND (c.eligible IS FALSE OR cardinality(c.review_indicators) > 0)
ORDER BY b.page_number, c.id;
```

Use the first query's ranked heads for materialized review work and apply any mutable status, account or period filters after `position = 1`. The other queries expose batch readiness and original source issues. Missing automated review remains visible.

### Future certified financial reads · requires deferred review ledger

```sql
WITH ranked AS (
    SELECT fr.*, row_number() OVER (PARTITION BY fr.cell_id ORDER BY fr.version_no DESC) AS position
    FROM financial_records fr
    JOIN table_cells c ON c.id = fr.cell_id
    JOIN table_blocks b ON b.id = c.block_id
    WHERE b.run_id = ANY(CAST(:ingestion_run_ids AS bigint[]))
)
SELECT h.id, h.cell_id, h.account_code, h.period_end, h.normalized_amount, e.decided_at
FROM ranked h
JOIN financial_review_events e ON (e.cell_id,e.resulting_record_id) = (h.cell_id,h.id)
JOIN validation_results a
  ON (a.validation_run_id,a.result_no) = (e.validation_run_id,e.assessment_result_no)
WHERE h.position = 1 AND h.review_status = 'approved' AND e.action = 'approve'
  AND h.account_code = :account_code AND h.period_end BETWEEN :from_date AND :to_date
  AND :intended_use = 'calculation_approval'
  AND a.family = 'observation' AND a.outcome = 'approval_ready'
  AND jsonb_typeof(a.payload -> 'review' -> 'use_restrictions') = 'array'
  AND NOT EXISTS (
      SELECT 1 FROM jsonb_array_elements(
          CASE WHEN jsonb_typeof(a.payload -> 'review' -> 'use_restrictions') = 'array'
               THEN a.payload -> 'review' -> 'use_restrictions' ELSE '[]'::jsonb END
      ) AS restriction(item)
      WHERE (restriction.item -> 'uses') ? CAST(:intended_use AS text)
  );
```

This illustrates head selection and exclusion by recorded restriction. Future certified reads must also authorize the caller and explicitly gate the requested use against the authoritative workflow and assessment policy. A missing restriction supplies no affirmative authorization for a separate use. Future queries must fail closed for missing assessment or restriction data. A rejected or revoked head suppresses an older approved version. Approved calculations and cross-report source preference remain independent.

## Managed PDF storage and recovery

- Hash one immutable staged copy of the input bytes and measure its length. Store it at the content-addressed key. The development adapter stages it under a restricted, Git-ignored local root and uses atomic no-overwrite publication on the same filesystem. The deployment adapter uses a private S3 bucket/prefix and conditional create with `If-None-Match: *`. Deny changes and deletion by the routine writer. Ingest and serve citations from the verified managed copy. A detected change in bytes has a new hash and key. [Amazon S3 conditional writes](https://docs.aws.amazon.com/AmazonS3/latest/userguide/conditional-writes.html)
- Verify length and full-object SHA-256 before registering a new document or reusing an existing object. Use a checksum only when it is known to represent the full object with the same algorithm. Otherwise stream the stored bytes and hash them, including when recovering from races or repairing a missing object. S3 ETags and multipart composite checksums cannot substitute for the recorded full-object hash. The object key and unique database hash address two different races. A competing writer can reuse verified bytes and the existing document row. [Amazon S3 object integrity](https://docs.aws.amazon.com/AmazonS3/latest/userguide/checking-object-integrity.html)
- Publish and verify the object before committing its document metadata and dependent records. File storage and PostgreSQL have no shared transaction. If publishing or verification fails, abort registration and return an actionable error. If the database transaction fails after publishing, the object may be unreferenced. A retry can reuse it. Reconcile unreferenced objects against the database before any cleanup. Start with reporting only. Any later deletion process needs a grace period, retention checks, and protection against deleting objects in use by an in-flight writer.
- A committed row with missing or corrupt bytes is a storage incident. Stop reads and new processing for that document, surface the expected hash and key to the operator, and restore verified bytes from backup to the same managed key. Preserve existing runs and citations. A migration from local storage to S3 should copy and validate bytes, then update the locator under controlled change. The document ID and hash stay stable.
- PostgreSQL backups cover locators and provenance. Local managed files require separate backups. S3 requires an explicit version retention and backup policy, including protection from delete and lifecycle rules. Coordinate cutoffs so a restored database's referenced objects can also be restored. Test restoring both stores and checking referenced keys, lengths and hashes. Exact retention, recovery targets and production controls are deployment work.

## Explicit statement-set association

**Implemented in ingestion.** `detect_statement_sets()` returns keyed sets and keyed detections. `extract_detected_tables()` builds each `FinancialStatement` inside its owning set's iteration. `IngestionResult.to_dict()` serializes those keys with the existing records.

1. `FinancialStatementSet`, `StatementDetection` and `FinancialStatement` have a trailing optional `statement_set_key` field. The default preserves existing positional constructors. After resolving groups, the detector assigns keys from the final one-based order, such as `set-0001`. Keys are unique within an ingestion run, stable for the same ordered result, and may change on reprocessing if set order changes.
2. The detector copies the set key into every owned hit, including notes. The extractor validates unique, nonblank set keys and verifies that each hit agrees with its enclosing set before reading geometry. It then copies the key from the owning set into each extracted statement, including statements spanning continuation pages. The pipeline uses the key for coverage checks and warning attribution. The original statement, block and row key formats are unchanged. A future importer will map `(run_id, source_set_key)` to the set PK and enforce the existing composite FK.
3. Scope remains independent of identity. `unknown` and conflicting evidence can accompany valid ownership. Missing, duplicate or mismatched keys in precomputed input raise an actionable error. The pipeline reports a partial outcome and retains loaded pages and detections. The importer must also reject dangling statement references rather than guessing from page, type or scope.
4. Existing JSON is a readable legacy artifact. For database import, prefer rerunning against the verified PDF after the additive fields ship. Store the rerun as a distinct attempt and retain the previous JSON as evidence. If only legacy JSON remains, defer relational import until a reviewed migration path can supply explicit provenance. An old-but-readable file does not acquire a fabricated association.

## Execution identities and transaction boundaries

Each layer owns a separate caller-generated UUID, unique in its execution table. There is no uniqueness constraint on a fingerprint. The shared execution CHECKs require a 32-byte digest, `fingerprint_version = 1`, positive payload schema version, an object request manifest and either two finite ordered timestamps or two null timestamps. Native writes record their actual build and start/finish times; legacy imports store unknown times and builds as SQL NULL. `recorded_at` describes persistence. Ingestion's two build fields identify the pipeline and extractor. Financial and validation builds identify the producing revision or immutable build artifact. The importer separately identifies its own build in the request manifest when importing legacy results.

### Fingerprint v1

Hash canonical UTF-8 JSON with SHA-256. Represent the request as an object with `layer`, `mode` (`execute` or `import`), `version` (integer 1) and `inputs` (object). Sort object keys by Unicode code point and emit compact JSON with no BOM, no trailing newline and original Unicode unchanged. Use JSON string escapes as in Python `json.dumps(sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False)`. Encode exact Decimal inputs as strings using their v1 contract spelling, dates as ISO strings, finite binary64 request fields such as bounding coordinates as lowercase Python `float.hex()` strings before JSON encoding, and digests as lowercase hex. Other JSON scalars are integers, booleans, strings or null. Preserve sequence order. Encode maps keyed by typed targets as arrays sorted by each canonical encoded key, and reject duplicate canonical keys. Optional scalar values use null where specified. Preserve missing override keys separately from explicitly empty arrays. Keep canonicalization golden vectors in the later implementation tests.

| Layer | Required immutable material in `inputs` |
|---|---|
| Ingestion | Sanitized submitted locator, staged original content SHA-256 and byte length or an explicit unavailable input marker captured at submission, ingestion options/configuration and requested pipeline/extractor build IDs. Include material company-link intent if the request registers an association. Verify staged bytes before extracting or registering. |
| Financial extraction | The selected persisted ingestion request identity and fingerprint, or the submitted unavailable marker and locator when there is no ingest execution; assembly options and requested build and taxonomy policy identity. A wrapper ingesting a file first persists its ingestion execution and then uses that identity in the financial request. |
| Validation | Ordered input identities including extraction request UUID and fingerprint where available, otherwise sanitized locator and submitted unavailable marker; requested build, input contract and policy manifest, explicit evidence overrides and provenance, reviewed account/layout/company/revision/restriction inputs and comparison labels. Distinguish optional empty replacements from requested automatic collection. |
| Legacy import, all layers | Set mode to `import`. Hash the immutable supplied artifact bytes as an input together with selected upstream persisted identities, importer build/adapter version and material import options. Use explicit nulls for unavailable native request evidence. A legacy artifact digest fingerprints the submitted import input, never reconstructed native timing or policy. |

Persist the sanitized request manifest alongside its digest. Resolve persisted parent identities in the service. Generated output statuses, row IDs, evaluator-derived evidence and elapsed times do not enter native request fingerprints. Keep override directives in the request and record the effective evidence separately. Request UUIDs identify invocation attempts and are distinct from content hashes. Sensitive diagnostics and locators must be sanitized at the boundary without exposing credentials.

### Policy and evidence snapshot contract

`policy_manifest` v1 stores `version` (1), and `components` keyed by `taxonomy`, `source_integrity`, `account_context`, `entity_scope`, `fiscal_periods`, `currency_units`, `normalization`, `comparative_analysis`, `reconciliation`, `approval_readiness`. Component objects have `policy_version`, `build_id`, `definition_sha256` and `definition`; retain the applicable version, and where the implementation has no named version, use the pinned build and a deterministic rule definition snapshot or digest. Save the exact readiness policy (currently `financial-review-v1`), rule IDs and exemptions and normalization convention. Keep the selected reconciliation rule and layout snapshot addressable by the finding. Legacy imports use null for unavailable values and preserve known embedded versions.

`effective_evidence` v1 stores `version` (1), `provenance` (object), `documents` (array keyed by input ordinal), `account_context`, `company_bindings`, `layouts`, `revisions`, `use_restrictions`, and `comparison_labels` (ordered arrays). Per-document entries preserve source scope, fiscal and currency/unit declarations, their selection and whether each is `automatic`, `explicit` or `unknown_legacy`. Under `explicit`, an empty array means an actual empty replacement. Store effective automatic and explicit layouts with source evidence. Preserve target fields, provenance and order for externally supplied items. Unknown legacy collections or data unavailable because a stage never ran use null, preserving the reason in provenance or stage status. Where v1 saved JSON lacks a complete `ValidationInputs` or emitted comparative input, store available decisions and values and mark the missing inputs unknown. The native persistence adapter needs typed evaluation-boundary capture to meet the full replay contract. ORM definitions alone cannot recover unexported evidence from old JSON.

### Writes, retries and promotion

1. Verify the request fingerprint and upstream links. Insert the execution and its complete durable output in one synchronous `transaction()`. The unique request UUID arbitrates concurrent retries. On conflict, retrieve the committed row and compare the fingerprint version and digest. Return the existing execution on a match, or raise an idempotency conflict without altering it. An intentional rerun uses a new UUID, even with identical inputs.
2. Source writes include document metadata/link intent and the ingestion hierarchy atomically, after managed-byte verification. A typed partial or failed execution is a legitimate terminal snapshot. If a database step fails, roll back that execution and its child rows. Committed parent executions remain independently reusable. A validation transaction includes batch membership, all results and all participant links. It verifies accepted source identity, JSON draft membership, evidence targets and participant role completeness before commit.
3. Materialize only by explicit operation. Acquire `pg_advisory_xact_lock(cell_id)` for the existing source cell and then read the latest version without account/review filters. Require an expected head ID (null for initial creation). Verify the candidate has a concrete observation result with an enriched interpretation, that the extraction draft and selected cell match, and that the requested projection equals the candidate. Insert version 1 or append exactly head version + 1 with the same cell and its predecessor ID. Identical interpretation replay does not append a version; compare the semantic interpretation, excluding timestamps, execution IDs and human status. Authority for promotion is a controlled persistence operation, not approval authority. Stale expected heads fail without updates. Reserve the database-wide single-bigint advisory key space for financial cell locks. The controlled writer takes the same lock for every promotion and future review decision, in ascending cell ID order when a transaction covers multiple cells. Take the lock under READ COMMITTED and read the head in a subsequent statement. This lets the writer serialize appends while source tables retain insert-only privileges.

FKs enforce the batch, input, result and cell keys shown above. Ordinary FKs cannot dereference JSON arrays, confirm the input's cell belongs to its actual ingestion run or that a submitted digest matches a row reached through several tables. They cannot verify participant role counts, exact arithmetic, revision cycles, adjacent version numbers, actor authority or receipt of an event matching a state transition. Row CHECKs cover scalar and shape invariants. Apply cross-row checks and locking at the first write boundary. Source data and review evidence stay protected by insert-only grants and a separately controlled migration role. [PostgreSQL constraints](https://www.postgresql.org/docs/18/ddl-constraints.html)

## Migration groups

| Group | Objects and dependency order |
|---|---|
| `source_ingestion` | The 12 source tables in dictionary order, from companies to table cells. The company document revision FK is self-referencing; source pages and statements precede dependent detections and blocks. Apply PKs, FKs, CHECKs, immutability and idempotency safeguards with this group. |
| `financial_extraction_and_versions` | Create `financial_extraction_runs` first and `financial_records` second, with its self-FK and source/extraction/company keys. Define the nonnull `validation_run_id`, `validation_input_ordinal` and `producing_result_no` columns in the version table. Hold materialization writes disabled until Group 3 installs the producer FKs. |
| `validation_execution_and_results` | Create `validation_runs`, `validation_run_inputs`, `validation_results`, then `validation_result_records`. Add and validate the two producer FKs on `financial_records` after the input and result targets exist. Participant version refs depend on the record table and producer refs depend on validation tables. This DDL dependency is resolved with later FK installation and requires no deferred data constraints. Insert inputs then results in parent order, then participant links. A participant version ID, where supported later, must already exist; current v1 drafts leave it null. Promote only after its validating result is durable. |
| `authorized_financial_review` | Deferred. Create the review ledger after record/result tables exist, tighten permissions around the controlled review service, and enable review statuses and certified reads only as a coordinated deployment. Exercise concurrent writes, stale assessments, partial failures and revocation before enabling that path. |

Revisions `001`, `002` and `003` implement the first three schema groups in order. Both producer FKs are installed at the end of `003` and removed first when reversing it. Migration-role grants and insert-only writer permissions remain separate from the initial DDL. Materialization remains disabled until both producer constraints are installed and the controlled write path exists. The isolated migration round trip reached `003`, and live synthetic constraint verification passed with all fixture rows rolled back. [Migration revisions](database_migrations.md) · [Integrity verification](database_integrity_verification.md)

First import and test migration groups against a positively identified test database. Use the explicit synchronous transaction API and database credentials separate from future migration ownership. The current local dev/test owner remains shared. [Database setup](database_setup.md)

## Future retrieval in PostgreSQL

Later, a chunk table can reference `run_pages(run_id,page_number)` for same-page chunks, with text offsets and original rectangles. If multi-page chunks become necessary, add an ordered chunk-to-page span relation. Carry verified company/run metadata and access boundaries into retrieval filters. Link chunks to named statements or source cells when a reliable mapping exists. Embeddings can use pgvector in a separate table keyed by chunk and embedding model/version. Keep model dimensions and indexes consistent and re-embed without replacing source text. Apply company/document/run and authorization filters before returning evidence. Test exact filtered retrieval before choosing an approximate index, since approximate filtering can affect recall. Financial values and reconciliation should continue to use the relational fact and provenance path. [pgvector documentation](https://github.com/pgvector/pgvector)

## Saved baseline verification plan

These are previously measured evaluation results. Task 7.3.2 does not execute pipeline or database tests. Runtime and benchmark validation snapshots represent distinct executions even when their aggregate counts match. Use one batch at a time for verification.

| Previously measured | Expected schema representation and check |
|---|---|
| 2 reports, 400 PDF pages | Two document hashes in the selected batch, 198 and 202 source page rows for their selected ingests. |
| 8 primary statements, 20 blocks | Four extracted primary statements and ten table blocks per report. Keep page detections as a separate population. |
| 1,018 value slots and 614 excluded | Count value-column cells under the two inputs. Replay 567 and 451 slots, with 362 and 252 exclusion dispositions. Compare exclusions to source cell IDs and reasons. |
| 404 normalized observations | Count successful observation normalization decisions (205 and 199 inputs), retaining raw tokens and exact transformation traces, whether or not any candidates have been materialized. |
| 385 verified periods and 19 incomplete | Check fiscal outcomes and preserve incomplete endpoints and evidence with the normalized values. |
| 4 comparative discrepancies | Four pair rows with `cross_report_discrepancy` in a selected batch and two correctly pinned sides each. Retain reclassification hypotheses as distinct findings. |
| 60 reconciliations | 38 exact, one within tolerance, 13 missing, four unresolved-period and four not applicable. Sparse operands remain sparse. |
| 404 withheld, zero approvals | Observation outcomes all withheld, with original readiness blockers and intended-use restrictions. Zero approved record versions. The core deployment admits no review events or certified reads. |

Check these counts through queries and independently against the saved payloads before using a persistence importer on new reports. Include failed and partial snapshots, keyless legacy artifacts, missing reported outcomes, and control cases for exact numeric precision and concurrent promotion. Preserve original source diagnostics, including the unresolved subsidiary disclosure and the rounding-compatible cash residual. [Schema audit and saved baseline](database_schema_review.md#saved-baseline-reconciliation) · [Financial validation](financial_validation.md#two-report-evaluation) · [Financial findings](financial_findings.md)

## Remaining implementation risks

- Native execution manifests and complete effective inputs require capture at the call boundary. Saved v1 files can preserve what they contain, including exact finding operands, while marking unavailable input policy and evidence unknown. Reject keyless legacy data that cannot establish source ancestry; archive it or re-extract from the verified PDF.
- A SQLAlchemy implementation must preserve composite key order and late FK installation, check nullable JSON explicitly, and round-trip exact decimals and Unicode. Reject lossless projection failures and retain the source artifact. Actual DDL names, downgrade mechanics and integration verification belong to the migration implementation.
- External identity registry, reviewer authorization, credential separation, actor/audit administration, confidential document access and selection of authoritative sources across releases remain future work. These are deferred workflows rather than prerequisites for modeling the core schema.
