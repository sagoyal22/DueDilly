# Financial analysis design

Task 8.1 defines the contracts and 31 metric policies for provisional analysis. The registry is a read-only mapping in `src.financial.analysis.registry.METRIC_REGISTRY`. Its formula strings are descriptive. This task adds no evaluation, operand selection, comparison, or risk-scoring engine.

## Architecture and contracts

| Responsibility | Boundary |
|---|---|
| Requests, dimensions, pinned evidence and results | `src/financial/analysis/contracts.py` defines the typed contract and exact JSON serialization. |
| Metric definitions | `registry.py` defines stable IDs, named operands, canonical references, dependencies, scope of support, units, period relationships and denominator rules. |
| Operand resolution | Task 8.2 resolves explicit source candidates, pins their original versions, and checks source, authority, period and dimension compatibility. |
| Calculations | A later module should implement deterministic Decimal functions by metric identity. Formula text is never executed. |
| Trends and comparisons | A later module should compare comparable periods and preserve evidence gaps and conflicts. |
| Risk indicators and orchestration | Later modules should consume typed metric results and retain all contributing observations, restrictions and diagnostics. |

`AnalysisRequest` identifies metrics, the authorized document set, reporting scope and period, an optional comparison period, and optional pinned record IDs. `allow_draft` defaults to false. `OperandRequirement` binds a name to one canonical account, derived metric or explicit evidence requirement. It declares financial kind, period kind, window and sign policy. Days-based dependencies carry their output unit in the referenced metric definition.

`SelectedObservation` uses the existing `FinancialValue`, `ReportingPeriod`, citation, exact producer and use-restriction contracts. It keeps reported entity evidence, fiscal resolution, Decimal values, upstream readiness blockers and relevant finding references. Its status remains `needs_review`. A result includes the metric ID, status, unit, operands, dimensions and structured issues. A calculated result requires a finite Decimal and pinned inputs. An unavailable result carries a diagnostic and no numerical amount. JSON serialization uses strings for Decimals, ISO dates, and the original citation and producer IDs.

| Status | Meaning |
|---|---|
| `calculated_draft` | Arithmetic succeeded with explicit draft consent and task-specific checks. The result remains provisional. |
| `missing_input` | A required source observation, evidence requirement or dependency is unavailable. |
| `ambiguous_input` | Multiple plausible inputs or conflicting evidence prevent an exact choice. |
| `incompatible_dimensions` | Scope, reporting entity, measure, currency, unit or presentation context differs. |
| `unresolved_period` | Required boundaries or relationships lack adequate reporting-period evidence. |
| `undefined` | The expression falls outside its arithmetic domain, such as a nonpositive required denominator. |
| `restricted` | Draft consent or a required use or readiness gate prevents calculation. |

## Metric registry and taxonomy coverage

**Direct** means the canonical accounts exist. **Derived** means the definition consumes a registered result and inherits its requirements, including unsupported or evidence-dependent inputs. **Additional evidence** means current accounts alone cannot establish at least one required operand or relationship. **Unsupported** identifies a missing canonical basis that prevents this version from resolving a core operand. These are taxonomy and contract classifications. Suitable Mold-Tek inputs and permitted calculations still require separate evidence checks.

The registry contains 14 directly supported, three derived, six additional-evidence and eight unsupported definitions.

Percent results use percentage points (for example, 12.5 means 12.5%). Times are dimensionless multiples. Currency results retain the compatible normalized currency. Days use the actual reporting interval. All division metrics require a strictly positive denominator. Subtraction metrics without division have no denominator. Growth adds a positive prior-base rule. CAGR also requires a positive current endpoint and positive elapsed whole fiscal-year count. Exact account codes and operand windows are specified in the registry.

| Metric ID | Formula policy and output | Support and limits |
|---|---|---|
| `gross_profit_margin` | 100 × (operating revenue − cost of sales) / operating revenue. Percent. | Unsupported. Neither gross profit nor cost of sales is canonical. Materials consumed is insufficient. |
| `operating_profit_margin` | 100 × operating profit / operating revenue. Percent. | Unsupported. No canonical operating profit. Profit before tax is insufficient. |
| `net_profit_margin` | 100 × reported profit after tax / operating revenue. Percent. | Direct. Period profit excludes OCI, and the measure does not claim owners' attributable profit. |
| `ebitda_margin` | 100 × (operating profit + included D&A expense) / operating revenue. Percent. | Unsupported. Requires operating profit and matching D&A included once. |
| `return_on_assets` | 100 × profit after tax / average opening and closing total assets. Percent. | Direct. Requires both actual endpoint balances. |
| `return_on_equity` | 100 × profit after tax / average opening and closing total equity. Percent. | Direct. Requires matching profit and equity perimeter, and positive average equity. |
| `return_on_invested_capital` | 100 × operating profit × (1 − operating tax fraction) / average invested capital. Percent. | Unsupported. Requires operating tax and opening/closing operating assets less non-interest-bearing operating liabilities. |
| `revenue_growth` | 100 × (current operating revenue − prior operating revenue) / prior. Percent. | Direct. Match comparable intervals. |
| `operating_profit_growth` | 100 × (current operating profit − prior operating profit) / prior. Percent. | Unsupported. Operating profit is unavailable in the taxonomy. |
| `net_income_growth` | 100 × (current profit after tax − prior profit after tax) / prior. Percent. | Direct. Preserve scope, profit perimeter and positive prior base. |
| `eps_growth` | 100 × (current basic EPS − prior basic EPS) / prior. Percent. | Direct. Match basic per-share basis and verify split and share-basis compatibility. |
| `cagr` | 100 × ((current annual operating revenue / prior annual operating revenue) raised to (1 / elapsed fiscal years) − 1). Percent. | Additional evidence. Revenue only in v1. Verify distinct like-basis annual endpoints and elapsed fiscal years. |
| `current_ratio` | Current assets / current liabilities at the same instant. Times. | Direct. Uses reported totals. |
| `quick_ratio` | (Cash equivalents + net collectible current trade receivables + unrestricted liquid short-term investments outside cash) / current liabilities. Times. | Additional evidence. Verify liquidity and inclusion without overlap. No current-assets-minus-inventory proxy. |
| `cash_ratio` | Reported cash and cash equivalents / current liabilities. Times. | Direct. Narrow reported-cash convention excludes other bank balances and separately reported securities. |
| `debt_to_equity` | Complete gross interest-bearing debt, including leases / total equity. Times. | Additional evidence. Borrowings alone do not establish debt composition or complete lease coverage. |
| `net_debt` | Complete gross interest-bearing debt, including leases − unrestricted cash and cash equivalents. Currency. | Additional evidence. Preserve net cash as a negative result. |
| `debt_to_ebitda` | Gross debt / verified annual EBITDA ending at the debt date. Times. | Unsupported. Requires complete debt and annual operating EBITDA. No interim annualization. |
| `interest_coverage` | Operating profit / gross interest expense. Times. | Unsupported. Requires operating profit and a clean interest expense measure. Aggregate finance costs may include other items. |
| `free_cash_flow` | Net operating cash flow − gross cash capex outflow magnitude. Currency. | Direct. Requires specific gross purchases rather than a net asset movement. |
| `operating_cash_flow_margin` | 100 × net operating cash flow / operating revenue. Percent. | Direct. Uses net operating cash, which differs from cash generated before operating tax payments. |
| `operating_cash_flow_to_net_income` | Net operating cash flow / profit after tax. Times. | Direct. Earnings base must be positive. |
| `capital_expenditure_intensity` | 100 × gross cash capex outflow magnitude / operating revenue. Percent. | Direct. Requires a matching gross cash capex observation. |
| `free_cash_flow_conversion` | 100 × free cash flow / profit after tax. Percent. | Derived. Uses net income as the base and inherits free cash flow requirements. |
| `net_working_capital` | Current assets − current liabilities at the same instant. Currency. | Direct. Uses reported totals including financing and cash items. |
| `asset_turnover` | Operating revenue / average opening and closing total assets. Times. | Direct. Period turnover uses both endpoint balances. |
| `inventory_turnover` | Cost of sales / average opening and closing inventory. Times. | Unsupported. Materials consumed is insufficient. |
| `days_inventory_outstanding` | Actual period days / inventory turnover. Days. | Derived. Inherits the unsupported cost of sales requirement. |
| `days_sales_outstanding` | Actual period days × average opening and closing trade receivables / net credit sales. Days. | Additional evidence. Total revenue is not a credit sales proxy. |
| `days_payable_outstanding` | Actual period days × average opening and closing trade payables / net credit purchases. Days. | Additional evidence. Cost of sales and materials consumed are not credit purchases. |
| `cash_conversion_cycle` | Inventory days + collection days − payable days. Days. | Derived. All component periods and reporting scopes must agree. |

## Calculation and authority policies

- Use finite Decimal operands and keep their original reported precision. Future arithmetic should use a private context with enough precision for exact intermediate addition, subtraction and multiplication, and a documented 34-significant-digit minimum for division and noninteger powers. Use round-half-even for inherently rounded operations and separate presentation rounding from stored results. Do not cast financial values to float.
- Preserve the displayed signs. Convert an expense or capex outflow to magnitude only after the presentation and direction are verified. A reversal, credit or ambiguous sign requires an explicit decision. Keep an evidenced zero as zero and missing values as missing.
- Use verified reporting boundaries and consistent duration windows. Instant inputs and duration amounts are different dimensions. For averages, require two compatible observed balances, an explicit opening balance or verified prior close for the opening boundary, and a closing value at the interval end. Do not forward-fill a missing endpoint. Compute period days inclusively from the actual dates. Never assume 365 days or annualize interim flows by default.
- Prior-period growth compares verified like-basis windows across the same scope and issuer with appropriate period and presentation evidence. CAGR uses whole fiscal-year steps between comparable verified annual endpoints. Period label, elapsed days or ordering alone cannot establish the relationship.
- Require a compatible metric kind, normalized currency and unit, issuer perimeter and reporting scope. Keep consolidated and standalone inputs separate and avoid automatic FX conversion. EPS requires matching per-share conventions. A matching reporting label alone cannot verify a company binding.
- Explicit draft consent is necessary and does not satisfy a use restriction. Task-specific checks must refuse unusable, conflicting or incomparable required inputs. Carry forward every upstream blocker, use restriction and relevant unresolved finding. An outstanding approval-only requirement can coexist with a provisional result only if the required analytical use is permitted. Mathematical success never authorizes or certifies an observation.
- Use `query_financial_records()` for candidate selection, `get_financial_record(record_id)` to pin exact versions, `get_financial_source()` and `get_validation_producer()` for their origin, and `query_validation_findings()` for relevant findings. Preserve distinct reports and comparative disclosures. The resolver must not silently replace a pinned historical value with a current head or elevate benchmark evidence to runtime authority.

## Task 8.2 handoff

Build input and operand resolution against the existing read interfaces. Resolve canonical account, window, scope and unit constraints with exact source and producer identities. Report missing evidence, ambiguity and incompatibility explicitly. Support derived prerequisites without pretending unavailable accounts or proxy values exist. Preserve draft consent, actual use restrictions and original findings for later calculation, trend, risk and orchestration work.

The full offline suite passed 908 tests with two skips and SQLAlchemy warnings treated as errors. The opt-in PostgreSQL and unavailable Windows symbolic-link cases were skipped. `pip check` passed.

[Taxonomy](financial_taxonomy.md) · [Validation](financial_validation.md) · [Financial findings](financial_findings.md) · [Financial queries](financial_queries.md) · [Persistence integration](persistence_integration.md)

Task 8.2 implements the operand-selection boundary and records actual saved-data availability for all 31 metrics. [Financial operand resolution](financial_operand_resolution.md)

Task 8.3 implements the provisional profitability and growth calculation boundary, including evidence-backed revenue CAGR and Decimal display rounding. [Financial calculations](financial_calculations.md)

Task 8.4 adds deterministic liquidity and leverage execution with exact source-backed balance composition for quick assets, debt and unrestricted cash. [Financial calculations](financial_calculations.md#task-84-liquidity-leverage-and-solvency)

Task 8.5 adds signed cash flow arithmetic, exact gross cash capex evidence, and recomputed free cash flow lineage for conversion. [Cash flow and earnings quality](financial_calculations.md#task-85-cash-flow-and-earnings-quality)

Task 8.6 adds working capital, asset turnover, and credit-evidenced collection and payable days. Inventory turnover and its dependent cycle remain blocked by missing cost of sales. The calculation guide inventories all 31 definitions. [Efficiency and working capital](financial_calculations.md#task-86-efficiency-and-working-capital)

Task 8.7 adds provisional period comparisons, individual deterministic risk rules and structured retrieval of existing validation evidence. The trend interface checks comparable intervals, exact evidence, calculation policies and permitted analytical uses. The saved Mold-Tek runtime coverage remains zero. Task 8.8 inherits the source-backed account context and operand availability gaps documented in the assessment. [Trend and risk analysis](financial_trend_risk_analysis.md)

Task 8.8 integrates read-only candidate retrieval, metric and dependency dispatch, trends, risks and related original validation evidence. The original saved runtime baseline remained at zero. An offline validation replay using source-backed context for revenue and operating cash produced two provisional calculations with explicit selection. The separately labeled benchmark results retain their own evidence. Task 8 is complete at the offline MVP scope. [Integrated evaluation and Task 9 handoff](financial_analysis_evaluation.md)
