# Task 7.3.1 · PostgreSQL schema review

## Task 7.3.2 resolution

The final design approves the original 13 tables plus five core additions: `financial_extraction_runs`, `validation_runs`, `validation_run_inputs`, `validation_results` and `validation_result_records`. The 18 core tables are specified in the final data dictionary. `financial_review_events` is the planned nineteenth table. An external identity registry remains deferred. The original analysis below records how those decisions were reached. Where details differ, use the final design. [Final database architecture](database_design.md)

- Assemblies own immutable JSONB drafts keyed by extraction execution and source cell. Validations own ordered inputs and batch-specific observation results. A participant's composite key pins the exact batch, input and cell, and its basis FK pins the observation bundle containing the evaluated interpretation. Current v1 participants evaluate extraction drafts, with optional financially materialized version links reserved for an evaluator that actually accepts them.
- Materialization is a controlled, expected-head operation using a source-cell lock. Independent executions and identical replays cannot advance the financial version chain. Every core materialized version stays `needs_review`. Authorized decisions, revocations and certified reads depend on the deferred ledger and writer.
- Company binding requires separately reviewed provenance. Matching names, reported identifiers and document associations remain evidence only. Intended-use restrictions remain independent of approval and source selection.
- Each execution layer has its own caller request UUID and canonical fingerprint. A validation execution writes its accepted and rejected input dispositions, results and participants together. The migration dependency cycle is resolved by installing producer FKs after the validation tables exist.
- Full evidence replay for new native writes requires capture at the evaluation boundary. Prior artifacts retain their recorded outcomes and exact operand values, with unavailable inputs explicitly unknown. None of the core schema changes the prior baseline or authorizes a Mold-Tek observation.

## Executive summary

Keep the 12 proposed source tables. Extend `financial_records` for lossless interpretation and immutable version lineage. Add execution identity for financial assembly and validation, durable cross-report finding links, and a separate ledger when authorized review is implemented. The 13-table proposal covers the original ingestion inventory and key financial values. Its gaps concern independent replays, the evidence behind automated checks, and who can authorize a financial version for use.

**Implemented today.** Ingestion, draft assembly, validation, and readiness return typed Python results and JSON. The database package provides a synchronous engine, sessions, explicit transactions and a read-only connectivity check. Readiness never grants approval.

**Existing proposal.** The 13 tables and managed source storage are described in the database design. The recommendations below are for human review before ORM or migration work. [Database design](database_design.md) · [Financial pipeline](financial_pipeline.md) · [Financial validation](financial_validation.md) · [Financial taxonomy](financial_taxonomy.md) · [Financial findings](financial_findings.md) · [Known limitations](known_limitations.md) · [Future improvements](future_improvements.md)

## Audit of the proposed 13 tables

Generated database IDs own relationships. Retain original source keys and serialization ordinals independently.

| Table | Verdict and upstream mapping | Required change or enforcement |
|---|---|---|
| `companies` | Sufficient for a minimal company master. `EntityScopeDecision` supplies reported and legal names, corporate identity number and report-backed findings. `CompanyBinding` supplies the proposed internal company ID, identifier and evidence. | Keep legal name nonblank and nonunique. Store source claims and binding evidence in validation until a master identity policy is approved. Require an internal company FK for accepted bindings and approved versions. Verify issuer, authority and identifier jurisdiction in the service. |
| `documents` | Sufficient. Decode `PDFDocument.file_id` from hex into the content digest. File length and storage locator are writer inputs. The original path and observed PDF metadata belong to the attempt. | Keep unique hash and locator, 32-byte hash, positive length. Verify bytes and length against the immutable managed PDF. One document can have multiple attempts. Revised bytes receive a new digest. |
| `company_documents` | Sufficient for curated associations. Current pipelines supply no authoritative issuer link or supersession. Source-set entity resolution is independent of this relationship. | Retain composite PK and same-company predecessor FK. Check no self-reference locally and longer cycles and revision evidence in the writer. Candidate reclassifications and comparative differences grant no revision authority. |
| `ingestion_runs` | Sufficient for `IngestionResult`: source path, document, status, ordered stages, typed errors, metrics and page count. Native ingestion JSON has no schema version, build ID, request key or absolute execution times. | Capture these at the boundary, using an adapter version for ingestion serialization. Legacy metadata stays unknown where unavailable. Preserve error code, stage, exception type, message and optional page/block references. Require a document and positive page count for a loaded PDF; keep failed attempts with no document. Keep financial and validation attempts separate. |
| `run_pages` | Sufficient. `PDFPage.page_number` and text map directly; `needs_ocr` is serialized from the whitespace check. | PK `(run_id,page_number)`, positive one-based number, allow empty text. Validate loaded page coverage against the run and preserve Python whitespace semantics if recomputing the flag. |
| `statement_sets` | Sufficient for `FinancialStatementSet` and ordered `ReportingScopeEvidence`: key, entity, reported end, scope, ambiguities, and each excerpt's page, text, kind, strength and claim. Implemented set keys now flow through detections and extracted statements. | Require a unique run-scoped key for new writes. Preserve raw period text where a date projection loses it. Resolve evidence pages in the same run. Leave company FK empty unless separately verified. Keep validation's resolved scope separate. Archive keyless legacy payloads until an explicit backfill or re-extraction is approved. |
| `statements` | Mostly sufficient for `FinancialStatement`: source key, type, reported scope/entity/end, source pages, continuation pairs and warnings. Resolve `document_id` through the run. | Keep run/set composite FK and ordinal uniqueness. Validate document hash, each page, continuation adjacency and applicability, and source-key resolution within its true parent. Preserve source period text when needed. Never infer set ownership from date, scope or page. |
| `statement_detections` | Sufficient if the linked statement remains optional. `StatementDetection` contains page, type including notes, scope, heading, body, scope excerpts, ambiguity and set key. It has no direct statement ID. | Keep run/page, run/set and optional same-run/set/statement FKs. Preserve detection order. Leave notes-only and ambiguous associations unlinked. Validate page and type correspondence before recording any link. |
| `table_blocks` | Sufficient for `TableBlock`: key, page, method, rotation, bounds, ordered headers, currency/unit fragments, raw words, rows, warnings and excluded `NonfinancialLine` evidence with reasons. | Preserve failed blocks. Keep same-run statement and page FKs, legal rotation and finite ordered bounds. The writer verifies that the source page is listed by the statement and validates nested evidence shapes. |
| `table_rows` | Sufficient for `FinancialRow`: key, raw text, bounds, kind, ordered label fragments, indentation, note reference and warnings. Account hierarchy is derived during assembly. | Keep block FK and ordinal uniqueness. Validate finite indentation and rectangle order. Preserve raw label and note formatting. Check source-key uniqueness wherever needed to resolve a target. |
| `table_columns` | Sufficient for `FinancialColumn`: block-local key, role and optional `SourceText` period header. Verified dates and current/comparative designation are derived. | Keep block-scoped key uniqueness and pair header text and bounds. Retain continuation-derived headers as evidence without editing the original column. |
| `table_cells` | Mostly sufficient for `FinancialCell` plus optional `ValueEligibility`. Keep token, raw status, optional bounds, nullable eligibility and ordered reasons/indicators. | Keep unique row/column position and same-block composite FKs. Verify status/text/bounds rules against fixtures before DDL. Preserve empty text if emitted, explicit zero, dash, absent eligibility and decisions with empty reason arrays. Column role and slot accounting require writer checks. Nonvalue cells stay in the source hierarchy. |
| `financial_records` | Partial. Existing columns cover most of `FinancialValue` and basic date/account/source joins. `FinancialObservation` and `ReportingPeriod` also carry mapping state, original label and entity, category path, unresolved fields, ambiguity, period header, column context and instant role. | Retain those fields in projections or versioned payloads with original review reasons and `value_origin`. Keep exact amounts, scale, unit multiplier and normalized unit. Derive page and statement from the cell; preserve the non-derivable `FinancialSource` evidence, note and header citation. Link each version to its assembly and, where applicable, producing validation result. Preserve complete original drafts and enriched candidates. Append a new version when an authorized decision changes its review state. |

### Source and extraction mapping

- Resolve `CellIdentity` and cell-depth `ValidationTarget` through the selected ingestion run, document hash, set key, statement, block, row and column keys. Page number and bounds corroborate the reference. Compare any supplied `ingestion_run_id` against the selected attempt. Validate the hierarchy at the target's actual depth. A document, set, statement, block, row or column reference may lack a cell.
- Persist one `FinancialPipelineResult` envelope per assembly invocation. Its ingestion reference points to source rows. Preserve the financial stage, schema version, timings, reused-ingestion flag, terminal status and pipeline errors. Keep `RecordExtractionResult.summary` and `by_statement_type` independently of ingestion metrics.
- Keep each `AssembledRecord` as an immutable source-linked draft snapshot, including the full `FinancialObservation`, `AccountMappingDecision`, `FinancialParsingResult`, `PeriodResolution`, scope evidence and block warnings. Mapping retains candidates, selected account and taxonomy snapshot, context (including neighboring headings and category path), input evidence, method and reason. Parsing retains token, extraction status/eligibility, amount and scale, sign notation, grouping method, unit marker and reasons. Period resolution retains header, column location, original endpoints, continuation reference, supplied fiscal evidence, method, status and reasons.
- Preserve ordered `ExcludedCell` and `AssemblyFailure` dispositions and reasons in the extraction snapshot with resolvable cell references. Every value slot belongs to exactly one extraction disposition per completed assembly. Keep failed, excluded and later withheld observations distinguishable. A skipped assembly has null output. An evaluated assembly can have an empty record list and nonempty exclusions.
- Schema v1 encodes decimals as exact strings and dates as ISO strings. Preserve those encodings, raw tokens and scale in evidence. Use finite unconstrained `numeric` and `date` for projections. JSONB retains array order and decimal strings and can reconstruct semantic JSON. File-byte fidelity requires an archived artifact with its own digest. [PostgreSQL JSON types](https://www.postgresql.org/docs/18/datatype-json.html)

## Recommended additions

| Table | Decision, keys and role |
|---|---|
| `financial_extraction_runs` | **Add.** `extract_from_ingestion()` can independently assemble the same ingestion output. Store a PK, request UUID and fingerprint, optional ingestion FK for failures with no typed ingest, status/build/contract versions, timestamps and versioned envelope/disposition JSONB. Identify each immutable draft in this snapshot by source cell. This lets an assembly replay exist without changing the financial record head. |
| `validation_runs` | **Add.** PK and unique request UUID, request fingerprint, build and contract versions, policy manifest, timestamps, terminal and comparison status, and ordered stage/metrics/warning/error JSONB. Store effective evidence inputs and override provenance. The v1 result doesn't serialize the full `ValidationInputs`; capture these at invocation for new writes. |
| `validation_run_inputs` | **Add.** PK `(validation_run_id,input_ordinal)`; ordered membership with an FK to the exact financial extraction invocation and through it the ingestion. Keep the failed-input disposition and sanitized locator when extraction produced no result. Avoid an independent, potentially contradictory ingestion FK. |
| `validation_results` | **Add, with bounded result families.** PK and run FK, family, run-scoped logical key and ordinal, indexed outcome/rule where useful and versioned JSONB. Families cover observation evidence bundles, entity decisions, comparison groups, pairs, withheld/repeated references, reclassification candidates and individual reconciliations. Entity or observation results can have set or cell FKs. A multi-report finding has no required single ingestion FK. |
| `validation_result_records` | **Add.** PK `(result_id,role,ordinal)`; a bridge for evaluated observations, group members, left/right values, operands and reported result. Use run-scoped composite FKs to the result and input, a cell FK and, when an existing financial version was evaluated, a same-cell composite FK to its exact record ID. For a draft evaluated directly from the current Python extraction output, `(input_ordinal,cell_id)` resolves the immutable draft in the extraction snapshot. Verify that the stored numeric evidence corresponds to the interpretation used. Resolve JSON draft membership in the service, or promote drafts to dedicated rows if that FK becomes necessary. Missing operands can be represented without participant links. |
| `financial_review_events` | **Justified when authorized review is implemented.** Append-only event with PK, unique decision request key, action, authenticated actor, decision time, reason, policy version, evidence, exact prior and resulting record IDs and primary validation result. Use same-cell composite FKs and unique resulting version. The controlled writer enforces transitions and authority atomically. |
| `company_identity_evidence` | **Defer.** Current claims and contradictions belong to report-specific results. Preserve them in JSONB and use an internal company FK for an accepted binding. A separate identity registry is justified when reviewed external identifiers and their verification, expiry or revocation are reused across runs. |

### Validation contracts and destinations

| Upstream contract | Fields and destination |
|---|---|
| `ValidationPipelineResult`, `StageResult`, `PipelineError`, `PipelineMetrics` | Run, ordered inputs and results. Preserve execution and comparison statuses, stage ordering and timings, warnings, errors, and outcome/issue/blocker/readiness metrics. Distinguish null from an evaluated empty output. Partial runs retain completed results and skipped dependent stages. |
| `ValidationInputs`, `DocumentEvidence` | Run manifest with versioned array encoding for target-keyed maps. Retain unit/entity/fiscal overrides, account attestations, company bindings, layouts, revisions, use restrictions and comparison labels. An absent override permits automatic collection; an explicit empty override replaces it. Capture build and versioned taxonomy, fiscal/unit/normalization rules, reconciliation rules and readiness policy, including `financial-review-v1`. Where code has no policy version, retain build ID plus a rule snapshot or fingerprint. Mark unknown legacy metadata explicitly. |
| `ValidationTarget`, `ValidationEvidence` | Typed source anchor where available, plus evidence JSON with full target depth, original/resolved target, authority/basis, kind, method, verbatim excerpt, page, box, explanation and claim. Validate source ownership for supporting, conflicting, contextual and excluded evidence alike. |
| `AccountContextDecision`, `AccountContextEvidence` | Observation evidence includes account, status, reason and independently supplied attestations. Keep separate from assembly's account mapping, even when the mapping found a recognized account. |
| `EntityScopeDecision`, `EntityScopeEvidence`, `CompanyBinding` | Set result preserves reported and legal name, identifier, original and resolved perimeter, independent entity/scope outcomes, evidence for and against each decision, contextual/excluded evidence and affected targets. Observation readiness carries the verified internal binding or its absence. Standalone verification can coexist with contradictory subsidiary disclosure and a disclosure-use restriction. |
| `FiscalPeriodDecision`, `FiscalDeclaration`, `FiscalColumn` | Observation evidence preserves original/resolved dates and headers, verification status, explicit/derived method, convention, conflicting and supporting evidence, and reasons. Preserve period kind, current/comparative context and opening/closing/snapshot role. |
| `CurrencyUnitResolution`, `UnitDecision`, `UnitDeclaration` | Observation evidence preserves independent currency, unit and convention decisions, values, methods, multiplier, candidates, support and conflicts, addressed and remaining reasons. Keep declaration scope, metric, source locality, continuation and currency-only distinctions. |
| `NormalizationDecision`, `NormalizationTrace` | Observation evidence preserves raw token, status, full normalized value, method, convention, exact factor and display increment, selected currency/unit/convention evidence and unresolved reasons. A materialized record must match these projections. Replay with exact decimal arithmetic. Fiscal incompleteness leaves the successful trace intact. |
| `ComparativeAnalysis`, `CandidateGroup`, `Comparison`, `ComparativeValue`, `Comparability`, `RevisionEvidence`, `ReclassificationCandidate` | Batch findings retain economic key, group membership including singletons, left/right source/disclosure context, values and differences, pair relationship, withheld reasons, repeated references, revision evidence and hypothesis links to groups and pairs. Persist source-derived finding IDs and historical display labels separately. An economic key is a grouping index and allows several source observations. |
| `ReconciliationRule`, `ReviewedLayout`, `StatementContext`, `SelectedInput`, `ReconciliationResult`, `ObservationReconciliation` | Store each instance's rule snapshot, source statement/run and period context, outcome, selected operands and coefficients, raw tokens/bounds, reported scale, factor and increment, expected/reported values, residuals, tolerance, unit, missing/ambiguous terms and reasons, layout/rounding evidence, and resulting observation checks. Keep participant references in selection order. No synthetic zero for missing values. |
| `ApprovalDecision`, `ValidationResult`, `ValidationCheck`, `ValidationPolicy`, `UseRestriction` | The observation bundle preserves original draft reference, enriched interpretation, review outcome, review requirement and method, binding, policy version, blockers and use-specific restrictions with reason, finding ID, evidence and target. Store ordered checks with rule, dimension, description, blocked uses, outcome, reason, evidence and execution-error flag. Preserve passed, failed, unresolved, not applicable and not evaluated independently. V1 omits `review.original` because the draft is included under the document extraction. Persist its exact reference. |

Use relational columns for lineage, identity, frequently filtered outcomes, dates and exact numeric projections. Use versioned JSONB for nested evidence and seldom-queried stage details. Separate tables for each check dimension, evidence excerpt, operand value, policy or restriction would add joins without a demonstrated independent lifecycle. Promote keys or predicates to relational fields when repeatable queries or stronger FK enforcement justify the write and migration cost. At import, handle strings outside PostgreSQL's UTF-8 text/JSONB representation and values beyond its numeric bounds explicitly. Preserve the original artifact and report an import exception if lossless projection cannot be performed. [PostgreSQL JSON types](https://www.postgresql.org/docs/18/datatype-json.html)

### Batch identity and record lineage

One document can be ingested many times, one ingest can feed many assemblies, and one assembly can join many validation batches. The current validator rejects duplicate successful content identities within a batch. The database should preserve separate attempts across batches. Comparing two attempts of the same PDF in one batch would require a new upstream contract. The validation output filename is content-derived and can coincide across distinct executions. Retry keys identify the same attempt; a matching fingerprint confirms its ordered inputs, evidence, policy/build and material write intent. An intentional rerun receives a new key. Preserve timing alongside, with separate semantics from request inputs.

Write each execution and its results atomically after its input snapshots are durable. For the current in-memory pipeline, the immutable extraction draft is the observation input and the observation result stores its batch-specific enriched interpretation. Pair and equation amounts reference those same participants and preserve their exact batch-specific values. Resolve group and reclassification references against finding keys unique within the same batch, and compare the stored pair or operand values with the observation results used by the specific instance. If an enriched interpretation is explicitly promoted to `financial_records`, append a same-cell version tied to its producer result. A replay alone does not supersede the head. For an authorized decision, verify that the assessed interpretation matches the exact version being reviewed. A new version and its event commit together.

```mermaid
erDiagram
    COMPANIES ||--o{ COMPANY_DOCUMENTS : associates
    DOCUMENTS ||--o{ COMPANY_DOCUMENTS : participates
    DOCUMENTS o|--o{ INGESTION_RUNS : supplies
    INGESTION_RUNS ||--o{ RUN_PAGES : captures
    INGESTION_RUNS ||--o{ STATEMENT_SETS : detects
    COMPANIES o|--o{ STATEMENT_SETS : optionally_links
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
    TABLE_CELLS ||--o{ FINANCIAL_RECORDS : anchors
    COMPANIES o|--o{ FINANCIAL_RECORDS : identifies
    FINANCIAL_RECORDS o|--o| FINANCIAL_RECORDS : supersedes
    INGESTION_RUNS o|--o{ FINANCIAL_EXTRACTION_RUNS : feeds
    FINANCIAL_EXTRACTION_RUNS ||--o{ FINANCIAL_RECORDS : originates
    FINANCIAL_EXTRACTION_RUNS o|--o{ VALIDATION_RUN_INPUTS : supplies
    VALIDATION_RUNS ||--o{ VALIDATION_RUN_INPUTS : receives
    VALIDATION_RUNS ||--o{ VALIDATION_RESULTS : emits
    STATEMENT_SETS o|--o{ VALIDATION_RESULTS : anchors_entity
    TABLE_CELLS o|--o{ VALIDATION_RESULTS : anchors_observation
    VALIDATION_RESULTS o|--o{ FINANCIAL_RECORDS : supplies_interpretation
    VALIDATION_RESULTS ||--o{ VALIDATION_RESULT_RECORDS : involves
    VALIDATION_RUN_INPUTS ||--o{ VALIDATION_RESULT_RECORDS : scopes
    TABLE_CELLS ||--o{ VALIDATION_RESULT_RECORDS : anchors
    FINANCIAL_RECORDS o|--o{ VALIDATION_RESULT_RECORDS : pins_version
    FINANCIAL_RECORDS ||--o{ FINANCIAL_REVIEW_EVENTS : prior_version
    FINANCIAL_RECORDS ||--o| FINANCIAL_REVIEW_EVENTS : resulting_version
    VALIDATION_RESULTS ||--o{ FINANCIAL_REVIEW_EVENTS : informs
```

The review edge identifies the primary observation assessment. Additional finding citations can be resolved references in the event evidence. Optional ingestion and extraction edges allow failed input attempts.

## Data integrity and certified reads

| Mechanism | What it enforces |
|---|---|
| Primary keys | Durable identities, input and participant ordinals, and one row per source cell position with a unique row/column pair. |
| Foreign keys | Existence of source, execution, company, finding and version references. Restrict deletion of referenced evidence and history. |
| Composite foreign keys | Same-run page/set references, same-block rows and columns, same-cell predecessor and event versions, same-validation-run participant input/finding references where both sides expose scope. |
| Unique constraints | Content hash and managed locator, request UUID per execution layer, scoped source keys, per-cell version ordinal, one successor per predecessor and one event per resulting version. |
| Row-local checks | Legal status/role/method codes, positive ordinals, nullable field pairs, finite numbers and ordered coordinates, positive factors, date ordering, instant-role compatibility and JSON shapes. Guard required fields explicitly since SQL CHECK accepts unknown. |
| Transactions and permissions | Atomic snapshots and review event/version pairs. Lock a stable cell or lineage row before checking and advancing its head. Restrict source/history updates and review writes through grants and a controlled service. Match retry fingerprints before returning an existing attempt. |
| Persistence service | Validate source slot coverage, parent containment, page and continuation evidence, exact version and batch participation, approved actor/evidence, taxonomy/metric compatibility, trace replay, comparative context and reconciliation applicability. |

Ordinary row-local CHECK constraints cannot inspect whether a referenced column is a value column, whether all pages in a JSON array belong to the run, whether the version chain is contiguous and acyclic, whether a finding has the correct participant roles, or whether an approval event and version agree. Composite FKs can enforce exposed key relationships; validations involving a traversal, aggregate or changing state need the writer, transaction locking where applicable, or a separately designed database mechanism. [PostgreSQL constraints](https://www.postgresql.org/docs/18/ddl-constraints.html)

The authorized review transaction rechecks the current version, evidence authority and applicable policy. Row checks require a mapped account, known scope, valid reporting window, finite values, and appropriate verified currency, units and conventions. The service joins the cell and verifies eligible reported/zero status and the raw token and geometry, verifies the company binding, then evaluates all required rules and explicit exemptions. Keep restricted uses separate from the record's approval status. Calculation certification cannot implicitly authorize comparison or disclosure. Rejections and later changes preserve historical rationales. An automated `approval_ready` report cannot generate a human decision.

Certified queries start with explicit source runs, rank **all** versions per cell by descending version number, then apply approval, authorized-event and use filters to the head. Apply account or period filters after ranking when those fields can change across versions. A newer withheld or rejected head suppresses the prior approved version. Cross-report source preference requires separate evidence and policy.

## Saved baseline reconciliation

These are previously measured results. This review inspected saved payloads and the scorecard alongside evaluation scripts and fixtures. It did not rerun the PDFs, pipeline stages or live database tests.

| Prior measure | Saved evidence and retention |
|---|---|
| 2 reports, 400 pages, 8 primary statements, 20 table blocks | 198 and 202 pages, four extracted primary statements and ten blocks per report. Keep statement detections as a distinct population. |
| 1,018 original value slots, 404 eligible, 614 excluded | 567 and 451 slots, 205 and 199 eligible, and 362 and 252 excluded, with zero assembly failures. Preserve nonnumeric and excluded equity slots and distinct reason codes. |
| 404 normalized, 385 verified periods and 19 incomplete | Runtime and benchmark both retain 404 traces. Incomplete evidence consists of 15 borrowing movement starts and four opening reference dates. Retain normalized amounts with these blockers. |
| 4 comparative discrepancies | 287 groups and 101 pairs, including 97 agreements and four discrepancies, two reclassification candidates and zero confirmed revisions/restatements. Keep pair values, versions and evidence. |
| 60 reconciliation instances | 38 exact, one within supported tolerance, 13 missing, four unresolved-period and four not applicable. Retain outcomes with missing operands or no participants. The rounding-compatible residual is separately traceable from the comparative discrepancies. |
| 404 withheld, 0 approved | Runtime records 404 unresolved account contexts. The curated benchmark resolves 29 and leaves 375 unresolved. Both lack verified internal company bindings, with 404 withheld outcomes, eight comparison restrictions and two disclosure restrictions. Benchmark and runtime finding labels can differ. |

The earlier extraction's 262 incomplete period readings precede the fiscal verification that leaves 19 gaps. Task 6.7 reports 260 nonparticipants as not applicable at the reconciliation assessment layer. Unified readiness distinguishes 252 not evaluated and eight metric exemptions at its gate. Preserve separate instance, participation, check and readiness counts. The evaluator checks payload parity and determinism excluding timings. Synthetic fixtures exercise missing reports, partial execution, substituted source, exact decimal serialization, shared-period discrepancies, reconciliation tolerance and readiness without human approval. The baseline covers one issuer and does not resolve the documented EPS note limitation. [Unified validation evaluation](financial_validation.md#two-report-evaluation) · [Known limitations](known_limitations.md)

## Migration sequencing proposal

1. Approve source key scope and import semantics. Build the source tables first. Test semantic round trips and page/statement/block/slot counts independently of embedded metrics. Exercise failed, partial, notes-only and legacy keyless inputs.
2. Add assembly execution snapshots and immutable record versions. Validate exact amount and scale replay, source lineage and disposition coverage. Capture execution, policy and build metadata for new writes.
3. Add validation batch membership, findings and participant links. Import separate runtime and benchmark snapshots. Verify partial batches, retry conflicts and cross-report finding reconstruction with the exact versions or immutable draft references.
4. Introduce authorized review events and certified queries after approval of actor identity, privileges, transitions and intended-use rules. Verify current-head concurrency, stale assessments and supersession. Begin historical imports with the saved drafts and zero approval events.
5. Use the synchronous `transaction()` boundary for each future atomic operation. Use a separately controlled migration owner and an identified test database. The current shared local owner and read-only integration fixture only establish connection behavior. [Database setup](database_setup.md)

## Decisions raised by the original audit

- Approve the proposed execution, finding and participant tables, including JSONB draft snapshots with optional version links. Decide when an assessed candidate becomes a materialized version and who may promote it.
- Confirm scoped source keys and the legacy policy, including absent statement-set keys, unknown policy metadata and whether original JSON bytes need archival.
- Define issuer identity authority, identifier jurisdiction and verification lifecycle. Decide when reusable master bindings justify a separate history.
- Define authorization, rejection/revocation transitions, restriction overrides, policy rechecks and whether newer validation can invalidate previous certification.
- Approve the fingerprint inputs and evidence encoding. Decide whether a concrete query workload justifies relational projections for dispositions, operands, rule checks or restrictions.
- Set cross-report source preference and disclosure policies while preserving the underlying conflicts and competing values.
