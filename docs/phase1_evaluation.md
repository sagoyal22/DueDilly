# Phase 1 evaluation and closure

Phase 1 is complete at the implemented MVP scope and ready for Phase 2 design. DueDilly can trace a managed PDF through extracted cells, draft financial observations, validation findings, versioned records and provisional financial analysis.

## Completion matrix

| Task | Completed MVP scope |
| --- | --- |
| 1 | Project and local development foundation |
| 2 | PDF loading, document identity, page text and page diagnostics |
| 3 | Financial statement detection, classification and scope evidence |
| 4 | Table extraction, cell geometry, value eligibility and ingestion orchestration |
| 5 | Financial records, 117 canonical accounts, exact amount parsing, reporting periods and source-anchored extraction evaluation |
| 6 | Entity/scope, period, currency and unit verification, normalization, comparison, reconciliation and review readiness |
| 7 | Managed storage, PostgreSQL schema and migrations, sealed ingestion and financial persistence, transactions, versioned reads and citations |
| 8 | 31 registered metrics, 21 executable with sufficient evidence, 10 unsupported or dependency-blocked, 12 risk rules and integrated provisional analysis |
| 9 | Regression coverage audit, saved-evidence cross-checks, final offline suite and Phase 2 handoff |

## Verification and coverage inventory

The final default offline suite reported **993 passed, zero failed and two skipped** with SQLAlchemy warnings treated as errors. The skips were opt-in local PostgreSQL integration and unavailable Windows symbolic-link creation. `pip check` passed. The audit found no critical defect requiring a correction or a new regression case. These totals count test cases. The source evaluation below uses its own denominators.

```powershell
.\.venv\Scripts\python.exe -m pytest -q -rs -W error::sqlalchemy.exc.SAWarning
.\.venv\Scripts\python.exe -m pip check
```

| Area | Offline unit, integration or synthetic coverage | Saved evaluation or recorded live evidence |
| --- | --- | --- |
| PDF ingestion and document identity | Loader failures, page metadata, deterministic digest/length and ingestion orchestration in `test_pdf_loader`, `test_document_identity`, `test_pipeline` and `test_managed_ingestion` | Two Mold-Tek ingestion graphs and verified retained managed originals. [Ingestion verification](ingestion_verification.md) |
| Statement detection | Supported headings, continuation, conflicting scope and misleading contents in `test_statement_detector` | Eight primary financial statements in saved ingestion and live retrieval. [Ingestion verification](ingestion_verification.md) |
| Table extraction | Ruled and coordinate-based extraction, rotation, alignment, failed blocks and status categories in `test_table_extractor` | Saved layout experiment and 33 independently sampled anchors. [Extraction evaluation](financial_evaluation.md) |
| Account mapping | Taxonomy, ambiguous labels, competing headings, EPS and block context in `test_account_mapper` and `test_record_extractor` | Source-anchored checks cover 29 expected drafts and 18 contextual cases. [Extraction evaluation](financial_evaluation.md) |
| Amount parsing | Decimal precision, signs, grouping and missing versus explicit zero in `test_value_parser` and `test_financial_records` | Exact parsed amount and reported scale agreed at 29 judged anchors. [Extraction evaluation](financial_evaluation.md) |
| Reporting periods | Instant/interval, opening/closing and conflicting fiscal evidence in `test_period_resolver` and `test_fiscal_periods` | Saved fiscal-period evaluation and 385 verified periods with 19 incomplete. [Financial verification](financial_verification.md) |
| Currency and unit normalization | Evidence scope, scaling, missing/conflicting declarations and Decimal output in `test_currency_units` and `test_normalizer` | Saved currency and normalization assessments with both Mold-Tek modes. [Financial validation](financial_validation.md) |
| Comparative and reconciliation validation | Discrepancy lineage, tolerance, incompatible evidence and readiness in `test_comparative_analysis`, `test_reconciliation`, `test_validation_pipeline` and `test_approval` | Saved comparative, reconciliation and approval notebooks, with findings and participants also verified live. [Financial verification](financial_verification.md) |
| Managed storage | Atomic publication, guarded reads, duplicate identity, association, retries and exact recovery in storage, registration, lifecycle and integrity tests | Live rollback-only lifecycle and integrity, plus committed document-registration contention. [Storage verification](managed_storage_verification.md) |
| PostgreSQL schema and migrations | ORM metadata, SQL compilation, dependency order and admission checks in schema and migration tests | Live seven-stage migration round trip, catalog parity and positive/negative constraint fixtures. [Migrations](database_migrations.md) |
| Ingestion and financial persistence | Sealed ingestion, exact cell mapping, producer checks and graph rollback in persistence and verifier tests | Both synthetic and Mold-Tek rollback-only modes, including replay and version append in the synthetic financial run. [Financial verification](financial_verification.md) |
| Transactions, idempotency and version history | Scoped uniqueness, request identity, expected-head checks, unchanged replay, late rollback and reconciliation in persistence and graph tests | Committed registration contention verified independently. Ingestion and financial replay exercised in rollback-only fixtures. [Transaction audit](transaction_idempotency_audit.md) |
| Queries and source evidence | Latest-head selection before mutable filters, historical pins, keyset pages, citations and producer joins in `test_financial_queries` and `test_financial_evidence` | Current records, exact citations/producers, synthetic historical retrieval and ten cached query plans on PostgreSQL. [Query verification](financial_query_verification.md) |
| Operand resolution | Exact versions, explicit pins, alternatives, compatibility and analytical restrictions in `test_operand_resolution` | Saved runtime and benchmark selection evaluated separately. [Operand resolution](financial_operand_resolution.md) |
| Financial calculations | Four category suites exercise known Decimal results, invalid denominators, unavailable inputs and formula-specific evidence | Four independently checked Mold-Tek draft results in separate runtime replay and benchmark modes. [Calculation guide](financial_calculations.md) |
| Derived metric dependencies | Recomputation, forged arithmetic, period incompatibility and propagation of missing/restricted inputs in cash flow and analysis evaluation tests | Integrated saved evaluation reported dependent gaps rather than fabricated values. [Integrated evaluation](financial_analysis_evaluation.md) |
| Trend and risk | Percentage versus percentage points, consecutive-period rules, thresholds, blocked evidence and retained lineage in `test_financial_trend_risk` | Two evaluated risk rules after the source-backed runtime replay. [Trend and risk rules](financial_trend_risk_analysis.md) |
| Integrated analysis | Dispatch, partial completion, zero coverage, source and producer IDs, deterministic replay, mode mismatch and safe adapter failure in `test_financial_analysis_evaluation` | Saved replay and benchmark assessment. The database-backed orchestration has offline adapter coverage only. [Integrated evaluation](financial_analysis_evaluation.md) |
| Source-backed account context | Bounded fragments, page ownership, misleading/duplicate context and ambiguity rejection in analysis evaluation and approval tests | Eight attested revenue or operating cash cells passed the existing validator during a new offline replay. [Source context audit](financial_analysis_evaluation.md#mold-tek-source-context-audit) |

The cross-component audit traced exact lineage and current versus historical version selection from persistence through the read contracts into operand resolution. Existing tests check source and producer mismatches, exact Decimal serialization, separation of missing and zero, incompatible financial dimensions, preservation of alternatives, and retry and rollback behavior. Formula tests recompute derived inputs and reject altered results. Approval and pipeline tests cover draft state, blocked uses and benchmark input boundaries. The evaluator rejects a mismatched evidence-mode bundle and reports zero calculations explicitly.

Synthetic ground truth includes revenue falling from 100 to 90 (−10%), margin falling from 20% to 15% (−5 percentage points and −25% relative), and free cash flow conversion of 87.5% from 70 free cash flow and 80 net income. Those cases verify defined behaviors. A manually annotated Mold-Tek extraction sample matched 29 expected drafts, with 13 of 14 source-note references retained. The sample covers two reports from one issuer and cannot establish corpus-wide accuracy. [Independent source evaluation](financial_evaluation.md)

## Consolidated Mold-Tek evaluation

The original baseline comprised two reports, 400 pages, eight financial statements, 20 table blocks and 1,490 cells. The cells included 404 eligible value slots, 614 ineligible value slots and 472 label/note cells. All 404 observations link to original eligible cells. There were 385 verified and 19 incomplete reporting periods, four unresolved comparative discrepancies, two potential reclassification candidates, 60 reconciliation findings per mode and zero approved financial observations.

The source-backed replay passed eight existing context checks, four for revenue and four for operating cash flow. Runtime coverage moved from **0/31** to **1/31** without explicit operand pins and **2/31** with pins. The benchmark-assisted mode produced **2/31** with its own pins. Two runtime replay risk rules were evaluated and did not trigger, one remained restricted and nine lacked sufficient evidence.

| Mode | Draft result | Exact offline pins and source |
| --- | ---: | --- |
| Runtime replay, revenue growth | 11.83282721409988640943900919717123% | 266, FY25 PDF p. 149 `p149:b1:r2/value_1` and 62, FY24 PDF p. 145 `p145:b1:r2/value_1` |
| Runtime replay, operating cash flow margin | 14.13200180822290903747966901124713% | 348, FY25 PDF p. 152 `p152:b1:r24/value_1` and revenue pin 266 |
| Benchmark-assisted, basic EPS growth | −9.217737917289486796213253612356751% | 306, FY25 PDF p. 149 `p149:b1:r27/value_1` and 102, FY24 PDF p. 145 `p145:b1:r27/value_1` |
| Benchmark-assisted, asset turnover | 0.8895173302671769565119135465036089× | Revenue pin 266, opening assets 33, FY24 PDF p. 144 `p144:b1:r22/value_1`, and closing assets 238, FY25 PDF p. 148 `p148:b1:r22/value_1` |

The closure check joined each saved validation target, review target and interpretation to its raw ingestion cell by document digest, set, statement, block, row and column, and checked page, geometry and eligibility. The listed pins are one-based saved validation observation identities scoped to their modes. They represent offline fixture producers. The live financial/query verification separately established exact persisted producer relationships. Report digests begin `ba467f889c84` (FY24) and `b5eafe3bbbac` (FY25). Independent rational arithmetic on the cited source amounts confirmed the four existing values to 34 significant digits without invoking the production calculations. Neither benchmark calculations nor draft calculations confer financial approval. [Full source values and selection policy](financial_analysis_evaluation.md#independently-checked-calculations)

## Recorded PostgreSQL evidence

| Stage | Actual live result |
| --- | --- |
| 7.4 | PostgreSQL 18.7 passed seven migration stages at revision `003`. Catalog parity covered 18 application tables, 23 explicit indexes and both late producer foreign keys. PostgreSQL accepted 45 valid fixtures and rejected 59 intended violations. [Constraint verification](database_integrity_verification.md) |
| 7.5 | Port 55433 verified rollback-only registration, company associations, upload lifecycle and exact storage recovery. Port 55434 verified competing committed document inserts with one creation and one reuse. The committed synthetic row and managed PDF are retained; this run covered document registration. [Storage closure](managed_storage_verification.md) |
| 7.6 | Synthetic and Mold-Tek modes verified sealed ingestion, exact source retrieval, replay and rollback. [Ingestion verification](ingestion_verification.md) |
| 7.7 | Synthetic mode verified original lineage, historical replay, explicit version append and late rollback. Mold-Tek materialized and reused 404 initial versions, with 875 validation results and 1,779 participant rows per mode. [Financial verification](financial_verification.md) |
| 7.8 | Transaction and versioning audit consolidated earlier live evidence with offline fingerprint and replay coverage. [Transaction audit](transaction_idempotency_audit.md) |
| 7.9 | Verified 404 current records, 404 citations and original producers, both validation modes, synthetic historical queries and ten representative cached plans. [Query verification](financial_query_verification.md) |

Rollback-only runs left revision `003` unchanged and all 18 application tables empty. Managed artifacts were retained. Task 9 reused those results. Independent live verification of the Task 8 database-backed evaluator remains open. The offline adapter and separately verified underlying reads suffice for Phase 1 closure.

## Remaining limitations and Phase 2 handoff

Net income and total assets still need independently supported account context. Current totals, equity, unrestricted cash, complete debt and leases, gross cash capex, COGS, gross interest and net credit-flow inputs remain missing or insufficient for affected metrics. Printed page numbers are unresolved in citation retrieval. Concurrent pagination lacks a cross-page snapshot guarantee. Independent committed ingestion, association and financial contention, network-level commit acknowledgement loss, and production-scale query performance remain unverified. Deployment still requires production storage, coordinated backup and recovery, operator-managed access controls, power-loss durability verification and append-only database permissions. Reviewed company binding and authorized financial approval remain separate requirements.

Phase 2 should reuse registered SHA-256 identity and managed PDFs; ingested page text and original geometry; statement, table, row and column keys; exact versioned financial citations and producer lineage; financial query and validation evidence interfaces; and deterministic calculators and source-backed account-context validation. Semantic retrieval can locate potential supporting text for cash restrictions, debt and leases, capex purpose and gross cash purchases, accounting policies, segment or period definitions, and notes that clarify account ownership. Treat retrieved text and model interpretations as candidate evidence. Adoption requires an exact document and source anchor, compatibility with the financial observation, the existing validation workflow and human review where required. Preserve the separation between runtime evidence and benchmark references.
