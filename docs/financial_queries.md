# Financial queries

Task 7.9.1 adds a read-only query layer in `src.database.financial_queries`. It uses the existing session lifecycle, financial record model and detached-record projection. The existing `FinancialRecordRepository` remains available for draft projections, history integrity checks and exact draft-to-version resolution.

| Interface | Result |
|---|---|
| `query_financial_records(session_factory=..., filters=FinancialFilters(...))` | A bounded page of current interpretations matching every supplied filter. |
| `get_financial_record(record_id, session_factory=...)` | The exact stored version for that record ID, or `None`. |
| `get_current_financial_record(cell_id, session_factory=...)` | The head for that exact persisted source cell, or `None`. |
| `query_financial_history(cell_id, session_factory=...)` | An explicit bounded history for one source cell. |

Each `FinancialRead` contains the detached `FinancialRecord` with its existing interpretation, exact Decimal amounts and multiplier, reported precision and review state. Document, ingestion run and statement IDs accompany the cell, extraction, record/version, validation run, input ordinal and producing result IDs on the record. The response also carries the original statement entity and scope, the producing fiscal method, readiness outcome, blockers and use restrictions. It selects the relevant fields of the producing validation result in the same SQL statement and skips the complete validation and extraction snapshots.

## Filters and dimensions

- Source qualifiers are company association, document, ingestion run and statement type. The company predicate checks the existing company-document link. `matched_company_id` describes that link and is independent of the stored reporting-company field. The query makes no report-precedence or supersession decision.
- Interpretation qualifiers are producing extraction run, canonical account code, reporting scope, metric kind, currency code, reported and normalized units, verification flags, normalized amount availability and review status. Select compatible dimensions explicitly for downstream use. Values with different scopes, currencies, measures or periods remain separate observations. A normalized value carries the original review requirements.
- `PeriodFilter` supports exact stored start and end dates, instant or interval kind, instant role, fiscal status, and current or comparative source-column designation. Omitted endpoint filters accept missing dates. A supplied date requires equality. Use fiscal status to select partial, unresolved, conflicting or verified observations explicitly.
- `annual_calendar_only=True` selects verified intervals that have both endpoints and the producer method `derived_annual_calendar`. It is deliberately limited to that recorded evidence. Explicitly evidenced intervals can be queried by exact endpoints and verified status. Revision 003 has no universal annual-period flag. Duration alone cannot establish an annual period.
- Revision 003 only permits materialized `needs_review` records. A status filter of `approved` yields an empty result under this schema. The query layer exposes no certified dataset.

The current query rules out any higher version number on the same source cell, across extraction runs, before accepting a candidate against interpretation filters. For example, filtering by the account or extraction run of version 1 yields no row if version 2 has a different account or producing extraction. Source membership and statement type are tied to the persisted cell. Separate cells from different reports or ingestion runs remain distinct even when their financial dimensions match. Historical reads are explicit.

## Pagination and access paths

Current and historical pages sort by ascending financial record primary key. The default limit is 100 and the permitted range is 1–500. A single lookahead row determines whether `next_after_id` is present. Pass it back with the same filters to continue. An absent cursor on the result marks the end. Each call uses its own read session. This contract provides keyset traversal rather than a multi-page snapshot, so concurrent appends can change subsequent pages.

The existing unique `(cell_id, version_no)` key supports newer-version checks. The financial record primary key supports exact reads and keyset ordering. The company-document composite primary key supports membership checks. The ingestion document-history and financial extraction-run indexes support source access paths, and the validation result primary key supports the pinned producer lookup. These are available index paths. Actual PostgreSQL plans and performance were outside this offline task. The existing financial company/account/period index is keyed by the reporting-company ID and does not establish or substitute for document association.

## Evidence and handoff

The saved Mold-Tek runtime and benchmark observations map independently to the same 404 source-linked readings across two reports. Each preserves 385 verified periods and 19 incomplete periods (15 partial and four unresolved), 396 monetary INR conversions and eight INR-per-share values. The two captures do not imply 808 source observations or financial versions. Zero records are approved. This offline mapping used saved results, and the previously verified PostgreSQL fixture rows were rolled back.

The full offline suite passed 880 tests with two skips and SQLAlchemy warnings treated as errors. The skips were opt-in PostgreSQL verification and unavailable Windows symbolic-link creation. `pip check` passed.

Task 7.9.2 can use the returned exact IDs to load page text and geometry, source-cell evidence, the producing observation result and related validation findings. It must preserve the pinned version for historical reads and keep source association, entity claims and review status distinct.

## Source lineage and validation evidence

Task 7.9.2 adds `src.database.financial_evidence`. It reuses the detached financial record projection, source `CellIdentity`, registered document identity, and the existing producer projection checks. Complete sealed graph retrieval remains available through the existing ingestion and financial graph interfaces. The targeted evidence queries check the selected relational lineage and captured references without loading and rehashing a complete graph.

| Interface | Result |
|---|---|
| `get_financial_source(record_id, session_factory=..., include_page_text=False)` | Exact historical or current record version, structured citation, registered digest, available PDF title, original statement scope and entity, raw row/column/cell evidence and warnings. |
| `get_validation_producer(record_id, session_factory=...)` | The exact producing validation execution, build and policy metadata, submitted input, and stored observation result with normalization, fiscal evidence, readiness details and blockers. |
| `query_validation_findings(session_factory=..., filters=FindingFilters(...))` | Bounded stored findings with original diagnostics, exact participants and a Decimal projection for comparative-pair differences and reconciliation arithmetic. |

### Citations and source checks

`FinancialCitation` can be serialized with `dataclasses.asdict()` and JSON. It includes the registered document ID, full SHA-256 and byte length, exact ingestion and extraction runs, record ID and version, statement set and statement IDs, block, row, column and cell IDs, PDF page number, cell rectangle and applied rotation. The PDF page number is one-based. Printed page numbers are unavailable in the persisted source contract and remain null. Rectangles retain the extractor's unrotated MediaBox frame in PDF points. The read layer applies no coordinate transformation.

The source read checks the registered content against the ingestion manifest, the run-scoped table ancestry, and the record's source identity and raw cell evidence. Row note references, raw label fragments, period headers, geometry, warnings and stored eligibility are returned as captured. Cell-level note references and independent rotation matrices are unavailable. Page text is optional and limited to the cited page. A valid but absent financial record returns `None`. Missing or inconsistent required source or producer evidence raises `EvidenceLineageError`. Optional evidence can be null.

The citation contains no absolute filesystem path, storage key or public URL. A future authorized access layer can resolve document ID through the existing document repository, compare digest and length, and use the managed storage guard for the authorized read. The citation itself supplies identity and location. Storage access policy and byte verification remain with that layer.

Producer retrieval checks the exact stored validation run, input ordinal, extraction run, cell and result number, including accepted input content and agreement between the producer interpretation and the record. An unchanged record reused in a later validation run still points to its original producer. The returned payload preserves all original conclusions and review restrictions.

### Findings and participants

Filters intersect validation run and optional result number, producing extraction, document, cell, result family, top-level outcome, rule, observation check outcome and readiness blocker. A rule filter matches a top-level rule or a nested observation check. Combining it with `check_outcome` makes both values match the same nested check. Passed, failed, unresolved, not applicable and not evaluated remain distinct. For comparative discrepancies use `family="comparative_pair"` with the stored discrepancy outcome. For reconciliation use `family="reconciliation"` and the stored rule and outcome.

Document, extraction and cell filters match a finding's exact anchor or one of its participant observations. When multiple source filters are supplied, one anchor or participant must satisfy them together. A `financial_record_id` filter specifically requires a stored exact record participant. A shared cell alone does not qualify. Once a finding matches, all its original participants are returned, including the other side of comparisons and the ordered operands and reported term. The read checks stored participant roles, ordinals, input and basis identities, and target agreement with the finding payload. Inconsistent required participants raise `EvidenceLineageError`.

Participants carry the stored role, ordinal, input ordinal, extraction, cell, basis observation result and optional financial record ID. Draft participants retain null record IDs. Arithmetic remains exact Decimal in the typed arithmetic projection, and the original JSON payload retains Decimal strings, coefficients, reasons, missing inputs and evidence. No new interpretation or authority is assigned. Benchmark and runtime findings remain in their original validation runs.

Findings sort by ascending `(validation_run_id, result_no)` and page with an exclusive `FindingCursor`. The default limit is 50, the maximum is 100, and a null next cursor marks the end. Participant loading is batched once per nonempty page and retains every participant for each selected finding. Pagination bounds findings rather than participant fan-out. Each call uses a read session. These reads do not provide a cross-page snapshot.

### Task 7.9.3 handoff

Evaluate PostgreSQL plans for the source and producer key joins, the result cursor, the anchor and participant filters, and batched participant retrieval using representative cardinalities. Review existing indexes before proposing additions. Preserve source ancestry, exact producer lineage, historical participant identity and financial review restrictions.

### Offline verification

Saved Mold-Tek evidence was mapped into offline source and validation rows separately for runtime and benchmark-assisted validation. Each mode resolved 404 source citations and producer mappings, 875 findings and 1,779 draft participant mappings. Each retained four comparative discrepancies, two potential reclassifications and 60 reconciliation findings. The verification reconstructed relationships from saved evidence and exercised the result mapping without PostgreSQL.

The full default suite passed 887 tests with two skips and SQLAlchemy warnings treated as errors. The skips were opt-in PostgreSQL and unavailable Windows symbolic-link creation. `pip check` passed.

## Task 7.9.3 verification and index review

All three Task 7.9 subtasks are complete at their implemented MVP scopes. The authorized consolidated run on port 55433 verified synthetic historical reads, 404 current Mold-Tek records with exact citations and original producers, and 875 findings and 1,779 draft participant relationships per validation mode. Fixtures rolled back, revision 003 was unchanged, all 18 application tables were empty and the retained PDFs were verified. The ten cached plans support MVP closure with the existing indexes. Broad joins and pagination remain candidates for measured optimization at representative workloads. [Financial query verification and Task 7.10 handoff](financial_query_verification.md)
