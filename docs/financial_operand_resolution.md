# Task 8.2 financial operand resolution

`resolve_financial_inputs(request, session_factory=...)` is the public database-facing resolver. It uses the existing current-record query, exact record lookup, citation, original producer and validation finding reads. `resolve_operands(request, candidates)` is the PostgreSQL-independent evaluator over detached, already evidenced observations. The caller of the pure evaluator supplies candidates from the authorized sources and verifies any company membership before calling it.

An `AnalysisRequest` requires an explicit document set, metric IDs, period and reporting scope. Optional company ID limits the explicit documents through catalog association. Optional extraction IDs limit the producing extraction. Neither qualifier confers reviewed company identity. Draft consent is required before reading financial inputs. With no pinned IDs, the adapter reads all pages of current candidates for required exact account and statement types and then pins their exact IDs. With pinned IDs, it reads only those versions, including explicit historical versions. A missing or out-of-scope pin fails the requested resolution. Candidate and finding cursors are checked for forward progress.

`OperandResolution` returns one item per requested metric with `resolved`, an optional existing calculation failure status, and named `OperandChoice` entries. These entries carry selected observations and any alternative evidence. Exact amounts, record version, original producer, citation, fiscal dimensions, upstream blockers and use restrictions are preserved. Relevant findings are referenced by validation run and result number, scoped to the record's original producer run and source cell. An unresolved result contains named issues and no metric amount. No ratios are evaluated by the resolver.

## Compatibility and overlap

- Accounts must match the canonical code, statement and metric kind. Values require actual reported and normalized Decimals with verified compatible currency and unit. A reported zero is valid evidence. Missing values and dashes stay missing. Negative balances or signed amounts that contradict the registry sign policy are restricted. A positive presentation of a cash outflow needs direction evidence before its magnitude can be used.
- Instant operands match an exact balance-sheet date. Durations require verified exact start and end dates. Explicit current or comparative column designations are honored. Opening balances require an identified opening instant or a verified prior close on the preceding day. Closing balances require the interval end. Growth requires caller-supplied, nonoverlapping adjacent-year intervals with matching calendar boundaries and comparable lengths. Month-end adjustments and a one-day leap-year difference are allowed. No dates or amounts are inferred and no period is annualized.
- A resolved set uses the same reported entity label, reporting scope, currency, normalized unit and financial measure. Exact reported entity labels are provisional compatibility evidence. There is no foreign exchange or reviewed company inference. A source cell cannot serve as two different slots through multiple record interpretations.
- Distinct eligible records in the same slot remain ambiguous, including equivalent overlaps. The alternatives stay available with citations and original producers. Pin one exact version per contested slot to make the source decision explicit. A separate pinned request resolves the chosen records only. Retain the initial alternatives with the decision. No automatic newest-report preference, summation, or value-based selection is applied.
- Upstream normalization and account-analysis restrictions protect every operand set. Comparison restrictions also apply when the metric compares reporting intervals or combines operands from distinct reports. Approval-only blockers remain visible and do not confer or revoke draft consent. Missing, unresolved or incompatible evidence still blocks resolution irrespective of consent.
- Cross-page reads remain a live view. Exact IDs pin the versions returned by that read, but the resolver does not establish a repeatable snapshot across concurrent pages. For reproducibility retain the selected IDs, source qualifiers, requested periods, blockers and evidence references. Re-run with explicit pins when needed.

## Mold-Tek saved evidence

The assessment consumed saved runtime and benchmark validation observations separately, with reconstructed offline identities. It selected both documents, standalone scope, the interval ending 31 March 2025 (starting 1 April 2024), its preceding annual interval for growth, and the 31 March 2025 instant for balance-sheet metrics. There were no manual pins. This is an offline availability assessment of the saved captures rather than a PostgreSQL query or ratio run.

Both modes had 404 observations and 385 verified reporting periods. The 19 incomplete periods belonged to debt-reconciliation lines. They remain unresolved and are not substituted into any exact registry slot, including complete gross debt. Both modes produced the same status for each requested metric under this selection. Three metrics had every operand selected, but upstream analytical-use restrictions prevented resolution. Seven metrics encountered overlapping candidates. The remaining 21 lacked an account, a dependency, or required evidence. Zero metric operand sets were calculation-ready under this selection. This result describes the chosen saved inputs and existing restrictions.

| Metric | Runtime and benchmark outcome | Main operand evidence |
|---|---|---|
| Gross profit margin | Missing input | Unsupported cost of sales basis |
| Operating profit margin | Missing input | Unsupported operating profit basis |
| Net profit margin | Restricted | Net income and revenue selected, but upstream analytical use restricted |
| EBITDA margin | Missing input | Unsupported operating profit basis |
| Return on assets | Ambiguous | Overlapping opening total assets |
| Return on equity | Missing input | Required opening and closing total equity unavailable |
| Return on invested capital | Missing input | Unsupported operating profit, operating tax and invested capital basis |
| Revenue growth | Ambiguous | Overlapping prior revenue |
| Operating profit growth | Missing input | Unsupported operating profit basis |
| Net income growth | Ambiguous | Overlapping prior net income |
| EPS growth | Ambiguous | Overlapping prior basic EPS |
| CAGR | Ambiguous | Overlapping prior revenue and missing explicit fiscal-year steps |
| Current ratio | Missing input | Required current asset and liability totals unavailable |
| Quick ratio | Missing input | Missing liquid investment evidence and current liabilities subtotal |
| Cash ratio | Missing input | Current liabilities subtotal unavailable |
| Debt-to-equity | Missing input | Complete debt evidence and total equity unavailable |
| Net debt | Missing input | Complete debt and unrestricted cash evidence unavailable |
| Debt-to-EBITDA | Missing input | Unsupported annual operating EBITDA basis |
| Interest coverage | Missing input | Unsupported operating profit and gross interest basis |
| Free cash flow | Missing input | No matching gross cash capex operand |
| Operating cash flow margin | Restricted | Operating cash flow and revenue selected, but upstream analytical use restricted |
| Operating cash flow to net income | Restricted | Operating cash flow and net income selected, but upstream analytical use restricted |
| Capital expenditure intensity | Missing input | No matching gross cash capex operand |
| Free cash flow conversion | Missing input | Future free cash flow dependency |
| Net working capital | Missing input | Required current asset and liability totals unavailable |
| Asset turnover | Ambiguous | Overlapping opening total assets |
| Inventory turnover | Missing input | Unsupported cost of sales basis |
| Days inventory outstanding | Missing input | Future inventory turnover dependency inherits the cost of sales gap |
| Days sales outstanding | Ambiguous | Overlapping opening trade receivables and missing net credit sales |
| Days payable outstanding | Missing input | Required trade payables and net credit purchases unavailable |
| Cash conversion cycle | Missing input | Future inventory, collection and payable days dependencies |

The four saved comparative discrepancies and two potential reclassifications were not resolved or promoted into source authority. Runtime and benchmark evidence remain distinct.

## Task 8.3 handoff

Profitability and growth functions should consume only resolved, pinned operand sets. Retain the existing formula definitions, positive denominator policies and Decimal conventions. Test successful paths using compatible synthetic observations and carry forward blocked or unavailable Mold-Tek results without substituting another account or bypassing review restrictions. No formulas or ratio outputs were implemented in Task 8.2.

The full offline suite passed 926 tests with two skips and SQLAlchemy warnings treated as errors. The skipped cases were opt-in PostgreSQL and unavailable Windows symbolic-link creation. `pip check` passed.
