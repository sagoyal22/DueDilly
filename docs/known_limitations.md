# DueDilly — Known Limitations

## KL-001: Financial Statement Reporting Scope Ambiguity

**Component:** `src/ingestion/statement_detector.py`  
**Date identified:** November 24, 2026  
**Status:** Original ingestion limitation retained. Both sample sets resolved in Task 6.3 validation.  
**Priority:** Medium; high before cross-report financial analysis

### Description

The financial statement detector successfully identifies primary financial statement pages across both Mold-Tek Packaging annual reports. However, reporting scope resolution is inconsistent across reporting years.

| Annual report | Historical ingestion scope | Task 6.3 verification |
|---|---|---|
| FY 2024–25 | Standalone across 53 detections | Standalone from Directors’ Report, PDF p. 45 |
| FY 2023–24 | Unknown for all six detected primary statement pages | Standalone from the corporate-governance cross-reference, PDF p. 125 |

### Potential cause

The historical detector did not recognise the FY 2023–24 related-party disclosure linking readers to the standalone notes within the annual report. Task 6.3 associates the declaration with the only detected set, preserves the original unknown classification and adds a separate verified decision.

### Potential impact

- Incorrect comparisons between standalone and consolidated financial statements.
- Inconsistent historical financial analysis.
- Potentially misleading financial ratios if figures from different reporting scopes are combined.

### Current handling

- Preserve original ingestion scope on extracted drafts and cite subsequent source verification separately.
- Keep unresolved perimeters blocked for scope-dependent comparisons.
- Retain FY 2024–25 subsidiary-lending context for management clarification.

### Deferred resolution

Revisit during the financial validation stage:

- Expand contextual scope detection rules where justified.
- Introduce manual analyst confirmation for unresolved cases.
- Test scope resolution across multiple companies and document formats.

The resolver supports explicit scoped evidence and leaves ambiguous links unresolved. Reused dates and names across multiple sets, shared notes, audit layouts outside supported wording, and external registry verification remain limitations. [Reporting entity and scope verification](financial_validation.md#reporting-entity-and-scope-verification)

All 39 existing automated tests passed at the time of identification.

---

## KL-002: Partial OCR Detection

**Component:** `src/ingestion/pdf_loader.py`  
**Status:** Open — deferred  
**Priority:** Medium

The current `needs_ocr` flag identifies pages with empty or whitespace-only extracted text.

A page containing machine-readable headings but scanned financial tables may not be flagged.

**Potential impact:** Missing financial information without an explicit OCR warning.

**Future resolution:** Implement region-level OCR detection and extraction quality checks when supporting scanned financial documents.

---

## KL-003: Limited Cross-Company Validation

**Component:** Document ingestion pipeline  
**Status:** Open — deferred  
**Priority:** Medium

The ingestion and statement detection modules have been tested against two annual reports from the same company.

Although the implementation avoids hardcoded company-specific page numbers, generalizability across different companies, industries, and reporting formats has not yet been established.

**Future resolution:** Build a diverse financial document benchmark and independently measure precision, recall, extraction accuracy, and reporting scope accuracy.



## KL-004: Financial Table Extraction Limitations

**Component:** `src/ingestion/table_extractor.py`  
**Status:** Open — extraction eligibility implemented, structural issues deferred  
**Priority:** High

### Observed limitations

- The pre-eligibility review counted 1,026 value slots across two reports. All 688 reported amounts and dashes matched source glyphs at the saved coordinates. The FY 2024–25 balance sheet and profit and loss table bodies also matched the PDF row by row.
- The eligibility pass removed eight slots from four nonfinancial lines, including all six ambiguous slots. The remaining 1,018 slots include 404 eligible values and 614 withheld slots. All previously emitted amounts and dashes retained their text, page and bounds.
- Eight amount-bearing equity rows contain detached labels. Multi-tier equity headers remain unstructured, so their numeric cells are withheld from normalization.
- The FY 2023–24 Basic EPS Note 33 is detached from its row. The separate FY 2024–25 material accounting policies references (Note 2) fall outside the extracted balance sheet and profit and loss table bodies.
- Accounting hierarchy is preserved through indentation and headings but is not yet represented as explicit parent-child relationships.
- Rotated financial statements require orientation correction.
- The rupee currency symbol is incorrectly extracted as a backtick in both tested reports.

### Current approach

Coordinate-based extraction preserves raw cells and original coordinates. Value eligibility requires a reported amount or explicit zero, a resolved account, and a resolved column. Printed dashes, empty slots, and uncertain values retain their raw statuses. Margin furniture and note-reference headings retain their source text and bounds separately from financial rows. Currency, units, and scope remain inputs to later validation before calculations.

### Validation limitations

All 12 primary financial statement pages were processed across two annual reports from the same company.

The source-coordinate check verifies the characters of emitted values. The full row comparison covers the FY 2024–25 balance sheet and profit and loss only. It cannot establish complete account and header assignment across both reports. Cross-company generalizability remains unverified.

### Future resolution

Resolve equity headers and label associations with source evidence. Improve note attachment and capture policy references as metadata. Verify currency and scale before calculations. Build an independent benchmark across multiple companies and layouts.

The initial financial taxonomy and single-row mapper were checked against value-bearing balance sheet, profit and loss, and cash flow labels from two reports from one company. Candidate coverage remains exploratory. The mapper requires callers to supply applicable hierarchy or supporting table context for reused labels. It is not wired into ingestion. The standalone value parser supports a dot-decimal grammar and validates Western and Indian grouping. Other locale conventions and unit annotations require separate evidence. The standalone period resolver leaves starts unresolved when the column only supplies an end date. It requires caller-verified fiscal windows and continuation identities where applicable. Financial normalization remains deferred. See [Financial taxonomy](financial_taxonomy.md).

## KL-005 — Pipeline Recovery Boundaries

The pipeline preserves completed stage outputs and any failed blocks returned with raw evidence. If a geometry reader raises an exception before the extractor returns, the result retains the loaded document and statement sets. It cannot recover table blocks still held inside that failed call.

The source PDF must stay unchanged during an ingestion run. The geometry readers open the source path after the loader hashes and reads the document. Runs are independent and do not resume from a persisted checkpoint.

## KL-006 — Statement-Set Identity and Legacy Artifacts

New pipeline outputs carry explicit run-scoped statement-set keys. These keys identify the detector's existing groups. They do not improve grouping or resolve reporting scope. Keys can change across reprocessing if the detector produces groups in a different order.

Earlier JSON remains readable as original evidence. Regenerate it from the verified source PDF when keyed output is required. If the original PDF is unavailable, defer relational import until a reviewed migration can establish the association. The ingestion code does not backfill missing keys into old artifacts.

## KL-007 — Draft Record Assembly Coverage

Task 5.7 assembles source-linked drafts, and the Task 5.8 [financial pipeline](financial_pipeline.md) orchestrates that step after ingestion. The heading and same-page caption rules have been checked on two reports from one company. They do not establish cross-company accuracy. All 404 eligible observations in those reports still require review. The evidence leaves 254 interval starts and eight opening-balance dates unresolved. The extractor does not carry headings across unrelated blocks or infer fiscal starts, currency, or scale.

Task 5.9 independently annotated 33 selected PDF value slots. It confirmed the existing detached Note 33 on FY 2023–24 Basic EPS. The sample does not cover complete statements or establish cross-company precision and recall. See [Financial extraction evaluation](financial_evaluation.md).

Task 6.1 [preliminary checks](financial_validation.md) report structure and evidence gaps only. They do not verify reporting scope, units, currency, or fiscal dates, and they do not authorize any of the 404 drafts for calculations.

## KL-008 — Currency and Unit Evidence Coverage

Task 6.2 verifies denominations for the 404 eligible observations in the two Mold-Tek samples. The rupee glyph extraction error and original table warnings remain in the raw ingest. The validation response cites explicit presentation-currency policies and the printed scale independently. Amounts and original review reasons remain intact.

Automatic discovery covers selected policy wording, nonrotated statement captions on pages with a single owning statement, geometrically local table captions, explicit column units and evidenced metric exceptions. Rotated legends, shared note pages, unusual spellings or unit layouts, and unsupported continuation chains may require reviewed scoped evidence. Document-wide declarations can be supplied when their applicability is established. Additional currencies and layouts require independent coverage. The remaining reporting scope, fiscal period, withheld equity, EPS note and cash reconciliation limitations still apply. [Currency and reporting units](financial_validation.md#currency-and-reporting-units)

## KL-009 — Unverified borrowing and fiscal boundaries

Task 6.4 verifies 385 of the 404 eligible periods across the two source reports. Their net-debt reconciliations leave 15 movement starts and four borrowing opening dates unverified. The supporting tables give “As at” end dates and label opening borrowings without defining their reference day. The original extraction and all 404 draft review statuses are preserved.

Automatic fiscal calendar discovery covers selected source wording for one identified statement set and requires a local annual qualifier before deriving an interval. Shared fiscal declarations, changing fiscal calendars, irregular week-based years, and incomplete or unlabeled continuation headers may require reviewed evidence. The documented cash-flow discrepancies remain open. [Fiscal period completion and verification](financial_validation.md#fiscal-period-completion-and-verification)

## KL-010 — Scope of exact unit normalization

Task 6.5 applies verified unit and convention factors. Exotic rounding policies, unrecognized units and incompatible source evidence remain outside automatic coverage. The reported display increment provides no independently verified tolerance or measurement error bound. The two-report evaluation covers INR monetary amounts and per-share values. Other supported metric types are covered by synthetic tests. The 19 fiscal gaps and prior financial findings remain open after numerical rescaling. [Financial value normalization](financial_validation.md#financial-value-normalization)

## KL-011 — Comparative dimensions and source authority

Task 6.6 produces candidate relationships from verified source dimensions. Automatic matching keeps source-specific taxonomy granularity and uses a narrow bridge for total closing cash. Other disclosures, segments, policy changes and presentation changes may need separately reviewed evidence. The 19 incomplete fiscal periods are withheld. The historical cash-flow swap remains unexplained, and the current/non-current liability difference is documented separately. The dataset covers one issuer. [Comparative analysis](financial_validation.md#duplicate-and-comparative-observation-analysis) and [Financial findings](financial_findings.md).

## KL-012 — Reconciliation coverage and rounding

Task 6.7 checks selected accounting relationships against verified, local operands. Missing reported or extracted subtotals, the FY 2023–24 cash-credit dash, and the 19 incomplete borrowing periods prevent some equations. The FY 2024–25 cash-flow residual is compatible with its published two-decimal rounding rule. Unrounded source amounts and the underlying cause remain unknown. The old report's generic rounding phrase supplies no comparable two-decimal convention. [Accounting reconciliation](financial_validation.md#accounting-reconciliation)

## KL-013 — Review readiness and evidence coverage

Task 6.8 applies independent contextual evidence to the selected 29 source observations only. The other 375 lack that verification. Monetary observations outside the implemented reconciliation catalog require review rather than receiving an applicability exemption. A source-reported legal identifier does not establish an internal company binding. Actual reviewer identity, authorization, persisted review events and approved source selection remain open. [Financial review and approval readiness](financial_validation.md#financial-review-and-approval-readiness)

## Unified pipeline coverage

Task 6.9 is an end-to-end workflow for normalized drafts, validation findings and readiness. Runtime uses no benchmark annotations by default. The benchmark still leaves 375 account-context checks unresolved. Reviewed company bindings, unresolved and unsupported reconciliations, incomplete fiscal periods, withheld equity, limited issuer and annotation coverage, and authenticated human review remain open. Preserve transformation and review lineage durably during persistence work. [Unified validation pipeline](financial_validation.md#unified-validation-pipeline)


## Local PostgreSQL credential isolation

Development and integration testing use separate databases with one shared owner login, so the PostgreSQL role can access both. The read-only integration test checks server identity before the test body. Stronger isolation requires separate roles and database grants before production.

## Persistence and review boundary

The approved core schema supports durable execution and validation evidence once implemented. Existing v1 artifacts omit some native request and effective evidence inputs, so historical imports must mark those fields unknown. The core disables approved writes and certified reads. Authenticated review, reusable external identity verification and automatic source preference remain deferred. [Final database architecture](database_design.md)

The core ORM metadata compiles offline, and the three Alembic revisions passed the isolated PostgreSQL 18.7 migration round trip. Live synthetic constraint verification passed at revision `003` with all fixture rows rolled back. Source provenance, retry idempotency, and version-head concurrency remain persistence-service responsibilities. The shared application owner can still access both regular local databases. Production append-only guarantees require separate roles, grants, and verification under those roles. [Integrity verification](database_integrity_verification.md)

## Managed document storage and registration

Task 7.5.4 verified rollback-only registration and actual competing inserts on separate disposable PostgreSQL instances with private NTFS fixture roots. The separately committed synthetic database row and canonical PDF remain available for inspection. Fixture cleanup requires separate authorization. [Live registration results](document_registration.md#verification-results)

- PostgreSQL commits and NTFS publication are independent. A published file can survive a rejected metadata write. If the commit outcome is uncertain, reconcile in a fresh database session by digest and verify the object's digest and length before relying on the row. Coordinated backup and restore must cover both stores.
- Operators must provision and maintain restricted ACLs for the storage root and its ancestors. The harness verifies storage paths and content. Persistence of Windows directory metadata across power loss remains unverified. Windows symbolic-link creation was unavailable for the platform test, so that case was skipped.
- Company identity and report supersession require explicit, reviewed evidence. Identical bytes can reuse a document ID. A new digest identifies changed bytes and leaves any predecessor relationship unresolved.
- Managed ingestion remains future work. The loader and table extractor still open the submitted path independently in the existing pipeline. Managed integration needs to preserve the original locator separately and hold verified access to the same managed bytes across both stages. [Managed storage design](document_storage_design.md#ingestion-integration-and-compatibility)

## Company-document associations

Task 7.5.5 is complete at the implemented MVP scope. Exact legal-name searches can return multiple records, so the caller selects the internal company ID. External legal-entity verification and reviewed reporting-company binding require independent evidence. Catalog issuer designation and related links carry no authenticity judgment or financial approval. Report supersession requires separate reviewed evidence and remains future work.

Standalone links verify managed evidence under a protected read guard. Metadata-only reads describe saved links. Company creation, registration and association have separate transaction boundaries when called independently. If association commit is uncertain, look up the pair and compare its immutable fields before retrying.

The rollback-only association check passed on port `55433`. Committed concurrent association inserts remain unverified. The earlier document registration concurrency check exercised the global document digest. Its sandbox on port `55434` was untouched. [Company-document associations](company_document_associations.md#verification-results)

## Upload lifecycle and report revisions

The integrated upload uses separate registration and association transactions. A failed link can leave a committed document and verified PDF. Fresh reconciliation checks the exact digest, length, backend, key and link intent, and reports current state without recovering an earlier response. Exact bytes can restore an absent managed file through registration. Existing corruption requires separate repair.

Task 7.5.6 is complete at the implemented MVP scope. Its authorized live check used an outer rollback transaction, service savepoints and a discarded application response. Independent committed lifecycle behavior, committed association contention and actual network-level commit acknowledgement loss remain unverified. [Live lifecycle results](document_lifecycle.md#verification-and-remaining-work)

The stored predecessor edge supports read-only inspection. That structure alone confers no supersession authority, financial approval or verified company binding. Authorized revision writes need durable reviewed evidence, reviewer identity, reason, timestamp and immutable decision history that the current link schema cannot persist. Revision creation and automatic source selection remain deferred. [Revision authority audit](document_lifecycle.md#revision-authority-audit)

## Storage integrity and recovery

A filesystem inventory and database read observe separate points in time. A canonical object without a matching row is a potential orphan. Incomplete traversal, unavailable metadata and inspection limits suppress orphan conclusions. Operators must maintain private NTFS ACLs, coordinate backups and authorize repair separately. Windows power-loss durability and resistance to privileged filesystem modification remain outside the verified scope. [Storage integrity](storage_integrity.md)

Task 7.5 is complete at the implemented MVP scope. Task 7.5.8 passed its authorized rollback-only run with synthetic files and savepoint-based services. Independent committed lifecycle behavior, committed association contention and network-level commit acknowledgement loss remain unverified. Production object storage, coordinated backups, append-only database permissions and authorized revision writes remain deferred. Storage integrity supplies evidence of byte identity. Source authenticity, reviewed company identity and financial approval require separate evidence and authority. Potential orphan classification carries no deletion authorization. [Managed storage verification](managed_storage_verification.md)

## Protected managed ingestion

The managed entry point preserves the verified original through existing text and table readers on private NTFS. It uses caller-sanitized locator provenance and returns detached evidence. The PDF loader still buffers the PDF in memory. Private storage ACLs remain necessary, and privileged modification falls outside the protected-read contract. [Protected managed ingestion](managed_ingestion.md)

## Ingestion source evidence persistence

The complete-run service coordinates persistence, retrieval, replay and uncertain-commit reconciliation. Task 7.6 is complete at the implemented MVP scope after live rollback-only PostgreSQL verification. Committed ingestion contention and network-level commit acknowledgement loss remain unverified. Captures are process-local. Retain the retry identity for reconciliation across processes. The current page contract exposes text and OCR status with PDF-level metadata on the run. Detector period tokens may already be normalized. Table period headers retain only the raw token and rectangle. Cell-level note references and a separate rotation matrix are outside the source contract. Verbatim excerpts remain in the source evidence. [Ingestion persistence](ingestion_persistence.md)

Both Task 7.6.5 modes passed. Database rollback preserved the verified managed PDFs in their private fixture roots. Production append-only permissions, authorized revision writes and authorized review for financial approval remain separate requirements. [Ingestion verification](ingestion_verification.md)

## Financial extraction draft persistence

Task 7.7.1 maps financial extraction runs and their immutable draft snapshots against a sealed ingestion parent. Task 7.7.5 verified the integrated path in the rollback-only PostgreSQL sandbox. Unlinked failed attempts and legacy imports require a separate contract. [Financial persistence](financial_persistence.md)

Task 7.7.2 provides draft projections and read-only record history. Every financial record version requires a persisted validation producer under revision `003`. The integrated writer enforces that lineage for initial versions and appends. [Financial persistence](financial_persistence.md)

### Validation evidence persistence

The repository stages validation runs, input membership and results and prepares draft participant rows for the integrated writer. Historical JSON by itself lacks some exact native evaluation inputs, build and policy metadata. [Validation persistence](financial_persistence.md#task-773-validation-evidence)

### Integrated financial graph limitations

Task 7.7.5 verified integrated graph writes, append and replay in savepoint-based service sessions. Current validation evaluates immutable extraction drafts. Evaluation of existing financial record versions requires a future typed input that pins the exact historical versions. Certified financial reads remain deferred. [Integrated financial persistence](financial_persistence.md#task-774-integrated-financial-persistence)

### Financial verification status

Task 7.7 is complete at the implemented MVP scope after successful synthetic and Mold-Tek rollback-only PostgreSQL verification. Independent committed financial contention and network-level commit acknowledgement loss remain unverified. Historical financial record evaluation inputs, reviewed company binding, authorized financial approval, historical import, certified retrieval and production append-only permissions remain deferred. [Financial verification](financial_verification.md)

### Task 7.8 transaction and replay limitations

Independent committed association, ingestion and financial contention remain unverified. Existing commit-uncertainty tests simulate lost acknowledgement at the session boundary. Newly captured requests with an old UUID and a collision-sensitive legacy configuration fail closed, while stored reconciliation identities and sealed evidence remain usable. Production append-only grants and filesystem power-loss durability remain separate deployment concerns. [Transaction and replay audit](transaction_idempotency_audit.md)

### Financial query limitations

Task 7.9.1 supplies bounded live-view pagination and exact current and historical record reads. Page-to-page consistency under concurrent writes remains unverified. The schema has no universal annual-period flag. The annual calendar filter covers the specific verified derivation recorded by the producer. Reviewed company binding and certified retrieval remain deferred. [Financial queries](financial_queries.md)

### Financial source and finding retrieval limits

Printed page numbers, cell-level note references and independent coordinate transformation matrices remain unavailable in the persisted source contract. Targeted lineage reads check the selected evidence. Complete graph rehashing remains available through the existing sealed graph interfaces. Finding pages bound the number of findings and retain every participant for each selected finding. Historical financial record evaluation inputs, reviewed company binding, financial approval and public PDF access remain outside this read layer. [Financial queries and evidence](financial_queries.md#source-lineage-and-validation-evidence)

### Task 7.9.3 performance evidence

Task 7.9 is complete at its implemented MVP scope. The ten actual plans describe a cached, rollback-only fixture. Estimation discrepancies and repeated joins in broad reads merit review when representative workloads are available. Production-scale plans, throughput and concurrent pagination remain unverified. [Financial query verification](financial_query_verification.md)

### Persistence integration and analytical handoff

Task 7 is complete at its implemented MVP scope. Typed pipeline captures are process-local, and detached evidence rows do not reconstruct native captures for restart. Task 8 receives draft analytical inputs with exact source and producer identities. Reviewed company binding, authorized approval, historical import and historical version evaluation remain deferred. Independent committed ingestion and financial contention, network-level commit acknowledgement loss, concurrent pagination, production query performance, production storage and append-only permissions remain separate verification or deployment work. [Persistence integration](persistence_integration.md)

### Financial analysis registry limitations

Task 8.1 defines typed contracts and formula policies. Operand resolution, calculation, comparisons and risk analysis remain future Task 8 work. Taxonomy support does not establish input availability. Cost of sales, operating profit, complete debt composition, operating tax and invested capital, credit sales and credit purchases need their own evidence. The MVP dataset has zero approved observations. [Financial analysis design](financial_analysis_design.md)

### Financial operand availability

Task 8.2 tested both saved Mold-Tek modes. Under the two-document standalone FY 2024–25 selection, no metric had a calculation-ready operand set. Required accounts, overlapping prior observations, evidence requirements and existing use restrictions remain material constraints. The resolver accepts explicit historical pins and provides no cross-page consistency guarantee for current candidate discovery. [Financial operand resolution](financial_operand_resolution.md)

### Profitability and growth calculation limits

Task 8.3 implements seven profitability and growth formulas, with revenue CAGR conditional on evidenced whole fiscal years. Missing operating profit, cost of sales, operating tax and invested capital still prevent the unsupported formulas. Existing account-context restrictions block the affected saved operands even with draft consent. Only an explicitly pinned benchmark-assisted EPS pair calculated in the saved assessment. Runtime remains blocked, and no financial approval was conferred. [Financial calculations](financial_calculations.md)

### Liquidity and leverage limitations

Quick ratio, debt-to-equity and net debt are conditional on complete pinned composition evidence. The resolver cannot infer restricted-cash adjustments, unreported leases or other missing debt components. Debt-to-EBITDA and interest coverage remain unsupported because the taxonomy lacks exact earnings and gross interest operands. [Financial calculations](financial_calculations.md#task-84-liquidity-leverage-and-solvency)

### Cash flow calculation limitations

All five cash flow formulas execute with suitable evidence. Gross cash capex currently requires one complete pinned canonical observation and explicit direction evidence. The saved Mold-Tek modes lack that observation and continue to have account-context restrictions on operating cash flow. Conversion requires an exactly reproducible free cash flow dependency. [Cash flow calculations](financial_calculations.md#task-85-cash-flow-and-earnings-quality)

### Efficiency and working capital limitations

The registry has 21 executable metrics with sufficient evidence. DSO and DPO require independently evidenced net credit sales or purchases. Inventory turnover, DIO and cash conversion cycle remain blocked by the cost-of-sales gap. Reported total revenue, operating expenses and materials consumed are unsuitable proxies for the registry's required inputs. [Efficiency and working capital](financial_calculations.md#task-86-efficiency-and-working-capital)

### Trend and risk evidence limits

Task 8.7 classifies sustained trends only with at least three consecutive comparable points. A risk rule can return restricted or insufficient evidence, which leaves its condition unevaluated. Mold-Tek has zero runtime calculations and no evaluable risk rules in the saved assessment. Its two benchmark-assisted values are provisional, and each supplies only one metric result. Source-backed account context, exact operand availability and comparable periods remain necessary for meaningful runtime coverage. Original validation discrepancies remain unresolved evidence where indicated by their recorded outcomes. [Trend and risk assessment](financial_trend_risk_analysis.md#saved-mold-tek-assessment)

### Integrated analysis evaluation limits

The Task 8.8 offline runtime replay supported two draft metrics with exact selection and evaluated two of twelve risk rules. The remaining coverage depends on valid context for net income and total assets, resolution of equivalent overlaps, missing balance and composition evidence, and unavailable metrics. The database-backed read path depends on explicitly labeled evidence provenance and existing read isolation. The saved replay provides no new live database verification, reviewed company binding or approval. Production append-only permissions and verification of independent transaction contention and network-level commit acknowledgement loss remain open. [Task 8.8 scope and remaining gaps](financial_analysis_evaluation.md)

### Phase 1 verification boundary

The Phase 1 suite and authorized live sandbox runs cover the implemented MVP. The integrated Task 8 database-backed analysis interface has offline adapter coverage and still lacks independent live verification. The Mold-Tek source evaluation covers two reports from one issuer. Its selected verified outputs leave material gaps in liquidity, debt, capex, operating costs, interest and credit-flow evidence. Phase 2 retrieval can surface candidate disclosures, subject to source anchoring and the existing account context, analytical-use and approval gates. [Phase 1 closure and handoff](phase1_evaluation.md)
