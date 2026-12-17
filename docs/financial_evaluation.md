# Financial extraction evaluation

Phase 1 Task 5.9 evaluates the completed Task 5 pipeline. The evaluator is a consumer of `FinancialPipelineResult`. It has no role in extraction or financial interpretation. Software tests check behavior on defined cases. A source benchmark asks whether the output agrees with an independently read PDF. Regression checks compare versions for stability. These checks answer different questions, even when they use the same document.

## Coverage inventory

| Component | Existing tested behavior | Failure-path coverage | Important remaining gaps and financial risk |
|---|---|---|---|
| PDF loader | File identity, metadata, one-based pages, text and OCR hint | Missing, invalid, corrupted, encrypted and empty input | Mixed scanned and readable regions can hide missing tables. |
| Statement detector and scope | Headings, continuations, contents exclusion, source evidence, standalone/consolidated/unknown | Conflicting evidence, irrelevant phrases and unmatched scope | Unseen formats can omit statements or mix incomparable scopes. |
| Table extractor and eligibility | Ruled/unruled tables, rotated pages, original bounds, notes, missing/dash/zero states, continuation checks | Misaligned dates, failed blocks, split amounts and uncertain association | Multi-tier equity and detached notes can leave values unusable or without a source note link. |
| Ingestion orchestration | Reuse, metadata, set identity, multiple sets, run status and JSON | Failed loading/detection, partial tables, invalid set associations | Exceptions inside a geometry read can prevent returning earlier blocks held inside that call. |
| Financial contracts and taxonomy | Decimal precision, account codes, time semantics, draft/approval separation | Invalid approval, invalid source eligibility, nonfinite values | Contracts do not independently verify currency, entity or units. |
| Account mapper | Exact and normalized aliases, context, EPS, primary and supporting blocks | Conflicting hierarchy, unsupported labels, structural rows | New company terminology and deeper layouts may remain ambiguous. |
| Value parser | Western and Indian grouping, sign conventions, scale, percent context | Malformed strings, blank/dash, ambiguous and failed source extraction | Unsupported locales or annotations remain unresolved. |
| Period resolver | Named/ISO dates, instant/interval, explicit windows, continuation identity | Conflicting anchors, missing dates, unsupported inherited periods | Fiscal start or opening dates can remain unestablished. |
| Record extractor | Six pre-existing tests covering hierarchy, supporting cash flow captions, provenance, EPS, malformed values, withheld equity and review | Invalid associations, unresolved labels, peer heading reset, parse failures | Prior gaps included duplicate set ownership at assembly and period isolation across continuation blocks. New tests cover both. Cross-company caption layouts remain untested. |
| Unified pipeline | End-to-end path, reused ingestion, timing, serialization, draft safeguards | Missing input, no statements/cells, stage exceptions and partial assembly, CLI errors | Execution success provides no assurance about report completeness or review readiness. |
| Evaluation | New tests match by location before scoring, keep missing results out of the compared denominator, and reject shared anchors, wrong document IDs and invalid Decimal references | Wrong value at correct position, expected exclusion with unexpected draft, missing cell and ambiguous shared geometry | Wider reference coverage and independent multi-annotator adjudication are future work. |

The prior suite had 215 test cases. The new suite has **222**, adding two record assembly cases and five evaluator cases. Existing conflict, parsing, execution-failure, precision and approval cases were reused instead of duplicated.

## Benchmark contract and annotation

`SourceAnnotation` records document SHA-256, one-based PDF page, a point inside the original value glyphs in unrotated PDF coordinates, the source row label and column context when available, an excerpt, optional currency and unit evidence, notes, and explicit criteria. `expect_observation` specifies whether the slot should produce a draft. The `expected` mapping is sparse. An absent key was not judged. JSON `null` explicitly expects an unresolved field. Amounts are exact Decimal strings, dates are ISO strings, and reported scale is an integer. `context_required` marks annotations that specifically test disambiguation. Example:

```json
{
  "raw_value": "816.34",
  "account": "current_other_financial_assets",
  "amount": "816.34",
  "reported_scale": 2,
  "period_kind": "instant",
  "period_end": "2025-03-31",
  "period_start": null
}
```

The source transcription records **33 slots**, 16 from FY 2023–24 and 17 from FY 2024–25. **29** expect observations, **two** are printed dashes, and **two** are withheld equity amounts. There were no explicit zero slots in these results. Zero handling is tested with synthetic input. The annotation script encodes manually selected rows and values read from the original reports, then locates those values by independent PyMuPDF source glyphs. It does not read extracted JSON to choose expected values or positions. The source review compared table headings, repeated labels, column years, note markers, and scope evidence. The older unknown scope is a withholding expectation. It is not proof of the issuer's actual perimeter. Printed unit evidence and draft fields left unresolved are separate annotations.

The sample includes balance sheet, profit and loss and cash flow lines, current and comparative figures, current/non-current classifications, totals, subtotals, signed amounts, EPS, opening/closing cash, and repeated lines in supporting blocks. It covers selected anchors rather than complete statements. There is no complete negative set for computing corpus-wide precision, recall or accuracy.

## Denominators and results

`evaluate_financial_result()` matches document and page before checking whether the reference point falls inside a source value rectangle. It does not match by the predicted account or amount. A predicted record cannot earn credit from more than one reference anchor. A missing or ambiguous match contributes to coverage failures. Fields without a unique comparison stay in the annotated count and are marked `not_compared`. Agreement uses the **compared** denominator. The source-link check compares the matched observation and uniquely matched raw slot using their full statement, block, row, and column identities.

| Check | Result and denominator |
|---|---|
| Raw text, extraction status and ingestion eligibility | 33 of 33 each. Includes the two dashes and two withheld equity cells. |
| Expected drafts located | 29 of 29. Zero unexpected observations at the sampled anchors. |
| Exact Decimal amount, reported scale, account, label, statement type and value kind | 29 of 29 each. Exact amount comparison is numerical Decimal equality. Display scale is checked separately. |
| Contextual account subset and source-cell linkage | 18 of 18 contextual account comparisons agreed. All 29 matched observations linked to their uniquely matched ingestion slot. |
| Current/comparative designation, printed column header, period kind and period status | 29 of 29 each. |
| Reporting end evidence | 27 of 27 known ends. Two opening-balance observations correctly retained unresolved dates. |
| Reporting start evidence | 29 of 29 expected unset starts. This includes instants and partial intervals. There were no independently verified explicit interval starts in the sample. |
| Source note references | 13 of 14. FY 2023–24 PDF p. 145 Basic EPS has printed Note 33, which the record does not retain. |

For contextual cases the report scores an additional subset marked `context_required`. Ambiguous and unsupported mapping behavior is explicitly tested in synthetic cases. The source sample provides no general denominator for those classes. Currency and unit checks confirm that the draft stays unresolved, even when the PDF legend is readable. They do not validate currency normalization.

The whole-run checks are **consistency**, separate from source agreement. They count original eligible and ineligible cell identities, assembled records, explicit failures, exclusions, invalid promotions, changed source cells or scopes, and unsupported approvals. For the two reports the run contained 404 eligible assembled observations and 614 accounted-for exclusions, with zero invalid promotions, missing-to-zero conversions, premature normalization fields or approvals. These counts do not expand the annotation denominator.

## Regression, performance and warnings

The comparison retains all ingestion and financial evidence, identities, Decimal strings, and review reasons. It excludes only explicitly listed runtime measurements when comparing repeated runs or saved Task 5.8 JSON. It also compares a direct Task 5.7 extraction and the saved Task 5.7 summaries. Each report was executed three times sequentially in one Windows/Python process from local PDFs, with no cache flush or warm-up exclusion. The JSON records min, median and max for total, ingestion and assembly time, plus page and observation counts. Ingestion dominated the observed time. These two reports do not establish scaling behavior.

| Report | Pages / drafts | Total min / median / max (s) | Ingestion min / median / max (s) | Assembly min / median / max (s) |
|---|---:|---:|---:|---:|
| FY 2023–24 | 198 / 205 | 5.59 / 9.78 / 20.65 | 5.56 / 9.76 / 20.48 | 0.026 / 0.030 / 0.172 |
| FY 2024–25 | 202 / 199 | 5.87 / 6.11 / 6.17 | 5.85 / 6.08 / 6.14 | 0.024 / 0.026 / 0.027 |

The slower FY 2023–24 run is included. The benchmark did not isolate the cause of that variation.

| Report | Ingestion warning occurrences / distinct codes | Review occurrences / distinct codes | Drafts with review reasons | Execution errors |
|---|---:|---:|---:|---:|
| FY 2023–24 | 41 / 4 | 1,363 / 8 | 205 | 0 |
| FY 2024–25 | 29 / 4 | 1,124 / 7 | 199 | 0 |
| Combined | 70 / 5 | 2,487 / 9 | 404 | 0 |

The 2,557 combined occurrences represent different levels. Within ingestion, propagated warnings are counted at their origin. Within a draft, each distinct reason is counted once. A code such as `unresolved_currency_or_units` can describe both an extraction block and every affected draft. Scope codes also appear at both levels. This overlap is intentional. Distinct defects and execution errors require separate interpretation.

## Reproduce and close Task 5

```powershell
.\.venv\Scripts\python.exe -X utf8 data/processed/annotate-financial-benchmark.py
.\.venv\Scripts\python.exe -m pytest -q --junitxml=data/processed/task-59-pytest.xml
.\.venv\Scripts\python.exe -X utf8 -c "from runpy import run_path; run_path('data/processed/run-financial-evaluation.py', run_name='__main__')"
```

The local audit scripts, benchmark, JUnit results and machine-readable report are Git-ignored under `data/processed/`. The runner uses both saved ingestion and financial snapshots plus the Task 5.7 evaluation. The evaluator itself accepts arbitrary typed financial results and source annotations. The report records mismatches rather than changing the reference to match output.

Task 5 meets its intended MVP criteria for reproducible, source-linked draft extraction. The suite passes, both PDF runs preserve prior payloads, all eligible cells are accounted for, and the independent source sample exposes a known note-link limitation. Readiness for calculations remains open. Task 6 needs verified currency and units, verified scope where required, complete or justified period evidence, and validation and reconciliation policies. The original note/currency/scope/period limitations and report-level cash discrepancies stay on the backlog.
