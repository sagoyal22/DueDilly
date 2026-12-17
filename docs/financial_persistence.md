# Task 7.7.1 · Financial extraction run persistence

`FinancialExtractionRepository(session).insert(request, result)` writes one immutable draft extraction to the existing `financial_extraction_runs` table in a caller-owned PostgreSQL READ COMMITTED transaction. The repository reuses the sealed ingestion reader and existing typed financial result. It performs no parsing or financial analysis in the write transaction. The caller owns commit and rollback.

## Interfaces and source lineage

1. Use the selected sealed ingestion run and the original protected result from `CapturedIngestion.managed_result`. Outside the write transaction, call `extract_from_ingestion(ingestion, ingestion_run_id=run_id)`. Existing callers can omit the ID for offline extraction.
2. Supply a `FinancialExtractionRequest` with an independent UUID, exact parent run ID, sanitized locator, build ID when available, actual taxonomy identity, JSON-safe configuration, and actual start and finish timestamps when available. Both timestamps may be null. The caller supplies verified build and policy metadata and keeps credentials out of locator and configuration values.
3. In the write transaction, the repository retrieves the authoritative run, verifies its graph seal and checks the supplied ingestion against its capture fingerprint. It reconstructs exact `CellIdentity` mappings from stored rows. The repository checks the document, set, statement, block, row, column and page, then compares the token, bounds and eligibility fields with the persisted cell. Each draft also cites the selected ingestion run ID. Reprocessing the same PDF creates separate run-scoped source identities.

The detached `PersistedFinancialExtraction` receipt carries the extraction ID, parent ID, UUID, both fingerprints, disposition, and a read-only map from each draft's `CellIdentity` to its persisted cell ID. Exclusions and assembly failures are accounted for separately in the snapshot. The repository partitions all value slots into disjoint drafts, exclusions and failures. It leaves label and note cells in immutable ingestion evidence. Task 7.7.2 should consume the draft-only mapping and preserve this exact lineage.

## Row and snapshot mapping

| Columns | Source |
|---|---|
| `ingestion_run_id`, `source_locator`, `status` | Selected sealed ingestion run, sanitized caller locator and original financial pipeline outcome. |
| `persistence_key`, `request_fingerprint`, `fingerprint_version`, `request_manifest` | Independent request UUID, v1 request digest and canonical manifest. The manifest retains the selected ingestion's UUID and fingerprints, build and taxonomy identities, and configuration. |
| `build_id`, `started_at`, `finished_at`, `payload_schema_version` | Caller-supplied build and actual time window when available, with the existing financial payload version. PostgreSQL supplies `recorded_at`. |
| `financial_stage`, `metrics`, `pipeline_errors` | Original stage status, reason and elapsed measurements, metric counts including warning totals, and structured diagnostics. Raw exception text is replaced with a safe stage message. |
| `financial_snapshot` | Ordered `records`, `exclusions` and `failures`, with exact `summary` and `by_statement_type` counts. Each entry is an object with persisted `cell_id` and `value` containing its original v1 typed payload. |

The snapshot reuses the financial pipeline's JSON representation. Exact `Decimal` values are strings, preserving reported precision such as `"12.3400"`. Dates use ISO strings, tuples become arrays, and null and empty values retain their meaning. Draft records keep raw text, coordinates, account and context evidence, period tokens and draft resolution, reporting scope and entity, available unit evidence, and review reasons. Source scope and entity must agree with the selected stored statement. The repository rejects company binding, approval or validation normalization in a draft. No financial record or validation result is written.

A partial or failed extraction may have a typed draft snapshot, including assembly failures. An outcome without typed extraction evidence stores a null snapshot. A failed ingestion parent can support an `ingestion_failed` extraction record without accepted evidence. This repository requires a sealed parent even for that outcome. Importing unlinked failed attempts or old evidence with missing native lineage remains outside this interface. The extraction output contains no independent capture timestamp or taxonomy revision field. These live in the caller-supplied metadata where available. Scope excerpts and raw period headers remain evidence. Verified reporting periods, normalized amounts and reviewed company binding belong to later validation.

## Identity and replay

The v1 request digest uses canonical sorted compact UTF-8 JSON, including the exact selected parent identity and policy inputs. A separate snapshot fingerprint covers captured outcome, stage and metrics, original timings, safe diagnostics and draft evidence. It excludes generated extraction and source database IDs. On replay, PostgreSQL arbitrates the UUID with `INSERT … ON CONFLICT DO NOTHING RETURNING id`. A fresh READ COMMITTED lookup compares the full stored fields, including persisted source references, before returning `reused`. Any mismatch raises `FinancialSnapshotConflict`. Previously persisted rows stay immutable. A new extraction uses a new UUID even when the same document and ingestion run are reused. Replay retains the original measurements. Complete orchestration and materialization replay remain Task 7.7.4 work.

## Offline Mold-Tek comparison

The existing extraction pipeline and v1 serializer reproduced both saved financial draft snapshots. The offline comparison added only run-scoped source IDs and verified that each mapped cell belongs to the corresponding source inventory. Later validation output was outside the comparison.

| Report | Drafts | Excluded values | Assembly failures | Approved |
|---|---:|---:|---:|---:|
| FY 2023–24 | 205 | 362 | 0 | 0 |
| FY 2024–25 | 199 | 252 | 0 | 0 |
| **Total** | **404** | **614** | **0** | **0** |

Raw reported amounts, precision, account mapping, period evidence, warnings and exclusion reasons matched the saved evidence. PostgreSQL persistence of these financial drafts still requires separate live verification.

The full offline suite finished with **817 passed and two skipped**, with SQLAlchemy warnings treated as errors. The skips were opt-in PostgreSQL connectivity and unavailable Windows symbolic-link creation. `pip check` passed.

## Task 7.7.2 · Initial drafts and the producer prerequisite

Revision `003` requires `validation_run_id`, `validation_input_ordinal` and `producing_result_no` on every `financial_records` row, including version 1. The input foreign key pins the exact extraction to a validation input. The result foreign key pins that same input and source cell to its producing observation result. Migration `002` defines the columns as non-null and migration `003` installs both nondeferrable foreign keys. The finalized writer contract therefore promotes a validation-produced enriched interpretation even for the initial record version. Extraction-only drafts already have a durable home in `financial_extraction_runs.financial_snapshot`.

Task 7.7.2 implements the initial draft projection and read interfaces. Actual `financial_records` writes await persisted validation producers and the explicit materialization transaction. The repository supplies no fabricated producer, version or record IDs. An extraction replay cannot create a version.

### Verified projections

`FinancialRecordRepository(session).project_initial(extraction_run_id)` reads the selected extraction and sealed ingestion graph through the caller's session. It verifies the extraction request fingerprint and its exact parent UUID and fingerprints. It resolves every snapshot entry by the stored cell ID and run-scoped `CellIdentity`. The stored token, rectangle, classification and eligibility must agree. The records, exclusions and assembly failures must cover the source value slots without duplicate identities. Only eligible assembled drafts enter the returned map.

| Projection evidence | Source and interpretation boundary |
|---|---|
| Ingestion run, extraction run, cell ID and `CellIdentity` | Exact persisted source lineage. Generated materialized record IDs become available only after promotion. |
| Original account label, account code, mapping status, reported entity and scope | Copy draft values and verify entity and scope against the stored statement. Reported entity and scope carry no reviewed internal company binding. |
| Reported amount, scale, metric, currency and reported unit | Parse the existing serialized Decimal string directly as `Decimal`. Preserve trailing zeros, exact zero and nulls. The finalized record uses PostgreSQL `NUMERIC` for amounts and separate reported scale. Raw unit and currency excerpts remain in the original draft evidence. |
| Period kind, endpoints, column context and instant role | Use the emitted draft period values. Preserve the extraction's resolution status and raw period evidence. The eventual relational fiscal status comes from the producing validation decision. |
| Review status and draft interpretation | Keep `needs_review`, review reasons, and a detached copy of the complete draft payload. The projection carries no validation-derived normalization, verified currency or units, approval or verified company binding. |

Normalized values, exact unit multiplier and verified fiscal conclusions must come from the existing validation and normalization output and its actual producer row. An unresolved field remains null where supported. The projection performs no financial interpretation or recomputation. It never turns a dash or empty value into zero.

### Version and replay contract

`get_by_id()`, `list_for_extraction()`, `history_for_cell()`, `current_for_cell()` and `resolve_draft_version(extraction_run_id, identity, version_no=…)` read existing materialized records. Returned records are data-only detached copies. History is ordered by version and checks contiguous same-cell predecessor links. The head query selects the highest version before applying any review or accounting filter. Exact draft-version lookup verifies the snapshot membership and resolves the requested source cell, extraction and version together.

Once producers are persisted, the controlled writer must use the established `pg_advisory_xact_lock(cell_id)` under READ COMMITTED. Acquire locks in ascending cell ID order when promoting multiple cells. In a subsequent statement, read each head without review-status filtering. Check the expected head, exact extraction draft, accepted validation input and observation result for the same cell. Require the projection to match the producing interpretation. A semantically identical interpretation reuses the matching materialization. An explicit changed interpretation can append exactly head version plus one with a same-cell predecessor. Version 1 requires an absent head and a null predecessor. Compare semantic interpretation independently of timestamps, execution IDs and human review status. Reject stale heads and incompatible producers without modifying historical rows. The caller's transaction owns validation evidence and any subsequent materialization. [Database versioning policy](database_design.md#writes-retries-and-promotion)

Task 7.7.3 must persist validation inputs and observation results that reference these exact immutable extraction drafts and cells. Task 7.7.4 can compose the controlled promotion transaction and replay once those producers are available. Review and certified use require the separately authorized review workflow.

### Offline projection verification

Both Mold-Tek reports matched their saved draft evidence. The mapper produced 404 initial draft projections with exact source cell IDs, reported Decimal precision, mapped account, reported entity, scope and period evidence. The 614 exclusions stayed outside the projection map. There were zero assembly failures and zero approvals. These counts describe logical drafts. The exercise created zero stored interpretation versions. The separate validation baseline remains 404 normalized observations, with 385 verified and 19 incomplete periods. Those normalized values were outside this persistence exercise.

The full offline suite finished with **831 passed and two skipped**, with SQLAlchemy warnings treated as errors. `pip check` passed. PostgreSQL connectivity remained opt-in, and Windows symbolic-link creation was unavailable.

## Task 7.7.3 validation evidence

Run the financial validation pipeline before opening the database write transaction. Its typed result now captures the submitted overrides, declarations and layouts actually collected, and per-observation inputs handed to comparisons and reconciliation. The saved JSON format is unchanged. The persistence adapter uses the typed capture. Older JSON does not supply the exact evaluation inputs, and this interface does not import legacy JSON.

Call `ValidationRepository(session).stage(request, result)` inside a caller-owned PostgreSQL READ COMMITTED transaction with autocommit disabled. `ValidationRequest` takes a separate UUID, ordered submissions, JSON configuration and optional actual build, policy and timing metadata. Each `ValidationSubmission` supplies a sanitized locator, extraction ID when available, disposition and safe diagnostics. Submissions that cite an extraction consume the typed financial documents in order. Unavailable submissions without an extraction retain their own ordinal and diagnostic. Extraction request identity, the sealed parent ingestion capture, registered content digest and original captured draft snapshot are checked before result mapping. Accepted content is unique within the batch. An upstream integrity-rejected duplicate batch retains its attempted inputs without observation anchors.

| Table | Task 7.7.3 mapping |
|---|---|
| `validation_runs` | UUID, request digest and manifest, processing and comparison states, versioned policy and effective evidence, stages, metrics, timings, warnings and safe error summaries. Missing policy/build/timestamp fields remain null. Stage status preserves unavailable versus evaluated-empty output. |
| `validation_run_inputs` | One-based submission ordinal, exact extraction ID when present, sanitized submitted locator, disposition, diagnostics and SHA-256 only for accepted content. |
| `validation_results` | Dense result numbers in dictionary family order. Observations cite the exact input and persisted cell. Entity findings cite the matching persisted statement set. Comparative pairs cite their earlier group. Groups and other comparative findings retain source finding IDs or source array positions as specified in the dictionary. Reconciliation rows retain the rule, statement context, result, ordered operands and participant targets. |
| `validation_result_records` | Prepared only. The receipt provides dense per-role ordinals and the exact batch observation result, extraction, input and cell for every participant. `ValidationParticipant.as_values()` produces the revision 003 row for draft evidence with a null `financial_record_id`. |

Observation payloads include currency and unit resolution, period and account decisions, normalization, source and readiness checks, blockers, restrictions, and the exact comparative input when captured. Decimal values serialize as strings with their original precision. Missing values and missing operands stay absent or null as supplied. Reconciliation retains the full participant list, every selected term as an operand, and the final coefficient-minus-one term as the reported operand when available. Result statuses and nested rule outcomes are retained as emitted. The observation company FK stays null. Any typed binding evidence or readiness interpretation is retained in the payload and requires a separate authority check before setting the FK or projecting company identity into a materialized record.

A `ValidationProducerRef` identifies the validation run, accepted input ordinal, exact extraction execution, persisted cell and result number. Only the observation result with a concrete readiness interpretation of the exact original draft qualifies. An upstream partial run can have observation bases without a review interpretation, but these contribute no producer. Group, pair, entity and reconciliation results cannot produce a financial record. A participant represents the evidence actually evaluated. Core v1 evaluates original extraction drafts, so its participant rows leave the record version nullable even if a version is subsequently materialized in the same transaction.

The v1 request digest covers ordered upstream identities, supplied configuration, build and policy, and the overrides including absent versus explicit empty collections. The receipt also includes a capture fingerprint for the mapped rows and participant plan. An identical mapped replay reuses the UUID after comparing the stored run, ordered inputs and ordered results. It does not update history. Changing the capture under the same UUID raises a conflict. Intentional revalidation uses a new UUID. Raw exception text is omitted. Callers must supply credential-safe locator, configuration and evidence values and provide pinned build and policy metadata where available. Existing readiness rules, normalization convention and reconciliation rules are recorded for native evaluations.

### Revision 003 transaction sequence for Task 7.7.4

1. Resolve or create the upstream financial extraction snapshot and verify the exact ingestion source.
2. Claim the validation run UUID, flush the input membership, then flush the result rows with parent groups before pair children.
3. Use the typed producer reference for each intended record. Acquire source cell advisory locks in ascending cell ID order. Read and check the expected version head in a subsequent statement, then materialize or reuse the matching interpretation under the version policy.
4. Insert and validate all participant mappings. Preserve null record IDs for draft-based v1 results. A workflow that actually evaluated existing record versions must point to those exact versions.
5. Verify that the whole graph is complete and commit in the caller. Roll back all staged graph and materialization writes on failure.

`stage()` does not commit. A receipt alone does not indicate that the validation graph is complete. The caller must keep it inside the integrated transaction until all required relationships have been inserted and checked. Task 7.7.3 performs offline mapping and transaction-contract verification. Integrated relationship insertion, materialization, live PostgreSQL verification and production review permissions remain deferred.

The offline integration check exposed a fiscal column lookup issue specific to persisted extraction results. A run-scoped observation target could miss local column evidence whose key is scoped to the selected ingestion document. The pipeline now looks up the column by the document, statement, block and column coordinates within that ingestion result. It retains the exact ingestion run ID in the resulting observation and producer. A regression test compares unlinked and run-scoped fiscal decisions.

### Offline verification

The two Mold-Tek reports were evaluated against offline counterparts of the sealed ingestion and extraction rows. Runtime validation and benchmark-assisted validation ran separately. Mapped observation, entity, comparative and reconciliation payloads matched their corresponding saved evidence after aligning the synthetic ingestion run IDs and the finding IDs derived from them. Reconciliation payloads were matched by rule and statement context. No saved artifacts were rewritten.

| Mode | Runs | Ordered inputs | Results | Producer references | Prepared participant rows |
|---|---:|---:|---:|---:|---:|
| Runtime | 1 | 2 | 875 | 404 | 1,779 |
| Benchmark-assisted | 1 | 2 | 875 | 404 | 1,779 |

Each mode retained 404 original drafts and 404 normalized observations, with 396 INR monetary values using the 100,000 multiplier and eight INR-per-share values using factor 1. The periods comprised 385 verified, 15 partial and four unresolved. Both modes retained four comparative discrepancies, two potential reclassifications and zero approvals.

Each run mapped 404 observation results, two entity results, 287 comparative groups, 101 pairs, 19 withheld comparisons, two reclassification results and 60 reconciliations. Reconciliation coverage matched the saved outcomes (38 exact, one within tolerance, 13 missing, four unresolved period and four not applicable) and participant slots (180 participants, 138 operand slots and 39 reported slots). Runtime evidence remained separate from the benchmark's explicit annotations.

The offline suite passed 845 tests with two skips and SQLAlchemy warnings treated as errors. The opt-in PostgreSQL test and the Windows symbolic-link creation test were skipped. `pip check` found no broken requirements.

## Task 7.7.4 integrated financial persistence

`src.database.financial_graph` provides the synchronous integration boundary.

| Interface | Contract |
|---|---|
| `capture_extraction(ingestion, source)` | Assemble against a retrieved sealed ingestion graph, retaining its run ID. Perform this work outside the write transaction. |
| `persist_extraction(request, result, session_factory=...)` | Reuse the extraction repository and commit one immutable parent snapshot under its own UUID. |
| `capture_validation(request, results, evidence=...)` | Evaluate ordered typed extractions outside the write transaction and return a capture with no materialization requested. Keep the exact capture and original timings for retry. |
| `ValidationCapture` and `MaterializationIntent` | Supply explicit input ordinal, source cell, expected head ID and append intent. To add selections to a captured result, use `dataclasses.replace` with the intents and the method, actor and reason. |
| `persist_financial_graph(capture, session_factory=...)` | Own one complete transaction. `write_financial_graph(session, capture)` is the equivalent caller-owned operation. The caller must roll back the transaction on any exception. |
| `retrieve_financial_graph(key, session_factory=...)` | Read a sealed graph by ID or UUID. Return detached run, ordered inputs, results, exact observation producer references, participant rows and original materialization IDs. |
| `reconcile_financial_graph(identity, session_factory=...)` | Read and verify the original receipt in a fresh session and reject a conflicting identity. An absent run returns no receipt. |
| `retrieve_extraction(key, session_factory=...)` and `FinancialRecordRepository` | Retrieve a detached extraction by ID or UUID. Inspect financial records by ID, source-cell history in version order or the unfiltered current interpretation. Apply any caller filters after selecting that current row. |

Commit the referenced extraction snapshots before opening the integrated validation write transaction. The latter verifies their original captured drafts, exact ingestion seals and accepted input membership. An extraction can remain committed when validation fails or has yet to run.

The integrated writer claims the validation UUID at READ COMMITTED, stages the ordered inputs then results, and verifies the exact producer for each requested cell. It takes `pg_advisory_xact_lock(bigint)` in ascending cell ID order. Later statements read complete unfiltered histories, check consecutive versions and same-cell predecessors, and compare the expected head. A new cell receives version 1 directly from the producing interpretation. An identical current interpretation can be reused by a new validation run if its explicit expected head matches. That record retains its original producer. A changed interpretation requires explicit append permission and the exact predecessor. An empty selection persists validation evidence and all its participant rows without any financial record versions.

The record projection copies the readiness interpretation and fiscal status, including original reported values and scale, supported normalization, entity and scope evidence and unresolved dimensions. SQL amounts stay Decimal and NUMERIC. Detailed blockers and provenance remain reachable through the exact producer. All materializations remain `needs_review`, and the company FK stays null. A supplied binding claim remains validation evidence and does not establish reviewed company identity.

The writer inserts every prepared participant after materialization and compares the read-back graph with the expected rows before finalization. Native v1 validation evaluates immutable extraction drafts, so all of these links retain NULL `financial_record_id`. No current typed validation path consumes a previously materialized financial record. A future such path must carry the exact historical version in its typed input and validate its lineage and values. The draft writer provides no override to replace those links.

### Exact replay and recovery

The existing versioned JSONB objects can represent the integrated write without a schema change. The request manifest configuration binds ordered, explicit materialization intents and predecessor expectations, method, actor and reason. The existing effective evidence object holds the reserved `financial_materialization_v1` evidence seal, added to the newly inserted run inside the same transaction. It contains the mapped capture fingerprint, a digest of read-back rows, and result-to-record IDs with the original created/reused disposition. The seal covers participant and record contents as well as the run, inputs and results. Core v1 continues to use the existing schema and payload versions.

An exact replay compares the original capture and complete graph. It reads exact record IDs from the seal even if the source cells have newer versions. It neither writes participant duplicates nor reacquires cell locks to substitute current heads. A new UUID can preserve separate benchmark-assisted and runtime validation evidence while explicitly reusing identical versions. Stored sealed history is never changed by retry. The seal write affects only the provisional new validation row before commit, following the ingestion graph pattern. Separate production roles and permissions still need verification for this write boundary.

A failure before graph finalization propagates to the transaction owner and no dependent rows are committed. Previously committed extraction snapshots and earlier versions remain available. A database session error after a verified graph reaches transaction finalization raises `FinancialCommitUncertain` with the validation UUID and its request and capture fingerprints. Use a fresh session to reconcile that identity. If a response was lost, retain and replay the exact original capture. An absent receipt and a local rollback do not establish whether a remote commit occurred. Unrelated integrity failures are not retried automatically.

### Task 7.7.5 verification scope

Task 7.7.5 used the existing positively identified rollback-only PostgreSQL sandbox on port 55433. The harness reused the marker, dedicated role, revision 003, catalog parity, empty-table admission checks, runner lock and private NTFS storage safeguards. The live runs used savepoint-owned service sessions within the outer fixture transaction and exercised the following checks.

1. Register and protect managed fixture bytes, persist the ingestion graph and exact extraction snapshots, and verify retrieval.
2. Persist the validation graph and version 1. Check both revision 003 producer FKs against actual input and result rows and compare all participant roles and source references. Verify inferred company binding and approved rows are absent.
3. Replay exactly, append one intentional changed interpretation with the required predecessor, then replay the original capture again. Confirm the original identities still resolve, and reject stale or conflicting requests.
4. Exercise a late participant failure in a savepoint, verify the attempted graph and record changes roll back, and confirm earlier fixture graphs remain intact for the rest of the verification.
5. Check Mold-Tek counts and readiness facts independently for runtime and benchmark-assisted captures. Verify the retained managed files by digest and length. Roll back the entire fixture transaction and recheck revision 003, catalog parity and all 18 empty application tables.

Independent committed contention and network-level acknowledgement loss are outside rollback-only verification.

### Offline materialization verification

Runtime and benchmark-assisted captures were evaluated separately from the same two offline sealed ingestion and extraction fixtures. Their mapped evidence matched the saved baselines after aligning fixture-specific ingestion and finding IDs.

| Mode | Runs | Inputs | Validation results | Exact producers | Participant rows | Materializable projections |
|---|---:|---:|---:|---:|---:|---:|
| Runtime | 1 | 2 | 875 | 404 | 1,779 | 404 |
| Benchmark-assisted | 1 | 2 | 875 | 404 | 1,779 | 404 |

Each mode retained 404 drafts, 614 exclusions, zero assembly failures, 404 normalized values, 385 verified and 19 incomplete periods, 396 INR lakh conversions, eight INR-per-share values, four discrepancies, two potential reclassification findings and zero approvals. The 60 reconciliation results matched 180 participant slots, 138 operand slots and 39 reported-term slots per mode.

The materialization projections were identical per source cell across both modes. With an explicit selection of all 404 cells and empty histories, the first capture would create 404 version-1 records. With the same input cells and explicitly matching heads, the second capture would reuse all 404. An evidence-only capture creates zero versions. These are offline mapping and version-policy results.

The uncertainty receipt also carries the read-back graph fingerprint for fresh-session comparison. Its fingerprints identify the exact captured evidence and sealed output. The offline regression tests cover pinned replay after a later version exists, timed transaction ownership through the session boundary, late relationship failure, and simulated commit acknowledgement loss.

The full default suite passed 854 tests with two skips and SQLAlchemy warnings treated as errors. The skipped cases were opt-in PostgreSQL verification and unavailable Windows symbolic-link creation. `pip check` passed.

### Task 7.7 live verification and closure

Both authorized live runs passed on port 55433. Synthetic verification exercised exact producer lineage, replay after an explicit append and late failure rollback. Mold-Tek runtime and benchmark validation each persisted 875 results and 1,779 participant relationships before rollback. Runtime created 404 version-1 financial records and the benchmark reused the same IDs. Both runs confirmed revision 003, all 18 application tables empty after rollback and verified retained managed PDFs. All five Task 7.7 subtasks are complete at their implemented MVP scopes. Independent committed financial contention and network-level commit acknowledgement loss remain unverified. [Financial verification and Task 7.8 handoff](financial_verification.md)

### End-to-end workflow

Task 7.10 consolidates the verified public services for document registration, ingestion, extraction, explicit multi-input validation, materialization and retrieval. It records the exact capture and receipt required to resume each stage independently. [Persistence integration and Task 8 contract](persistence_integration.md)
