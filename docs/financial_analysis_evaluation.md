# Integrated financial analysis and evaluation

Task 8 is complete at the implemented offline MVP scope. The analysis pipeline produces provisional calculations, risk evaluations and original validation evidence for an explicitly selected scope. The Mold-Tek assessment used saved source and validation artifacts with local fixture identities. The earlier database fixtures had been rolled back.

## Interfaces and coverage

Call `evaluate_analysis(requests, mode=..., evidence=...)` with typed `AnalysisRequest` objects and an `AnalysisEvidence` bundle, or supply a database `session_factory` for read-only retrieval. Each request defines its metrics, report documents, reporting scope, current and optional prior interval and exact record IDs where required. Requests in a batch share source scope and draft consent. Supply separate bundles for runtime and benchmark work. The database caller must know and label the provenance of the selected records because the database does not provide a universal runtime-versus-benchmark classification. Detached input cannot verify catalog membership.

The pipeline walks each request's metric dependencies before dispatching to the existing category calculators. A dependency uses the same evidence request and retains its own outcome. The resolver and calculator still require the exact requested pins and compatible periods for use of a derived result. Current candidate reads and related findings follow the existing continuation cursors to exhaustion. Explicit pins use exact-version reads. The read interface does not establish a cross-query snapshot under concurrent writes.

Use `trend_metrics` for calculated series and `RiskSelection` for risk rules. Account-based rules take ordered exact record pins within the selected periods. Metric-based rules use the requested series. The serializable `AnalysisResult` includes original requests, metric attempts and blockers, dependencies, trends, risk outcomes, exact observations, source identities, citations, producer references, relevant original findings, coverage counts and provisional status. Findings with no participants can be retained through an original validation run and exact source-statement identity match. The pipeline discloses blocked metrics even when another metric succeeds. `completed` can report zero coverage, `partially_completed` identifies a mixture of calculated and blocked metrics, and `failed` identifies a lineage verification failure. Execution status carries no review or approval authority.

## Consolidated metric inventory

| Family | Executable with sufficient evidence | Unsupported or dependency-blocked |
| --- | --- | --- |
| Profitability and growth | Net profit margin, return on assets, return on equity, revenue growth, net income growth, basic EPS growth, revenue CAGR | Gross profit margin, operating profit margin, EBITDA margin, return on invested capital, operating profit growth |
| Liquidity, leverage and solvency | Current ratio, quick ratio, cash ratio, debt-to-equity, net debt | Debt-to-EBITDA, interest coverage |
| Cash flow and earnings quality | Free cash flow, operating cash flow margin, operating cash flow to net income, capital expenditure intensity, free cash flow conversion | — |
| Efficiency and working capital | Net working capital, asset turnover, days sales outstanding, days payable outstanding | Inventory turnover, days inventory outstanding, cash conversion cycle |
| Total | 21 | 10 |

The twelve risk rules are revenue contraction, profitability deterioration, operating cash flow deterioration, positive earnings with negative operating cash flow, negative free cash flow, negative working capital, deteriorating liquidity, increasing leverage, deteriorating interest coverage, increasing collection days, increasing inventory days and a lengthening cash conversion cycle. Each rule reports its own status, threshold and evidence. [Rule conventions](financial_trend_risk_analysis.md#risk-rules)

Synthetic integration checks reproduced 87.5% free cash flow conversion from 70 free cash flow and 80 net income, and a five-point margin decline with triggering profitability and revenue rules. They also verified missing and restricted dependencies, zero coverage, partial completion, exact citations and producers, reproducibility, evidence-mode matching, safe lineage failures and refusal of ambiguous source attestations. The full offline suite passed **993 tests with two skips**, with SQLAlchemy warnings treated as errors. The skips covered unavailable Windows symbolic-link creation and opt-in PostgreSQL integration. `pip check` passed.

## Mold-Tek source context audit

Original runtime checks returned unresolved `account.context` for mapped revenue, net income, operating cash flow and total assets. The reason was unavailable independent row and context evidence. The validation policy blocks `account_analysis` in this state even with draft consent. Across the 404 observations, a separate 19 had unresolved period verification and reconciliation findings continued to restrict relevant uses.

The existing extracts retained bounded row fragments, nearby headings and raw page text. `source_account_context()` uses a unique ordered primary-statement title, section, exact row and following boundary in the raw page text. It also requires the bounded row and section fragments, exact document and page identity, and a row rectangle aligned with the cited value cell. It rejects duplicate sections or lines, inappropriate intervening headings, ambiguous mappings and mismatched evidence. The deterministic profiles recognize revenue from operations in the income section and net operating cash in the operating section. They use no benchmark annotations or issuer names.

The offline replay supplied the attestations through `ValidationInputs.account_context` and ran `validate_financial_results()` on the two saved assembled reports. Eight original targets passed the existing check. Revenue pins 62, 63, 266 and 267 came from the P&L on PDF pages 145 and 149. Operating cash pins 146, 147, 348 and 349 came from the cash flow statement on PDF pages 148 and 152. Each pair refers to two different value columns on one source row. The replay used new offline validation lineage while retaining the original source identities. All 404 review outcomes remained withheld, with zero approved. Saved historical outcomes and source files were preserved.

| Remaining input | Source evidence and gap |
| --- | --- |
| Net income | Pins 90–91 and 294–295 are the P&L profit-for-the-year line on pp. 145 and 149. The raw page preserves the tax-expense and comprehensive-income boundary, but the selected row retains only its own bounded label. A separate after-tax source profile needs corroborated heading evidence and tests that distinguish profit before tax and comprehensive income. |
| Total assets | Pins 33–34 and 238–239 are the balance-sheet total row on pp. 144 and 148. The bounded row is available. The context workflow still needs independent validation of total ownership and comparison dates, including the equivalent opening balance in the later report. |
| Current assets, current liabilities and total equity | The balance sheets show current section headings and components, with some headings represented as fragments. Equity share capital and other equity are reported, along with total equity **and liabilities**. The saved matrix had no compatible pinned current totals or total equity observation. Supported composition and cross-statement reconciliation would need completeness and sign evidence before using these amounts as totals. |
| Gross cash capex | The cash flow investing section combines property, plant, equipment, intangible assets and capital-work-in-progress movements. Disposal proceeds are separate. A capital movement is insufficient evidence of gross cash paid. Audit explicit note disclosures for cash purchases, including noncash and scope exclusions. |
| Cash and debt composition | The balance sheets report cash and cash equivalents and separate current and noncurrent borrowings and lease lines. Cash and borrowing reconciliations appear on pp. 149 and 153, with cash-note evidence also on pp. 165 and 170. The existing evidence should be reconciled to prove unrestricted cash and complete nonoverlapping debt components, including lease and dash semantics. Saved debt reconciliations still include incomplete periods. |
| COGS, operating profit and gross interest, credit sales and purchases | Materials consumed and overall expenses do not establish COGS. Reported finance costs require verification of gross interest components and operating earnings need a supported account basis. Total sales and purchases do not establish their net credit subsets. |

## Actual saved-evidence coverage

The evaluation used standalone FY 2024–25 and FY 2023–24 flows and the 31 March 2025 instant where required. Earlier unpinned resolution reported seven ambiguous metrics and 21 missing inputs. The orchestration now evaluates dependencies and reports eight ambiguous and 20 missing because the cash conversion cycle receives DSO's ambiguity as well as the other dependency gaps.

| Evidence and selection | Draft metrics out of 31 | Ambiguous | Missing or unsupported | Restricted | Risk outcomes out of 12 |
| --- | ---: | ---: | ---: | ---: | --- |
| Original runtime, unpinned | 0 | 8 | 20 | 3 | 3 restricted, 9 insufficient |
| Original runtime, selected pins | 0 | 5 | 20 | 6 | 3 restricted, 9 insufficient |
| Source-backed runtime replay, unpinned | 1 | 8 | 20 | 2 | 2 evaluated, 1 restricted, 9 insufficient |
| Source-backed runtime replay, selected pins | 2 | 5 | 20 | 4 | 2 evaluated, 1 restricted, 9 insufficient |
| Original benchmark, unpinned | 0 | 8 | 20 | 3 | 3 restricted, 9 insufficient |
| Original benchmark, selected pins | 2 | 5 | 20 | 4 | 3 restricted, 9 insufficient |

The replay's selected pins leave return on assets, net income growth, CAGR, DSO and the cash conversion cycle ambiguous. Net profit margin, EPS growth, operating cash flow to net income and asset turnover remain restricted. The missing group includes unsupported definitions, current balance and composition gaps, gross capex and blocked dependencies. CAGR and DSO also lack independent span or credit evidence. The selected results do not imply a sustained trend.

Each mode retained four unresolved comparative discrepancies, two potential reclassification candidates and 60 reconciliations. The reconciliation outcomes were 38 exact, one within tolerance, 13 missing, four unresolved-period and four not applicable. The participant-free cases were matched by original validation run and statement identity. Recorded finding conclusions stayed intact through replay.

### Independently checked calculations

Offline pin IDs are one-based observation positions. Sources use standalone `set-0001`, PDF page numbers and source row and column keys. The report digest prefixes `ba467f889c84` and `b5eafe3bbbac` identify FY 2023–24 and FY 2024–25. Values below were checked with exact rational arithmetic from the cited source amounts and rounded only to the engine's 34-significant-digit Decimal precision.

| Runtime replay metric | Exact inputs | Formula | Result |
| --- | --- | --- | ---: |
| Revenue growth | 266, FY25 p. 149 `p149:b1:r2/value_1`, INR 78,131.96 lakh. 62, FY24 p. 145 `p145:b1:r2/value_1`, INR 69,864.96 lakh | 100 × (78,131.96 − 69,864.96) / 69,864.96 | 11.83282721409988640943900919717123% |
| Operating cash flow margin | 348, FY25 p. 152 `p152:b1:r24/value_1`, INR 11,041.61 lakh. Revenue pin 266 above | 100 × 11,041.61 / 78,131.96 | 14.13200180822290903747966901124713% |

The equal prior-year revenue in the later report remains separately attributable as pin 267, `value_2`. For risk, the explicit same-report pairs were revenue 267 → 266 and operating cash 349 → 348 (FY25 pp. 149 and 152). Revenue rose INR 826,700,000 and operating cash rose INR 315,991,000 (40.09173147924940051004224976845097%). Contraction and operating cash deterioration did not trigger at zero thresholds. Earnings-versus-cash remained restricted because net income pin 294 lacks independent context.

| Benchmark-assisted metric | Exact inputs | Result |
| --- | --- | ---: |
| Basic EPS growth | 306, FY25 p. 149 `p149:b1:r27/value_1`, INR 18.22/share. 102, FY24 p. 145 `p145:b1:r27/value_1`, INR 20.07/share | −9.217737917289486796213253612356751% |
| Asset turnover | Revenue pin 266. Opening assets pin 33, FY24 p. 144 `p144:b1:r22/value_1`, INR 8,198,224,000. Closing assets pin 238, FY25 p. 148 `p148:b1:r22/value_1`, INR 9,369,047,000 | 0.8895173302671769565119135465036089× |

The benchmark results preserve the explicit pins and their restrictions. All calculated inputs remain draft and company binding remains unverified. [Original benchmark calculation details](financial_calculations.md)

## Task 8 completion and Task 9 handoff

| Task | Verified MVP scope |
| --- | --- |
| 8.1 | Typed architecture and 31-definition registry on the existing 117-account taxonomy |
| 8.2 | Exact candidate selection and persisted or detached lineage with analytical-use restrictions |
| 8.3 | Profitability and growth calculations, including evidenced annual endpoints for CAGR |
| 8.4 | Liquidity and leverage calculations with explicit cash and debt composition |
| 8.5 | Cash flow and earnings-quality calculations with exact capex and dependency evidence |
| 8.6 | Efficiency and working capital calculations with credit-flow and period boundaries |
| 8.7 | Compatible period comparisons, 12 risk rules and original diligence evidence |
| 8.8 | Integrated read-only interface, synthetic ground truth and saved runtime and benchmark evaluation |

Task 9 should consolidate the Phase 1 offline suite and record platform and opt-in integration coverage. Use the exact source, validation producer and metric pins from this evaluation as regression ground truth. Include cold-start and zero-coverage execution, dependency failure propagation, runtime/benchmark separation and existing database verification boundaries. Any live verification should use an explicitly authorized disposable environment. Keep production transaction contention, network-level commit acknowledgement loss, append-only permissions, reviewed company binding and financial approval visible in the Phase 1 closure criteria.
