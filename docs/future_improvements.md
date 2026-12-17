# DueDilly — Future Improvements & Technical Backlog

## Fiscal evidence coverage after Task 6.4

Extend independent fixtures to issuers with interim periods, fiscal year-end changes, week-based calendars, and multiple statement sets using shared or different calendars. Add reviewed links for continuation columns when local dates are absent. Obtain source-backed opening borrowing dates and dated movement intervals before using net-debt reconciliation rows. [Fiscal period completion and verification](financial_validation.md#fiscal-period-completion-and-verification)

## Purpose

This document tracks deferred engineering improvements identified during development, experimentation, and financial data quality reviews.

The objective is to prevent premature optimization while ensuring important improvements are not forgotten.

Priority levels:
- P0 — Required before dependent financial calculations or production use.
- P1 — Important for reliability and broader MVP adoption.
- P2 — Enhancement after core functionality is established.

---

## 1. PDF Ingestion

### FI-001: Region-Level OCR Detection

**Priority:** P1  
**Component:** `pdf_loader.py`  
**Status:** Deferred

The current OCR detection mechanism identifies pages with no machine-readable text. It may miss pages containing readable headings alongside scanned financial tables.

Future improvements:
- Detect image-based regions within otherwise text-based pages.
- Identify scanned financial tables independently of page-level text.
- Introduce OCR selectively for affected regions.
- Preserve OCR confidence and source coordinates.
- Evaluate OCR accuracy on financial numbers.

### FI-002: Support Additional Document Formats

**Priority:** P2

Extend ingestion beyond PDFs to support:
- Excel financial statements.
- CSV financial datasets.
- Word documents.
- Management presentations.
- Scanned financial documents.

Maintain a consistent intermediate document representation regardless of the source format.

---

## 2. Financial Statement Detection

### FI-003: Improve Reporting Scope Resolution

**Priority:** P0 before cross-report comparisons  
**Component:** `statement_detector.py`

Historical ingestion preserves `unknown` for FY 2023–24 and standalone for FY 2024–25. Task 6.3 verifies standalone scope for both sample sets through distinct PDF declarations. The FY 2024–25 subsidiary-lending discrepancy remains open. [Reporting entity and scope verification](financial_validation.md#reporting-entity-and-scope-verification)

Future improvements:
- Expand issuer and scope patterns and benchmark multi-set and multi-company report layouts.
- Support reviewed associations for ambiguous audit opinions or shared disclosures.
- Establish registry-backed company master-data binding and analyst confirmation before production approval.

Never assume that an unlabeled statement is standalone.

### FI-004: Improve Cross-Company Generalizability

**Priority:** P1

The detector has been tested on two reports from the same company.

Future improvements:
- Test reports from different companies and industries.
- Include companies with subsidiaries.
- Include alternative accounting terminology.
- Include international reporting formats.
- Measure precision, recall, and F1 scores against independently annotated documents.

---

## 3. Financial Table Extraction

### FI-005: Reconstruct Multiline Financial Rows

**Priority:** P1  
**Component:** `table_extractor.py`

The quality review identified eight equity rows containing financial amounts without linked account labels.

These rows contain:
- 16 reported amounts.
- 48 printed dashes.

Future improvements:
- Improve spatial association of multiline labels.
- Handle labels appearing above and below financial values.
- Preserve multiple candidate associations when uncertain.
- Improve logical row reconstruction without merging unrelated accounts.
- Add regression tests based on the affected equity rows.

Unresolved records must remain ineligible for downstream numerical use until their identities are established.

### FI-006: Resolve Multi-Tier Equity Headers

**Priority:** P1; P0 before using affected equity values

Eight table blocks across both annual reports contain unresolved multi-tier headers.

Future improvements:
- Identify parent and child column headers.
- Associate reporting periods with the correct equity categories.
- Reconstruct merged and spanning header cells.
- Distinguish share capital, reserves, retained earnings and total equity where supported by source evidence.
- Preserve header hierarchy and original coordinates.

Do not use unresolved equity columns for financial calculations.

### FI-007: Improve Accounting Hierarchy Reconstruction

**Priority:** P1

The extractor currently preserves indentation and category headings but does not construct a complete accounting hierarchy.

Future improvements:
- Represent parent-child account relationships.
- Distinguish current and non-current assets.
- Distinguish current and non-current liabilities.
- Identify subtotals and totals.
- Preserve repeated account labels under different categories.
- Prevent double counting when aggregating financial values.

### FI-008: Improve Note Reference Association

**Priority:** P1

The FY 2023–24 profit and loss statement detaches Note 33 from Basic EPS.

Both FY 2024–25 balance sheet and profit and loss extractions omit the separate Material Accounting Policies reference to Note 2.

Future improvements:
- Associate detached note references with the correct financial rows.
- Capture statement-level policy references.
- Link financial statement entries to relevant financial notes.
- Preserve note references as separate evidence rather than monetary values.
- Support references spanning multiple pages.

### FI-009: Resolve Currency and Unit Encoding

**Priority:** P1 for broader layout coverage

Both Mold-Tek reports display ₹ lakhs, but PDF text extraction returns a backtick instead of the rupee symbol.

All 20 extracted table blocks retain their original unresolved-currency-or-unit warnings. Task 6.2 separately verifies currency, units and conventions for all 404 eligible observations across these two reports.

Extend the resolver with independently annotated reports from other companies, more disclosure layouts and currency conventions, explicit ownership of shared notes and rotated captions, and verified links for longer continuation chains. Investigate PDF font decoding while preserving the original extracted glyph and rendered evidence. Add a reviewed process for supplying or overriding scoped evidence before approval. [Currency and reporting units](financial_validation.md#currency-and-reporting-units)

### FI-010: Improve Warning Classification

**Priority:** P1

Current multiline warnings sometimes identify ordinary category headings rather than actual extraction errors.

Future improvements:
- Separate informational warnings from material extraction errors.
- Distinguish structural blanks from potentially missing financial amounts.
- Assign warning severity based on downstream financial impact.
- Associate warnings with affected cells, rows and tables.
- Provide actionable explanations for analyst review.

Do not treat the number of warnings as a direct measure of extraction accuracy.

### FI-011: Improve Extraction Strategy Selection

**Priority:** P2

Coordinate-based extraction performed best on the two initial Mold-Tek reports. However, its effectiveness across other document formats remains unverified.

Future improvements:
- Dynamically compare coordinate-based and ruled-table extraction.
- Evaluate competing extraction candidates.
- Support irregular financial table layouts.
- Handle variable-width and inconsistently aligned columns.
- Investigate additional document extraction libraries only when current approaches prove insufficient.

---

## 4. Financial Normalization

### FI-012: Standardized Financial Account Taxonomy

**Priority:** P0 before financial analytics

The initial reported-account catalog, financial observation models, deterministic single-row mapper, record assembly, and unified financial orchestration are implemented. The assembly stage supplies supported heading and caption context for the current layouts. The mappings below are examples. Broader context coverage and independent validation remain deferred.

Examples:
- Revenue from operations → revenue
- Property, plant and equipment → property_plant_equipment
- Trade receivables → accounts_receivable

Future improvements:
- Evaluate exact and conservative normalized text matching across independently annotated reports.
- Incorporate statement type, current/non-current hierarchy, and primary versus supporting block context. Preserve gross/net qualifiers and distinctions between expenses and cash movements.
- Preserve original account labels.
- Avoid incorrectly merging financially distinct accounts.
- Retain competing candidate codes and source evidence for analyst review when the alias and context do not establish an identity.

### FI-013: Financial Numeric Precision

**Priority:** P0 before calculations

The standalone parser now preserves finite Decimal amounts, reported scale, grouping and sign interpretation, and the distinction between zero, dash, empty, and failed extraction.

Future improvements:
- Use Decimal arithmetic in Python for monetary calculations.
- Use appropriate PostgreSQL NUMERIC types.
- Evaluate locale-specific formats and embedded source markers against independent financial documents before extending the parser.
- Apply unit conversions only after currency and scale are verified.

Never silently convert unresolved or missing financial information into zero.

---

## 5. Financial Validation and Reconciliation

### FI-014: Automated Accounting Reconciliation

**Priority:** P0 before financial analytics

Task 6.1 defines the [validation and reconciliation policy](financial_validation.md). Relationship execution, evidence resolution and tolerance calibration remain deferred.

Implement reusable validation checks for:
- Assets = Liabilities + Equity.
- Revenue + Other income = Total income.
- Total income − Expenses = Profit before tax.
- Profit before tax − Tax = Profit after tax.
- Opening cash + Cash movement = Closing cash.
- Operating + Investing + Financing cash flows = Net cash movement.

Preserve reconciliation residuals and distinguish extraction errors from discrepancies already present in source documents.

### FI-015: Precision-Aware Reconciliation Tolerance

**Priority:** P1

The FY 2024–25 Mold-Tek cash flow subtotals sum to 18.69 lakhs, while the reported net cash movement is 18.68 lakhs.

Future improvements:
- Establish tolerances based on reported numerical precision.
- Distinguish immaterial rounding differences from significant discrepancies.
- Preserve actual reconciliation residuals.
- Do not automatically modify source values.
- Do not classify a difference as rounding without sufficient evidence.

### FI-016: Cross-Report Comparative Validation

**Priority:** P1

Two comparative cash flow figures differ between the FY 2023–24 and FY 2024–25 reports.

Future improvements:
- Compare overlapping financial reporting periods.
- Match records using standardized account identities.
- Verify reporting scope, currency and units before comparison.
- Detect restatements, reclassifications and unexplained differences.
- Preserve multiple reported versions of historical financial values.
- Never silently overwrite an older reported value with a newer comparative figure.

---

## 6. Pipeline Reliability and Data Management

### FI-017: Document Deduplication

**Priority:** P1

The PDF loader already generates SHA-256 document identifiers.

Future improvements:
- Detect duplicate document uploads.
- Prevent unnecessary reprocessing.
- Distinguish identical documents from revised reports.
- Preserve document version history.

### FI-018: Extraction Versioning and Reprocessing

**Priority:** P1

Future improvements:
- Record the extractor version used for each ingestion run.
- Preserve extraction timestamps.
- Track algorithm configuration.
- Support reprocessing after extraction improvements.
- Compare results across extractor versions.
- Preserve historical extraction outputs for auditing.

### FI-019: Analyst Review Workflow

**Priority:** P1

Introduce a review mechanism for unresolved financial data.

Future improvements:
- Display original financial values beside extracted values.
- Highlight corresponding PDF bounding boxes.
- Allow authorized analysts to confirm or correct financial records.
- Record correction reasons.
- Preserve original extracted values.
- Maintain an audit trail of manual changes.

---

## 7. Evaluation and Benchmarking

### FI-020: Comprehensive Financial Extraction Benchmark

**Priority:** P1

Current verification:
- Two annual reports from one company.
- Twelve primary financial statement pages.
- Twenty extracted table blocks.
- 1,026 emitted financial value slots.
- 688 reported amounts and printed dashes checked against source glyphs.
- Complete comparison of 44 emitted balance sheet rows and 28 emitted profit and loss rows from FY 2024–25.
- Forty-six passing automated tests.

Task 5.9 added 33 independently annotated source slots across the same two reports, including 29 expected observations and four expected exclusions. The sample and timed regression results are documented in [Financial extraction evaluation](financial_evaluation.md). These results do not establish comprehensive financial extraction accuracy.

Future improvements:
- Create independently annotated financial statement datasets.
- Verify completeness beyond detected table boundaries.
- Measure financial value accuracy.
- Measure row-label, note and column association on complete independently annotated tables.

---

## 8. Ingestion Orchestration Follow-ups

### FI-021 — Isolate Page-Level Parser Failures

**Priority:** P1

Retain successful blocks when one page triggers a geometry-reader exception. Record the page number, parser error, and available raw evidence so that a later retry can target only the affected pages.

### FI-022 — Share an Immutable Source Snapshot

**Priority:** P1

Use the same immutable PDF bytes for loading and geometry extraction. This would prevent a source edited mid-run from producing tables that disagree with the loaded document identifier. Evaluate memory and file-handle costs on larger reports before selecting a snapshot strategy.

## 9. PostgreSQL Persistence Follow-ups

Separate development, test and production runtime credentials. Scope each login to its database and assign schema ownership and migrations to a dedicated role before production.

### FI-023 — Implement Managed Storage and Deployment Access Controls

**Priority:** P0 before shared deployment

Implement content-addressed local storage for development and private S3 storage for deployment. Test no-overwrite publication, verification, incomplete-write recovery and coordinated database/file restores. Measure backup size and restore latency, and establish retention and confidential document authorization before production. The development MVP remains single-user. Tenant isolation is deferred until required.

### FI-024 — Implement Explicit Import Identity and Persistence Retries

**Priority:** P1 before automated ingestion persistence

Run-scoped statement-set keys are implemented across detection, extraction, and pipeline JSON. The future importer still needs to validate each key against its run before persisting the relational association. Capture build versions and absolute run timestamps, and implement the approved persistence key and fingerprint contract. Keep historical JSON available and reprocess verified originals for import when possible. Continue requiring explicit run selection. An authoritative-run policy remains deferred.

### FI-025 — Persist Review and Reconciliation History

**Priority:** P1 after normalization contracts

Build migrations from the core ORM metadata and verify the PostgreSQL constraints in an isolated test database. Implement the persistence-service validation and participant contracts, including invocation-boundary evidence capture and exact replay checks. Add independent warning acknowledgement separately. Implement the deferred review ledger with authenticated reviewer decisions, a controlled write role and certified reads in the same review release. Keep original observations and extraction evidence available after corrections. Defer any external identity registry until verification and revocation requirements are established. [Final database architecture](database_design.md)

## Normalization evidence persistence

Persist the selected evidence references and transformation method alongside versioned observations during the database integration milestone. Benchmark additional issuers with different supported units and per-metric layouts. Add new conventions only with explicit source examples and deterministic replay tests. Rounding rules and reconciliation tolerances remain separate policy work. [Financial value normalization](financial_validation.md#financial-value-normalization)

## Comparative mapping and source selection

Benchmark multiple issuers, reporting scopes and disclosed revisions. Add reviewed evidence for additional disclosure dimensions and equivalence mappings. Establish account-context verification and a source selection policy that records the preferred observation for a particular use while retaining all source records. The cash-flow residual and formal tolerances remain reconciliation work. [Comparative analysis](financial_validation.md#duplicate-and-comparative-observation-analysis)

## Reconciliation coverage and source authority

Extend tested layouts for separate exchange effects, additional tax and expense presentations, and separately dated borrowing roll-forwards. Preserve source-backed operand selection and verify additional subtotal extraction and dash conventions. Benchmark across independent issuers and obtain reviewed rules for ambiguous presentations. [Accounting reconciliation](financial_validation.md#accounting-reconciliation)

## Operational financial review

Expand independently adjudicated account evidence, verify company-master bindings, and extend reconciliation coverage with source-backed rules. Persist authorized review events and policy versions when the persistence milestone lands. Establish role separation and explicit source authority policies before cross-report use. Preserve restrictions and prior versions throughout. [Financial review and approval readiness](financial_validation.md#financial-review-and-approval-readiness)

## Validation operations after Task 6

Add durable lineage, reviewed company links and authorized reviewer events at the persistence boundary. Extend coverage using multiple issuers and independently documented account, fiscal year and presentation layouts. A future draft analysis feature should label uncertified values and enforce the separate gates for certified, comparative and disclosure-dependent uses.
