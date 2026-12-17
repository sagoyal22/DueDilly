# Task 8.3 profitability and growth calculations

`calculate_profitability_growth(request, resolution)` in `src.financial.analysis.calculations` accepts one Task 8.2 operand resolution for a requested profitability or growth metric. It propagates failed resolutions and rechecks successful assignments against the resolver and original record pins before doing arithmetic. The public helpers `divide()` and `round_for_display()` are reusable without changing retrieval or review rules.

Calculated results carry the registry formula, exact Decimal result, output unit, reporting dimensions, pinned observations, citations, producer IDs and upstream restrictions. Blocked results retain the resolution status, diagnostic, selected observations and alternatives. An explicit fiscal-year span travels with CAGR evidence. The result contract also has a dependency lineage field for calculations that consume derived metric results. The executable Task 8.3 formulas consume observations directly.

## Executable formulas

| Metric | Calculation |
|---|---|
| Net profit margin | 100 × net income / operating revenue |
| Return on assets | 100 × net income / average of observed opening and closing assets |
| Return on equity | 100 × net income / average of observed opening and closing equity |
| Revenue, net income and basic EPS growth | 100 × (current − prior) / prior |
| Revenue CAGR | 100 × ((current / prior) raised to (1 / elapsed fiscal years) − 1) |

Gross profit margin, operating profit margin, EBITDA margin, return on invested capital and operating profit growth remain unsupported. They return the existing missing-input status with the registry explanation. No substitute formulas are used.

All division requires a positive denominator. A profit or growth numerator can be negative. Growth from a positive base to zero gives −100%, and growth from a positive base into a loss can be below −100%. Zero and negative prior bases yield `undefined`. A missing prior observation yields `missing_input`; missing prior boundaries yield `unresolved_period`. Incompatible intervals or dimensions are rejected before arithmetic. Profitability is for the selected period, with no automatic annualization.

CAGR requires positive endpoint revenues and a `FiscalYearSpan` supplied with the request. That span includes an integer count, the exact two record IDs, and explicit source or verified external period evidence. Both observed endpoints must be verified full annual intervals on the same fiscal basis. The supplied year count must agree with the elapsed endpoint fiscal years. The engine cannot supply a missing span from elapsed days. Fractional powers use Decimal arithmetic. A nonpositive or inconsistent year count or nonpositive endpoint is undefined.

Addition, subtraction, averages and scaling use an isolated half-even Decimal context sized for the input precision. Division produces up to 34 significant digits. CAGR uses guard precision for division and the power before rounding the final value to 34 significant digits. `round_for_display()` returns a separate quantized half-even Decimal. It leaves the stored result unchanged. A percentage value of 25 means 25%, and `divide()` returns a dimensionless ratio.

## Why the 31-metric Mold-Tek matrix was blocked

Under the original unpinned two-document selection, both saved modes reproduced the [31-metric matrix](financial_operand_resolution.md#mold-tek-saved-evidence).

- **Three complete but restricted.** Net profit margin, operating cash flow margin and operating cash flow to net income had matching operands. The recorded `account.context` check was unresolved on required operands and blocks `account_analysis` under the existing policy. Benchmark annotations cleared the selected revenue check, while the selected net income and operating cash flow checks still blocked the relevant sets.
- **Seven ambiguous.** The affected slots were opening total assets for return on assets and asset turnover, prior revenue for revenue growth and CAGR, prior profit for net income growth, prior basic EPS for EPS growth, and opening trade receivables for days sales outstanding. The overlapping candidates for those slots were equivalent under the resolver's value and dimension comparison. They remain individually attributable to their reports. The four separate comparative discrepancies and two reclassification candidates remain intact. These equivalences do not resolve findings concerning other observations.
- **Twenty-one missing inputs.** Eight registry definitions lack the required canonical basis. Ten more have missing specific accounts or external evidence, including total equity, current totals, gross cash capex, complete debt, unrestricted cash, short-term liquid investments, trade payables and credit purchases. The remaining three depend on future results: free cash flow conversion, days inventory outstanding and the cash conversion cycle. Some ambiguous metrics also have an independent evidence gap, such as CAGR fiscal-year steps or net credit sales for days sales outstanding. The 19 incomplete debt-reconciliation periods still cannot supply complete debt operands.

Approval readiness and a reviewed company binding are separate from these failures. The absent reviewed binding remains visible as a limitation on the calculated draft. Existing account-context restrictions block calculation even when draft consent is granted. Explicit source pins can resolve equivalent overlap, but they do not fix missing definitions, incompatible scope or an actual analytical-use block. No policy relaxation is proposed. Where coverage is needed, obtain independent source-backed context for the required accounts through the existing evidence workflow.

## Saved-evidence calculation results

Each mode was assessed from its own saved observations with offline record identities and the same standalone annual periods as Task 8.2. Neither unpinned mode produced a calculation. The exhaustive two-choice pin trials for eligible profitability/growth overlaps gave the following outcomes.

| Explicit pin trial | Runtime | Benchmark-assisted |
|---|---|---|
| Opening assets for return on assets | Both choices restricted | Both choices restricted |
| Prior revenue for revenue growth | Both choices restricted | Both choices restricted |
| Prior net income for net income growth | Both choices restricted | Both choices restricted |
| Prior basic EPS | Both choices restricted | One calculated draft and one restricted choice |
| Prior revenue for CAGR | Both choices still lack evidenced fiscal-year steps | Both choices still lack evidenced fiscal-year steps |

The benchmark-assisted calculation pinned the following observations. The offline pin numbers are also their one-based positions in the saved benchmark observation array. They are fixture identities, and the source keys identify the exact evidence.

| Operand | Offline pin | Verified interval | Standalone basic EPS | Source |
|---|---:|---|---:|---|
| Current | 306 | 2024-04-01 to 2025-03-31 | INR 18.22/share | FY 2024–25 report, digest prefix `b5eafe3bbbac`, PDF p. 149, set `set-0001`, profit and loss `p149:b1:r27`, column `value_1` |
| Prior | 102 | 2023-04-01 to 2024-03-31 | INR 20.07/share | FY 2023–24 report, digest prefix `ba467f889c84`, PDF p. 145, set `set-0001`, profit and loss `p145:b1:r27`, column `value_1` |

`100 × (18.22 − 20.07) / 20.07` produced the 34-significant-digit Decimal **−9.217737917289486796213253612356751%** before display rounding, or **−9.22%** at two display places. Both observations retain `review.company_binding:unverified` and `needs_review`. The equal prior comparator from the later report still had unresolved account context. The result applies to the pinned benchmark evidence for basic EPS as presented. Independent share-basis adjustment, authoritative report selection and financial approval remain outside this result.

Synthetic ground truth covered positive and negative margins, positive and nonpositive growth bases, sign changes, both average-balance returns, and exact and irrational CAGR examples. It also verified that an altered, blocked or incompatible resolution cannot return a calculated draft. These synthetic results are separate from the saved-evidence outcome.

## Task 8.4 handoff

Reuse the deterministic division and display-rounding foundation, typed metric results, and resolver rechecks for liquidity and leverage. Preserve denominator domains, exact debt and cash evidence requirements, and provisional authority. Leave existing financial validation policies intact.

Task 8.3 is complete at the offline MVP scope. The full suite passed 953 tests with two skips and SQLAlchemy warnings treated as errors. The skips were opt-in PostgreSQL verification and unavailable Windows symbolic-link creation. `pip check` passed. The saved-evidence evaluation ran offline using existing JSON.

## Task 8.4 liquidity, leverage and solvency

Use `calculate_liquidity_leverage(request, resolution)` with the existing operand resolver. It uses the same exact assignment recheck, Decimal arithmetic, positive-denominator rule, display rounding and provisional result contract as profitability and growth.

| Metric | Execution policy | Independently checked synthetic result |
|---|---|---:|
| Current ratio | Reported current assets divided by reported current liabilities at the same instant. | 200 / 100 = 2 |
| Quick ratio | Eligible cash equivalents plus collectible current trade receivables and evidenced liquid short-term investments outside cash, divided by current liabilities. | (50 + 60 + 10) / 100 = 1.2 |
| Cash ratio | Reported cash and cash equivalents divided by current liabilities. Separately reported bank balances and securities are excluded. | 50 / 100 = 0.5 |
| Debt-to-equity | Complete, nonoverlapping interest-bearing debt including leases, divided by total equity. | (50 + 80 + 20) / 300 = 0.5 |
| Net debt | The same gross debt less evidenced unrestricted cash and cash equivalents. A negative result represents net cash. | 150 − 50 = 100 and 50 − 150 = −100 |
| Debt-to-EBITDA | Unsupported. Requires complete debt and verified annual operating EBITDA ending at the debt date. | — |
| Interest coverage | Unsupported. Requires operating profit and separately evidenced gross interest expense. Total finance costs are insufficient. | — |

Quick ratio, debt-to-equity and net debt require `BalanceComposition` in the request, backed by explicit source or independently verified evidence and tied to exact pinned records. The resolver checks the balance date, entity, scope, normalized currency and unit, source-cell uniqueness, and required use restrictions. Each debt composition requires evidence with claims `current_borrowings_covered`, `noncurrent_borrowings_covered`, `current_leases_covered`, `noncurrent_leases_covered` and `complete_nonoverlapping_gross_debt`. These are caller-supplied evidence labels. Supporting excerpts must explain whether a component is separately reported, already included once, or explicitly absent. The calculator never supplies a missing component or a presumed zero. The current taxonomy can use current and noncurrent borrowings and separately reported current lease liabilities. Separate noncurrent lease balances without a supported canonical representation remain outside this calculation unless the cited evidence establishes their inclusion in a pinned balance.

Quick ratio requires separate `quick_cash`, `quick_receivables` and `liquid_short_term_investments` evidence. Other bank balances qualify only when explicitly established as unrestricted and readily marketable outside the reported cash balance. Prepayments, unavailable investments and restricted cash are excluded. Net debt requires `unrestricted_cash` evidence for the full pinned cash operand. A mixed cash balance with no separately supported unrestricted amount remains blocked. The resolver rechecks these assignments and retains their citations, original producers, evidence and restrictions. Composition claims do not confer approval.

Nonpositive current liabilities or equity yield `undefined`. The shared positive-denominator guard also applies to any future supported annual EBITDA or gross interest denominator. Annual earnings never come from assumed interim annualization. Ratio outputs are dimensionless multiples, and net debt retains the compatible normalized currency.

### Saved Mold-Tek assessment

Both saved modes returned zero usable calculations across the seven metrics at the standalone 31 March 2025 instant. Current ratio lacks current asset and liability totals. Cash ratio lacks current liabilities, and its selected reported cash still has unresolved account context. Quick ratio lacks the denominator and eligible quick-asset composition. Debt-to-equity lacks complete debt evidence and total equity. Net debt lacks complete debt and unrestricted-cash evidence. Debt-to-EBITDA and interest coverage returned the unsupported-taxonomy diagnostic.

The two reports' 31 March 2024 cash, trade receivables, and current and noncurrent borrowings each had equal normalized amounts across the two saved observations for that account. Those alternatives remain distinct, and pinning one would leave the missing totals and composition evidence unresolved. No current lease balance was available in either mode for the assessed dates. Some operands, including the current cash and borrowing rows in both modes, still carry `account_analysis` restrictions. Benchmark evidence for one prior noncurrent borrowing observation does not establish complete lease coverage. No source was implicitly selected and the outstanding comparative findings remain unchanged.

The full offline suite passed 961 tests with two skips and SQLAlchemy warnings treated as errors. The opt-in PostgreSQL and unavailable Windows symbolic-link cases were skipped. `pip check` passed. The assessment used saved JSON.

### Task 8.5 handoff

Reuse the shared arithmetic and exact operand rechecks for cash flow and earnings quality. Require gross cash purchase evidence for capex, preserve signed reported cash flow and use the existing denominator and authority policies. Carry free cash flow evidence through any dependent conversion result.

## Task 8.5 cash flow and earnings quality

Use `calculate_cash_flow_quality(request, resolution)` with the same Decimal arithmetic, operand reassessment and provisional result contract as earlier categories.

| Metric | Registered formula | Synthetic ground truth |
|---|---|---:|
| Free cash flow | Signed net operating cash flow − gross cash capex magnitude | 120 − 50 = 70 |
| Operating cash flow margin | 100 × signed net operating cash flow / operating revenue | 24% |
| Operating cash flow to net income | Signed net operating cash flow / net income | 1.5× |
| Capital expenditure intensity | 100 × gross cash capex magnitude / operating revenue | 10% |
| Free cash flow conversion | 100 × free cash flow / net income | 87.5% |

All amounts must cover compatible verified intervals. Signed operating cash and free cash flow can be negative. Presentational rounding is separate from calculated values. Nonpositive denominators return `undefined`. A high or low conversion ratio by itself does not establish earnings quality or wrongdoing.

### Gross capex evidence

Supply `GrossCashCapexEvidence` with one exact source record pin, the actual presentation direction and a source-backed claim `gross_cash_capex_negative` or `gross_cash_capex_positive`. The evidence must establish that the selected canonical `cf_capital_expenditure` line covers gross cash asset purchases with a known scope and sign. Claims and excerpts are supplied by the caller. The resolver checks their source linkage, sign, date, dimensions and use restrictions. It does not infer completeness from a line label alone.

The calculator converts the evidenced signed outflow to a magnitude only at arithmetic time. The pinned reported and normalized values retain their original signs. Reported zero is valid with the same evidence. Missing or contradictory evidence blocks execution. Only one complete pinned total is used, so overlapping lines are never added. Asset disposal proceeds, net investing flows, acquisitions, depreciation and noncash asset changes do not substitute for cash capex, and disposal proceeds are never netted against gross purchases.

### Derived conversion

First calculate free cash flow with exact source pins. Resolve the conversion with explicit record IDs that include those same two financial versions and the net-income version. Supply the free cash flow result through the resolver's `dependencies=(fcf_result,)` argument. The calculator re-resolves and recomputes that dependency using its original capex evidence and exact observations, with the requested period and scope. It checks the original formula, value, output unit, dimensions and operand evidence before using it. A failed dependency propagates its status. A forged value, incompatible interval, wrong pin or restricted operand cannot produce a successful conversion. Successful results retain the full dependency and original citations and producers.

### Saved Mold-Tek evidence

The assessment uses the standalone FY 2024–25 selection from both saved validation modes. Runtime and benchmark results remain separate.

| Metric | Runtime | Benchmark-assisted |
|---|---|---|
| Free cash flow | Missing gross cash capex | Missing gross cash capex |
| Operating cash flow margin | Restricted | Restricted |
| Operating cash flow to net income | Restricted | Restricted |
| Capital expenditure intensity | Missing gross cash capex | Missing gross cash capex |
| Free cash flow conversion | Missing usable free cash flow dependency | Missing usable free cash flow dependency |

Neither mode calculated any of the five metrics. Both retained signed operating cash flow and had sufficient period-matched values for the operating cash flow margin and income ratio. Explicit pins retained the restrictions. The selected operating cash and profit observations still have unresolved `account.context`. Benchmark support for the selected revenue observation does not clear those restrictions. Neither saved capture contains a canonical gross cash capex observation. Combined asset movements and disposal proceeds cannot fill it. There was no ambiguous same-slot result for this FY 2024–25 selection. Historical overlapping source observations and their comparative and reconciliation findings were preserved.

The earlier explicitly pinned benchmark-assisted EPS growth calculation remains separate. This task adds no runtime or benchmark-assisted Mold-Tek cash flow results.

The full offline suite passed 969 tests with two skips and SQLAlchemy warnings treated as errors. The skips were opt-in PostgreSQL verification and unavailable Windows symbolic-link creation. `pip check` passed.

### Task 8.6 handoff

Reuse the calculation foundation and verified opening and closing balance alignment for efficiency and working capital. Preserve the exact denominators, actual reporting-period days and dependency evidence. Do not infer missing cost of sales, credit sales or credit purchases.

## Task 8.6 efficiency and working capital

`calculate_efficiency_working_capital(request, resolution)` executes the registered working capital and efficiency policies with the shared Decimal and exact operand rechecks.

| Metric | Formula policy | Execution |
|---|---|---|
| Net working capital | Current assets − current liabilities at the same instant. This uses all reported current items. | Executable. Negative results are valid. |
| Asset turnover | Operating revenue divided by average opening and closing total assets. | Executable. Both reconciled date positions must be evidenced and the average must be positive. |
| Inventory turnover | Cost of sales divided by average opening and closing inventory. | Unsupported. Cost of sales is outside the canonical taxonomy. |
| Days inventory outstanding | Actual inclusive days divided by inventory turnover. | Blocked by the unsupported dependency. |
| Days sales outstanding | Actual inclusive days × average opening and closing trade receivables / net credit sales. | Conditional on exact source-backed net credit sales. |
| Days payable outstanding | Actual inclusive days × average opening and closing trade payables / net credit purchases. | Conditional on exact source-backed net credit purchases. |
| Cash conversion cycle | Inventory days + collection days − payable days. | Blocked by DIO. A negative cycle would be valid if all dependencies could be verified. |

An opening balance must be an evidenced opening instant or verified prior close on the preceding day. The closing balance matches the selected interval end. The shared resolver checks canonical account, scope, issuer evidence, currency, normalized unit and source identity. Neither balance can be inferred or replaced by the other. Day-based metrics include both verified endpoints. Leap years and partial intervals use their actual day count. No annualization or fixed 365-day assumption is applied.

`CreditFlowEvidence` supplies an exact normalized Decimal amount, verified period and financial dimensions, a closing record pin and source evidence with the `net_credit_sales` or `net_credit_purchases` claim. The caller supplies evidence of the amount and its basis. The resolver checks the source linkage and dimensional agreement and retains that evidence in the result. It does not infer credit terms or derive new values from the source excerpt. Total revenue cannot stand in for credit sales. Cost of sales and materials consumed cannot stand in for credit purchases. Payable subcategories, current liabilities and inventory expenses do not substitute for the registered balance totals.

The dependency verifier reconstructs each submitted result from its exact observations and formula path. It checks the recalculated value, period and lineage before using it. Unsupported, missing, incompatible or restricted dependencies block the parent result. An external inventory turnover number cannot unlock DIO or the cash conversion cycle. Approved financial data remains outside this calculation layer.

Synthetic checks produced net working capital of 100 and −50 and asset turnover of 1.25× on average assets of 400. With average trade balances of 60, verified credit sales of 600 over a 366-day year produced 36.6 collection days. Verified credit purchases of 300 over a 91-day partial period produced 18.2 payable days. Missing opening balances, unsupported inventory operands, zero or negative denominators, incompatible periods and validation restrictions remained blocked.

### Saved Mold-Tek results

Both unpinned saved modes returned the same outcomes for the standalone FY 2024–25 interval and 31 March 2025 balance date. Net working capital lacked current totals. Inventory turnover lacked cost of sales and blocked DIO and the cash conversion cycle. DPO lacked matching trade-payable totals and net credit purchases. Asset turnover had equivalent overlapping opening total assets. DSO had equivalent overlapping opening trade receivables and independently lacked net credit sales. Explicit receivable pins still left DSO blocked. The existing four comparative discrepancies and two reclassification candidates remain separate.

Both runtime asset-turnover pin choices remained restricted by `account.context`. One benchmark-assisted choice calculated a provisional **0.8895173302671769565119135465036089×** using the following offline pins and normalized INR amounts.

| Operand | Offline pin | Source | Amount |
|---|---:|---|---:|
| Operating revenue, 1 April 2024 to 31 March 2025 | 266 | FY 2024–25 report, digest prefix `b5eafe3bbbac`, PDF p. 149 | 7,813,196,000.00 |
| Opening total assets, verified close 31 March 2024 | 33 | FY 2023–24 report, digest prefix `ba467f889c84`, PDF p. 144 | 8,198,224,000.00 |
| Closing total assets, 31 March 2025 | 238 | FY 2024–25 report, digest prefix `b5eafe3bbbac`, PDF p. 148 | 9,369,047,000.00 |

The average assets were INR 8,783,635,500.00. The equal alternative opening pin 239 remained restricted. The selected observations stay `needs_review`, retain the unverified company-binding limitation, and preserve reconciliation restrictions on the two balances. This benchmark result does not confer runtime authority. Runtime coverage stayed zero, and the earlier benchmark-assisted EPS result remains separate.

The full offline suite passed 975 tests with two skips and SQLAlchemy warnings treated as errors. The skipped cases were opt-in PostgreSQL and unavailable Windows symbolic-link creation. `pip check` passed. The Mold-Tek assessment used saved JSON.

### Consolidated 31-metric implementation inventory

| Category | Executable with suitable evidence | Unsupported or blocked by dependency |
|---|---|---|
| Profitability (7) | Net profit margin, return on assets, return on equity | Gross profit margin, operating profit margin, EBITDA margin, return on invested capital |
| Growth (5) | Revenue growth, net income growth, basic EPS growth, revenue CAGR with evidenced fiscal span | Operating profit growth |
| Liquidity and leverage (7) | Current ratio, cash ratio, quick ratio with eligible composition, debt-to-equity with complete debt, net debt with complete debt and unrestricted cash | Debt-to-EBITDA, interest coverage |
| Cash flow and earnings quality (5) | Free cash flow, operating cash flow margin, operating cash flow to net income, capital expenditure intensity, free cash flow conversion. Capex and dependent results require exact evidence. | — |
| Efficiency and working capital (7) | Net working capital, asset turnover, DSO with net credit sales, DPO with net credit purchases | Inventory turnover, DIO, cash conversion cycle |
| **Total** | **21** | **10** |

### Task 8.7 handoff

Trend analysis and financial risk indicators can consume exact provisional metric results with their period, dimension and evidence contracts. Carry forward unavailable states and dependency failures. Assess compatible series explicitly and preserve comparative conflicts. A metric or trend alone supplies no approved financial judgment.
