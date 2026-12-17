# Financial validation · Phase 1 Task 6.1

Task 6.1 defines policies and assesses the fields already available on immutable financial drafts. It creates no replacement observations, resolves no missing evidence, and grants no financial approval.

## Architecture and API

`src/financial/validation/models.py` defines validation targets, evidence, policy descriptors, checks and results. `policies.py` defines the ordered rule catalog and `assess_observation(observation, evidence=(), disclosure_required=False)`. The API consumes the current `FinancialObservation` and optional source evidence. It reuses the canonical taxonomy, the value parser and the typed source cell. It does not enter the extraction pipeline or rerun ingestion. A fixed function and a small rule catalog are enough at this stage, so there is no plugin framework or rule engine.

A `ValidationTarget` can identify a document, statement, block, or source observation. A check stores its stable rule ID through its policy, its dimension, target, outcome, reason and supporting evidence. Severity and affected uses follow from the check. A result contains each rule once per target. There is no separate issue object that repeats the same finding. A caller can query `result.blockers_for("calculation_approval")`. An empty result from that query does not grant approval.

## Outcomes and severity

| Outcome | Meaning |
|---|---|
| `passed` | The specific check succeeded with the supplied evidence. Presence and independent verification are separate checks. |
| `failed` | The supplied values violate a rule. Examples include a noneligible source or a sign that disagrees with raw text. |
| `unresolved` | Required evidence is missing or contradictory. |
| `not_applicable` | The rule does not apply to this metric or requested use. |
| `not_evaluated` | The required verification or dataset-level computation has not been performed. |

A finding is **informational** when it passes, does not apply, or is deferred without blocking the requested use. A failed or unresolved check with no blocked use is a **warning**. A **blocking** finding has one or more designated uses that cannot proceed, including a deferred check required by that use. An **execution error** indicates a check could not run due to an operational failure. It is represented as a not-evaluated check with execution-error severity and retains any declared use restrictions. The preliminary implementation does not synthesize errors from review reasons and does not catch programming errors as data findings.

## Validation dimensions

| Dimension | Preliminary check | Later verification and policy |
|---|---|---|
| Source | Check citation completeness on the typed source, one-based identity and original eligibility. Retain the raw token and box. | Match document hash, run and page bounds to trusted storage. Missing note links block disclosure use when requested, while basic numeric use can remain unaffected by that note alone. |
| Numerical | Reuse the existing parser to compare exact Decimal amount, displayed scale and sign. A missing or withheld token cannot establish a zero. The financial model already rejects nonfinite amounts. | Audit parser behavior against additional layouts and locale conventions without replacing raw evidence. |
| Account | Check canonical code, mapping status, source label, statement and metric kind. Flag known ambiguity. | Verify supporting hierarchy and meaningful distinctions between details, reported subtotals and supporting-table items. Do not choose an account from repeating text alone. |
| Entity and scope | Check company-ID presence and recorded scope independently. Unknown or explicitly conflicting scope stays unresolved. | Verify company and perimeter from applicable evidence. Cross-scope comparison stays blocked unless an explicit, supported comparison policy applies. |
| Period | Check endpoint completeness and compatibility with the account's instant/interval and opening/closing semantics. | Establish exact boundaries and comparative role. A year-end date by itself does not establish a start date. |
| Currency and units | Check the existing verification flags. Currency is not applicable to share counts, percentages and ratios, while units or conventions still matter. | Verify applicable denomination and scale from evidence. Monetary statement factors must never be inherited by per-share amounts, shares, percentages or ratios. |
| Normalization | Check whether amount, target unit and convention version were recorded. | Use exact Decimal arithmetic and auditable factors. Preserve reported literal, sign, precision, amount and unit. Normalized precision and rounding belong to a versioned policy, with an explicit identity conversion when appropriate. |
| Accounting consistency | Mark reconciliation not evaluated on a single observation. | Evaluate compatible observations together and attach the finding at the relationship's scope. |

## Evidence and readiness

`ValidationEvidence` carries the applicable target, excerpt, evidence kind and basis, method, optional PDF page and bounding box, and review explanation. The policy only accepts supplied evidence compatible with the assessed source identity. Original text still lives on the observation and its source. An inherited header's source coordinates must come from its original reference, so this layer does not assign the current cell page to that header.

Evidence can be **explicit source** text, **source-supported contextual derivation**, **verified external or user-supplied information**, or an **unsupported assumption**. Explicit captions can support stated units. Nearby rows or linked headers can support context when the relationship is documented. External or user-supplied verification requires authority, applicability, and an audit trail. No such verification is performed in Task 6.1. Unsupported assumptions remain review evidence only. Preserve opposing excerpts together and mark contradictions unresolved. Do not settle them with generic ranking scores.

Readiness has six distinct layers:

1. **Source extraction eligibility** permits a cell to enter the draft workflow under the existing ingestion rules.
2. **Observation assembly** creates one source-linked draft and preserves unresolved fields.
3. **Validation completeness** depends on whether the required checks for a specific use have been performed with adequate evidence.
4. **Normalization readiness** requires trustworthy account and numeric evidence, relevant currency and a verified unit convention. A normalization blocker is different from an approval blocker.
5. **Calculation-ready approval** still follows the existing `FinancialObservation` gate and proposed database approval contract. Task 6.1 only records barriers. It does not create a competing status or automatically change review status.
6. **Comparison or reconciliation compatibility** is relational. Two approved values may have different entity, scope, fiscal boundaries, units, metric semantics, or versions. A reconciliation pass establishes only the specific aggregate relationship checked.

Observation checks can be assessed independently. Statement and document findings should be stored at their applicable scope and linked to affected observations during later integration. The baseline below deliberately counts per-observation checks. Shared scope or unit concerns can therefore produce many occurrences.

## Future reconciliation policy

- Define versioned relationships with required canonical accounts, coefficient signs, required or optional inputs, and supported presentation variants. Candidates include assets against liabilities and equity, reported income and expense subtotals, profit before tax and tax components versus profit after tax, operating/investing/financing flows against reported movement, opening cash plus movement and applicable bridge items against closing cash, and primary cash against supporting disclosures. Printed signs and layouts may differ. Include foreign exchange and other bridge items when the relevant relationship and evidence warrant them. [IFRS Foundation, IAS 7 cash flow classification and reconciliation](https://www.ifrs.org/issued-standards/list-of-standards/ias-7-statement-of-cash-flows.html/)
- Require selected runs, compatible entity and scope, complete aligned intervals or appropriately related instants, and verified currency and normalized units. Select the correct primary or supporting source and avoid counting both a reported subtotal and its components in one operand. Missing inputs stay unresolved. Duplicate candidates or conflicting values block selection until the relationship has an evidenced choice.
- Use Decimal arithmetic and retain the reported result, computed result, signed and absolute difference, and relative difference when a nonzero comparison base is defined. Choose a tolerance per relationship from the precision and scale of each displayed amount, count and signs of contributing inputs, and any reporting policy. An amount rounded to the nearest displayed increment can contribute up to half that increment of rounding uncertainty if the convention is verified. A universal tolerance is inappropriate. Relative difference near zero needs special handling.
- Separate an in-tolerance finding under a documented policy, an unresolved residual, a blocking incompatibility, and actual execution failure. A residual printed in the source remains part of its evidence. The prior cash residual is not automatically a rounding event or an extraction defect. No relationships are calculated in Task 6.1.

## Duplicate and comparative policy

A repeated citation can point to the same source cell. Two different cells remain different observations even when their account, date and amount match. A supporting disclosure may intentionally repeat a primary figure, and a later report can carry a prior period's comparative figure. These are candidates for linkage or comparison. Preserve all sources and choose the eligible source role and run explicitly for each use. Different scopes or fiscal windows cannot be collapsed on label or year. Conflicting comparatives should retain both amounts and the distinguishing evidence. Call a difference a restatement only when source evidence identifies it as such. No merge, deletion or preferred-run rule is implemented.

## Preliminary assessment and reproduction

Both local PDF runs are compared with saved Task 5 financial and ingestion payloads. Only measured ingestion durations are excluded from parity. Assessment leaves all 404 drafts in their original review status. The separate report counts pass/fail/unresolved/not-applicable/not-evaluated by dimension, issue occurrences, and unique affected observations. A pass checks the described field or structural criterion. This assessment is not an independent accuracy benchmark or complete validation. The source benchmark and known EPS note limitation remain unchanged.

| Dimension | Passed | Failed | Unresolved | Not applicable | Not evaluated |
|---|---:|---:|---:|---:|---:|
| Source | 808 | 0 | 0 | 404 | 0 |
| Numerical | 404 | 0 | 0 | 0 | 0 |
| Account | 404 | 0 | 0 | 0 | 404 |
| Entity and scope | 199 | 0 | 609 | 0 | 404 |
| Period | 142 | 0 | 262 | 0 | 404 |
| Currency and units | 0 | 0 | 808 | 0 | 404 |
| Normalization | 0 | 0 | 404 | 0 | 404 |
| Accounting consistency | 0 | 0 | 0 | 0 | 404 |
| **Total** | **1,957** | **0** | **2,083** | **404** | **2,424** |

The 6,868 checks produced 4,507 blocking occurrences across 12 distinct rules and 404 affected observations. All 404 remain `needs_review`, with zero approvals. The 199 recorded-scope passes check the presence of the newer report's classification. They do not independently verify it.

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -X utf8 -c "from runpy import run_path; run_path('data/processed/evaluate-validation-policies.py',run_name='__main__')"
```

The local evaluation script writes per-observation checks and grouped counts under Git-ignored `data/processed/`.

## Currency and reporting units

Task 6.2 adds a separate, immutable denomination decision for each draft. `collect_unit_declarations` reads existing ingestion outputs once. It recognises explicitly worded presentation policies on notes pages with a unique statement-set owner, complete legends above statement tables, and geometrically associated block captions and column declarations. Callers can provide already-associated declarations at any supported scope. Raw row labels and explicit percentage or ratio suffixes can supply metric-specific cell evidence. Policy text may span PDF lines. The optional local evaluator attaches a source text-block rectangle when a unique match is available. No PDF is opened per observation.

`resolve_currency_units` checks document, statement-set, statement, block, row, column and run identities as applicable. Precedence from broadest to most specific is document, statement set, statement, table, column, row and cell. Currency and units are selected independently. Specific source-supported exceptions can override broad declarations. Different values at the highest applicable scope produce a conflict with the competing evidence retained. An all-amounts statement legend applies on its cited page. It may extend across a detector-linked continuation to a single unambiguous destination block with matching value-column headers and no local declaration. An ambiguous page, uncertain geometry or an unrelated table cannot establish inheritance.

Explicit denomination tokens resolve to selected ISO 4217 codes. An isolated dollar sign, pound sign, backtick or unqualified word such as “rupees” cannot establish a code. The supported monetary factors are 1 for explicit base/whole units, 1,000 for thousands, 100,000 for lakhs or lacs, 1,000,000 for millions, 10,000,000 for crores and 1,000,000,000 for billions. Missing scale evidence leaves the multiplier unset. Each factor is exact and separate from the untouched reported amount.

Per-share amounts require a per-share convention, such as an explicitly denominated row in a mapped basic or diluted EPS section. A document or statement-set currency may supply the denomination, while its monetary scale never supplies the per-share scale. Share counts use count units, percentages retain the printed percent convention, and ratios retain an explicit times convention. Percentages and ratios get no monetary multiplier. The account classification alone cannot establish a convention.

`CurrencyUnitResolution` carries the full observation identity, metric, independent field statuses, exact factor and review dispositions. Each field keeps the original declaration, method and supporting or conflicting evidence. `assess_observation(..., currency_units=resolution)` maps verified fields to passed and conflicts to unresolved. It leaves unrelated checks and the historical draft reasons intact. The new result can mark a previous currency/unit review reason as addressed without editing the draft.

### Source evidence and spot check

Pages below are one-based PDF pages. Both foreign-currency accounting policies say the financial statements are presented in Indian rupees and describe INR as both functional and presentation currency. The FY 2023–24 policy is on PDF p. 155 (source paragraph bounds approximately 314.50, 633.10, 557.83, 683.47). The FY 2024–25 policy is on p. 159 (314.50, 657.10, 557.82, 706.57).

The original rendered statement legends show “All amounts in ₹ lakhs, unless otherwise stated”. Extracted legends have a literal backtick at the rupee position. Balance sheet, profit and loss, and both cash-flow pages carry the legend in each report. The cash breakdown and net debt reconciliation share the continuation page caption, with no separate scale declaration identified beside those blocks. The resolver uses the extracted word “lakhs” for scale and the explicit policy for monetary currency. It leaves the incorrectly decoded character untouched. EPS rows on pp. 145 and 149 explicitly show “Basic (in ₹)” and “Diluted (in ₹)” under their earnings-per-share headings. They supply INR per share at factor 1 for both reporting columns.

The evaluator checked 14 selected reported tokens against the original PDF words at the saved coordinates, seven per report. The source review also checked the accounting policy text, rendered monetary legends and both EPS labels. This sample checks these layouts and declarations. It establishes no cross-company accuracy rate.

| Selected current-period source value | FY 2023–24 | FY 2024–25 | Verified unit |
|---|---:|---:|---|
| Property, plant and equipment | 46,711.51 · p. 144 | 54,076.03 · p. 148 | INR lakhs |
| Revenue | 69,864.96 · p. 145 | 78,131.96 · p. 149 | INR lakhs |
| Net profit | 6,658.56 · p. 145 | 6,055.23 · p. 149 | INR lakhs |
| Cash generated from operations | 9,701.08 · p. 148 | 12,642.06 · p. 152 | INR lakhs |
| Closing cash in supporting breakdown | 30.58 · p. 149 | 49.26 · p. 153 | INR lakhs |
| Basic EPS | 20.07 · p. 145 | 18.22 · p. 149 | INR per share |
| Diluted EPS | 20.07 · p. 145 | 18.22 · p. 149 | INR per share |

### Validation comparison

| Report | Balance sheet monetary | Profit and loss monetary | Profit and loss per share | Cash flow monetary | Total |
|---|---:|---:|---:|---:|---:|
| FY 2023–24 | 61 | 40 | 4 | 100 | 205 |
| FY 2024–25 | 60 | 40 | 4 | 95 | 199 |
| **Total** | **121** | **80** | **8** | **195** | **404** |

All 404 have verified currency, units and convention. Each dimension has zero unresolved, conflicting or not-applicable decisions in this sample. The 396 monetary observations use factor 100,000, and eight per-share observations use factor 1. No eligible observations from these two reports exercise share count, percentage or ratio behavior. The 614 excluded cells remain excluded, including the unresolved equity amounts.

| All validation checks | Task 6.1 | Task 6.2 |
|---|---:|---:|
| Passed | 1,957 | 3,169 |
| Failed | 0 | 0 |
| Unresolved | 2,083 | 1,275 |
| Not applicable | 404 | 404 |
| Not evaluated | 2,424 | 2,020 |
| Blocking occurrences | 4,507 | 3,295 |
| Observations approved | 0 | 0 |

Task 6.2 clears 1,212 currency/unit/convention blocking occurrences. The 3,295 remaining occurrences cover account context, company and scope, period boundaries and verification, normalization records and trace, and reconciliation. The approval checks still block all 404 drafts. Both original financial payloads and both standalone and embedded ingestion payloads match their respective baselines, with measured ingestion durations excluded from comparison.

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m notebooks.evaluate_currency_units
```

The evaluator expects the saved Task 5 and Task 6.1 baselines under `data/processed/`. It writes `data/processed/currency-unit-assessment.json`, including per-observation evidence, checks, counts and sample source locations. Supported layouts and open issues are tracked in [Known limitations](known_limitations.md).

## Reporting entity and scope verification

Task 6.3 verifies the named reporting company and reporting perimeter against the supplied annual report. `collect_entity_scope_evidence` reuses detector evidence for explicit statement and audit headings, corporate disclosures and subsidiary context. It adds paired CIN and legal name fields, dated auditor opinion statements, company-information wording in linked notes and explicit related-party cross-references to notes in the annual report. Collection reads the existing page text once per report. The evaluator reopens the original PDF once to check raw excerpts and attaches unrotated rectangles where a unique source location is recoverable.

`resolve_entity_scope` assembles one immutable decision per document hash and statement-set key. Legal identity requires converging declarations from at least two source methods, including one linked to the set. A reported CIN is retained when paired with the source name. Case, typographic hyphens and a terminal “Ltd.” can be reconciled with “Limited”. An explicitly paired abbreviation can be kept as an alias, and similar names or incompatible identifiers remain conflicts. The CIN is a reported legal identifier. Company master-data binding, an internal database company ID and external registry verification remain separate work.

An explicit perimeter declaration needs an applicable relationship. A document-level issuer declaration can corroborate identity. Document-level scope cannot be inherited by multiple sets. A related-party reference to scope-labeled notes within the annual report can be assigned to its single detected set. A dated opinion binds by the statement-set reporting date, with the legal name used to disambiguate if necessary. Shared notes or unresolved links remain contextual. Direct declarations of both standalone and consolidated for one set create a scope conflict. Facts about subsidiaries, associates or joint ventures describe corporate structure. They cannot establish scope by themselves. A historical date or unrelated document or set is excluded with a recorded reason. Scope derived from an individual statement requires a clear statement-set association. Cell and block declarations alone cannot establish the perimeter of the full set.

`EntityScopeDecision` preserves the reported company label, original ingestion scope, source-verified name and identifier, resolved scope, evidence and conflicts, and the exact observation identities it covers. `assess_observation(..., currency_units=..., entity_scope=...)` reassesses the three entity and scope checks only. Joint verification covers source-document identity and perimeter. Other validation rules still govern comparability and calculation approval.

### Source findings

The listed-entity fields name **Mold-Tek Packaging Limited** and show CIN **L21022TG1997PLC026542** in both reports. The reporting sections explicitly pair the legal name with the abbreviation **MTPL**. The main auditor opinions say “We have audited the financial statements of Mold-Tek Packaging Limited” and identify the balance-sheet date. They supply company evidence and leave the scope unlabeled. The accompanying notes identify the same company under “Company information”.

| Evidence | FY 2023–24 PDF page | FY 2024–25 PDF page |
|---|---:|---:|
| Listed entity name, CIN and abbreviation | 69 | 72 |
| Principal audit opinion | 134 | 138 |
| Balance sheet heading | 144 | 148 |
| Company-information note | 150 | 154 |
| Explicit standalone declaration | 125 | 45 |

FY 2023–24 p. 125 says the related-party transactions are “included in the Notes to the standalone financial statements within the Annual Report.” It names notes included in this report and applies to its only identified statement set. The original extraction still records `unknown`. The FY 2024–25 directors refer to the “standalone financial statements of the Company, forming part of the Annual Report” on p. 45. The raw record already reflects this classification. The reports supply no conflicting standalone-versus-consolidated declaration for either set.

FY 2024–25 p. 197 contains present-tense references to subsidiary lending, while the directors (p. 37), corporate structure section (p. 74), governance report (p. 130) and auditor (p. 146) report no subsidiaries. The dated p. 197 table and current loans note (p. 170) list employee advances only. The report supplies no named subsidiary borrower or dated and quantified loan in that credit-risk passage. The outstanding disclosure issue does not contradict the explicit standalone perimeter and remains in the derived review evidence. [Financial findings](financial_findings.md#ff-001-inconsistent-subsidiary-lending-disclosures)

### Validation comparison

| Report | Set | Observations | Ingestion scope | Verified scope |
|---|---|---:|---|---|
| FY 2023–24 | `set-0001` | 205 | Unknown | Standalone |
| FY 2024–25 | `set-0001` | 199 | Standalone | Standalone |

Both sets and their 404 observations are source-verified for one distinct company. All 404 resolve to standalone, with zero consolidated, unknown or conflicting perimeters. The scorecard clears 404 company, 205 scope and 404 joint verification blockers. The earlier subsidiary disclosure remains a separate open finding.

| All checks | Task 6.2 | Task 6.3 |
|---|---:|---:|
| Passed | 3,169 | 4,182 |
| Failed | 0 | 0 |
| Unresolved | 1,275 | 666 |
| Not applicable | 404 | 404 |
| Not evaluated | 2,020 | 1,616 |
| Blocking occurrences | 3,295 | 2,282 |
| Observations approved | 0 | 0 |

Both financial payloads match their original saved baselines. Standalone and embedded ingestion payloads match after removing measured runtimes. Task 6.2 evidence and decisions and all unrelated checks match exactly. The 2,282 remaining blocking occurrences concern account context, period boundaries and verification, normalization records and trace, and reconciliation. This source check covers two reports from one company.

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m notebooks.evaluate_entity_scope
```

The evaluator uses the saved ingestion and financial baselines and the Task 6.2 assessment under `data/processed/`. It writes `data/processed/entity-scope-assessment.json` with excerpts, evidence lineage, statement sets, affected identities and validation comparisons.

## Fiscal period completion and verification

Task 6.4 adds a derived `FiscalPeriodDecision` containing the original and enriched `ReportingPeriod`, the cell target, verification status, method, source and conflict evidence, an applicable calendar convention and review reasons. `collect_fiscal_declarations` reads the source text once for explicit annual calendars, dated reporting-year fields and calendar exceptions. Automatic assignment of issuer-wide declarations requires a single identified statement set. Reviewed evidence can be scoped to a set, statement, block, column or row. `collect_fiscal_columns` indexes physical value columns and their locally aligned temporal headers. It keeps supporting blocks separate, including when the detector links their page to a primary statement.

`verify_fiscal_period` uses canonical account semantics and the existing period resolver. The local date establishes the endpoint. The statement-set heading and its endpoint establish current versus comparative context. A specific dated interval may override a general calendar when it is applicable to the same column or reporting endpoint. Equally applicable conflicting claims stay unresolved. For a derived annual interval, the column must explicitly indicate an annual period and its end must match the disclosed calendar. The proposed dates must join at the correct month and day, including leap years. A calendar change, shortened or extended year, or 52-/53-week convention requires explicit endpoints when the normal calendar is unsafe. Explicit ranges support interim and irregular periods. Unsupported cases retain their original dates and a partial, unverified, unresolved or conflicting status.

A physical snapshot column can verify compatible balance-sheet and closing accounts. A flow still needs its interval. A separate `As at` reconciliation column may support a closing borrowing snapshot while withholding the start of movements. An opening date needs an applicable explicit date or convention. “At the beginning of the year” in an annual cash-flow row establishes the first day of that year once its boundaries are verified. “Opening balance” alone does not identify which day to use. A source-supported previous-close convention can derive the prior closing day separately. This preserves the distinction between the previous period-end date and the next period-start date. Repeated comparative observations each retain their original source.

### Source evidence and findings

| Evidence | FY 2023–24 PDF | FY 2024–25 PDF |
|---|---|---|
| Recurring annual calendar | p. 119, “The financial year of the Company is from 1st April to 31st March” | p. 127, “The financial year of the Company is April 01 to March 31” |
| Explicit dated issuer reporting field | p. 69, “1st April, 2023 to 31st March, 2024” | p. 72 names FY 2024–25 and supplies no start date |
| Auditor opinion and statement year-end | p. 134, 31 March 2024 and the year ending on that date | p. 138, 31 March 2025 and the year ending on that date |
| Balance sheet, profit and loss and cash flow headers | pp. 144, 145, 148–149 | pp. 148, 149, 152–153 |
| Opening cash and borrowing wording | p. 149 | p. 153 |

The audit periods and the directors' disclosures corroborate the annual year-end context. The equity statements also show opening dates of 1 April and closing dates of 31 March for the respective columns (FY 2023–24 pp. 146–147, FY 2024–25 pp. 150–151). Equity remains outside the eligible sample. The capital structures and accounting policies supply context, and the selected statements have no identified abbreviated or extended reporting period. The evaluator independently checks 36 selected current and comparative source headers, including opening labels and a borrowing movement in each report.

| Original period group | Verified in Task 6.4 | Withheld |
|---|---:|---:|
| 142 populated snapshots | 142 | 0 |
| 254 partial intervals | 239 | 15 net-debt movements |
| 8 unresolved opening balances | 4 opening cash snapshots | 4 opening borrowing snapshots |
| **404 observations** | **385** | **19** |

FY 2023–24 verifies 61 balance-sheet, 44 profit-and-loss and 91 cash-flow observations, with seven partial and two unresolved cash-flow periods. FY 2024–25 verifies 60 balance-sheet, 44 profit-and-loss and 85 cash-flow observations, with eight partial and two unresolved cash-flow periods. There are no conflicting cases in this evaluated sample. Of the 385 verified, 203 have explicit dates (142 snapshot endpoints and 61 intervals). The other 182 use a supported derivation, including four opening cash dates derived by applying the row convention to the supported interval start. Opening cash is 1 April 2023 and 1 April 2022 in the FY 2023–24 report, and 1 April 2024 and 1 April 2023 in the FY 2024–25 report. Closing cash uses each local March 31 endpoint. Opening borrowings retain their missing reference date.

| All checks | Task 6.3 | Task 6.4 |
|---|---:|---:|
| Passed | 4,182 | 4,810 |
| Failed | 0 | 0 |
| Unresolved | 666 | 442 |
| Not applicable | 404 | 404 |
| Not evaluated | 1,616 | 1,212 |
| Blocking occurrences | 2,282 | 1,654 |
| Observations approved | 0 | 0 |

Task 6.4 resolves 628 blockers. The 19 withheld observations each retain boundary and verification blockers. Other blockers concern account context, normalization and reconciliation. Both financial payloads match exactly. Standalone and embedded ingestion payloads match after excluding measured runtimes. All prior currency/unit and entity/scope decisions and nonperiod checks match exactly.

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m notebooks.evaluate_fiscal_periods
```

The evaluator reads the saved ingestion and financial baselines and the Task 6.2 and 6.3 assessments under `data/processed/`. It writes `data/processed/fiscal-period-assessment.json` with statement and semantic group counts, sources, original and enriched periods, and regression checks.

## Financial value normalization

Task 6.5 transforms eligible reported magnitudes into canonical units. `normalize_financial_value` consumes one immutable draft and its existing `CurrencyUnitResolution`. It checks source eligibility, cell identity and bounds, the exact source parse including sign and scale, metric compatibility and the verified currency, unit and convention evidence applicable to that cell. It uses the resolver's supplied multiplier and checks it against the verified denomination. It reuses the currency resolver for evidence replay. Missing evidence, unsupported conventions, incompatible decisions, malformed numbers and excluded inputs return typed outcomes.

| Metric | Canonical unit | Transformation |
|---|---|---|
| Monetary | Verified presentation currency code, such as INR | Use the verified factor for base units, thousands, lakhs, millions, crores or billions |
| Per share | Currency per individual share, such as INR/share | Use the factor from the verified per-share convention |
| Share count | Individual shares | Use the verified share-count scale |
| Percentage | `percent` | Preserve the percentage magnitude. 12.50% becomes `12.50 percent`. Converting to a fraction requires an explicit later operation. |
| Ratio | `times` | Preserve an explicitly verified times magnitude |

A private Decimal context uses enough digits for the complete coefficient product and traps rounding. Its exponent range uses the implementation's supported Decimal limits. Arithmetic signals and invalid input return a diagnostic. Binary floats, discretionary rounding and exchange rates are absent from the transformation. Multiplication by an integer preserves the reported Decimal exponent in the result. The original display scale remains a separate field. The source-implied increment is the exact factor multiplied by 10 to the negative reported scale. An amount reported to two places in lakhs has a 1,000-unit increment in base currency. This indicates what one displayed step represents. No measurement accuracy or rounding-error bound is inferred.

`NormalizationDecision` retains the original cell identity and raw text, and reuses `FinancialValue` for the reported amount, scale, currency, unit, multiplier, and normalized amount and unit. `NormalizationTrace` records the applied factor, convention, operation, exact display increment, and currency, unit and convention evidence. The policy version is stored in the derived value. The original draft remains available through its source identity. `verify_normalization_trace` replays the original parse, evidence resolution and arithmetic, checking Decimal representations as well as numeric equality. JSON evaluation serializes the Decimals as strings.

Numerical unit transformation answers whether a source magnitude can be expressed in another unit of the same dimension. Fiscal periods, verified reporting identity and remaining account-context checks continue to govern downstream interpretation and approval. A missing fiscal start or opening date can coexist with a successfully normalized amount. The derived result resolves no period evidence. The existing approval contract and broader validation-use blockers remain in force.

### Assessment and reproduction

Both reports yielded 404 eligible normalization results, with 404 replayable traces and zero normalization blockers. The 396 monetary observations use INR and factor 100,000. The eight earnings-per-share observations use INR/share and factor 1. All 404 transformations use the verified-factor method. Synthetic tests exercise other scales and metrics, including raw percentages and times ratios. The evaluator checked 36 original tokens and independently recomputed their results with exact rational arithmetic. All 19 observations with incomplete fiscal periods have normalized amounts and still carry their original period blockers.

| Report | Balance sheet monetary | Profit and loss monetary | Profit and loss per share | Cash flow monetary | Total |
|---|---:|---:|---:|---:|---:|
| FY 2023–24 | 61 | 40 | 4 | 100 | 205 |
| FY 2024–25 | 60 | 40 | 4 | 95 | 199 |

| All checks | Task 6.4 | Task 6.5 |
|---|---:|---:|
| Passed | 4,810 | 5,618 |
| Failed | 0 | 0 |
| Unresolved | 442 | 38 |
| Not applicable | 404 | 404 |
| Not evaluated | 1,212 | 808 |
| Blocking occurrences | 1,654 | 846 |
| Observations approved | 0 | 0 |

The evaluator compares both original extraction payloads, both ingestion representations excluding measured runtimes, all prior enrichment decisions, and all other validation checks. All 614 previously excluded slots remain excluded. The 846 remaining blockers include 404 account-context, 404 reconciliation, and 38 period blockers. The independent recomputation covers 36 selected tokens across two reports from one company.

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m notebooks.evaluate_normalization
```

The runner reads the saved ingestion, financial, and Task 6.2 through 6.4 assessments. It writes the Git-ignored `data/processed/normalization-assessment.json`. See the [database normalization handoff](database_design.md#13-financial_records--normalization-handoff) for future persistence.

## Duplicate and comparative observation analysis

Task 6.6 groups eligible observations by a candidate economic key. `ComparativeInput` references the existing observation, entity and scope decision, fiscal decision and normalization trace. `assess_comparability` requires compatible verified dimensions and a source-linked, eligible cell. Its key includes a stable reporting entity identifier, scope, canonical account and taxonomy category and line kind, statement, exact period kind and boundaries, opening or closing semantics, metric, currency, normalized unit and supplied disclosure dimensions. A source-confirmed CIN or an existing company identity accompanies the verified entity decision. A label or matching number alone cannot establish a match.

The source-cell identity remains distinct. It contains the document hash, set, statement, block, row and column. Report year-end and optional publication date establish source context, and current/comparative designations remain on individual members. Hash grouping narrows pair generation to one candidate key at a time. Exact repeated references are listed separately. Conflicting interpretations of one source are withheld. Multiple members at the same granularity in one document require review, and different statement sets within one document do not establish equivalence. A narrowly defined bridge recognizes that the primary and supporting closing cash lines measure the same total. Other categories, roll-forwards and component lines keep their own definitions. Different issuer, scope, periods or dimensions do not generate automatic cross-key pairs.

`CandidateGroup` stores all members. `Comparison` retains both reported and normalized amounts, scales, factors, display increments, source pages, labels and rectangles, with deterministic finding IDs. Absolute difference is exact Decimal arithmetic. Relative difference is absolute difference divided by the absolute first amount, at 34 significant digits with half-even rounding. A zero first amount leaves relative difference empty. When available, the publication date determines ordering, followed by report year-end and a stable source key. A nonzero difference within half the sum of the displayed increments is a possible rounding explanation only. Formal reconciliation tolerances belong to Task 6.7.

Exact agreements, primary/supporting agreements, incompatible or ambiguous contexts, and cross-report discrepancies have distinct classifications. Exact reciprocal values and offsetting changes in related current/non-current accounts can produce separate hypotheses. Declaring a revision or restatement requires an explicit source citation already associated with the original and later cells. No authoritative source is selected automatically.

### Both report results

| Report | Assessed | Grouped | Withheld | Within-report agreements |
|---|---:|---:|---:|---:|
| FY 2023–24 | 205 | 196 | 9 | 2 |
| FY 2024–25 | 199 | 189 | 10 | 2 |
| **Combined** | **404** | **385** | **19** | **4** |

There are 287 candidate groups, including 191 singletons and 96 multi-member groups. Of the latter, 94 span reports. All 101 generated pairs are comparable and none are ambiguous in this sample. There are 97 exact agreements (93 cross-report and four within reports), four discrepancies, zero possible display-rounding matches and zero confirmed restatements or revisions. Two reclassification signals link the four differences. There were no repeated references to the same cell. All 19 withheld observations have incomplete fiscal evidence. Singletons were not tested against incompatible groups.

| Statement | Candidate groups | Cross-report exact | Cross-report differences | Within-report exact |
|---|---:|---:|---:|---:|
| Balance sheet | 91 | 28 | 2 | 0 |
| Profit and loss | 66 | 22 | 0 | 0 |
| Cash flow | 130 | 43 | 2 | 4 |

Original source glyphs were independently checked for 24 selected cells, including all four discrepancy pairs. The exchange gain and government grant amortisation adjustments for FY 2023–24 are exactly reversed across the reports. The other current/non-current liabilities for 31 March 2024 show opposite INR 85,000 changes and corresponding changes in the supporting notes. Neither finding is a confirmed restatement. The previous cash-flow residual remains a separate reconciliation question. [Financial findings](financial_findings.md)

`account.context` requires independent verification of the mapping context and any conflicts. This exploratory match run performs no full reassessment of that rule. Zero passed, zero failed and all 404 remain not evaluated. Comparative findings are a separate review artifact and add no approval rule. All 6,868 check outcomes are identical to Task 6.5, with 5,618 passed, 38 unresolved, 404 not applicable and 808 not evaluated. There remain 846 blocking occurrences and zero approvals.

Both original financial payloads, all 404 normalized values and traces, prior decisions and 614 exclusions were preserved. Standalone and embedded ingestion payloads match after excluding measured runtimes. The samples cover two reports from one company. Further issuer layouts and reviewed presentation mappings remain open.

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m notebooks.evaluate_comparatives
```

The runner uses the saved ingestion, financial and Tasks 6.2–6.5 assessments under `data/processed/`. It writes the Git-ignored `data/processed/comparative-assessment.json`.

## Accounting reconciliation

Task 6.7 adds source-scoped equations through `ReconciliationRule`, `ReviewedLayout` and `ReconciliationResult`. `reconcile` groups by document, run, statement set, extracted statement and source-column designation. The operands must agree on verified legal entity, scope, currency, monetary dimension and relevant disclosure contexts. For a stock-flow rule the opening snapshot must match the first day of the verified interval, and the closing snapshot must match its end. A differently dated opening convention needs a separately supported rule. The engine preserves every source identity and uses only the local report and selected set. Repeated candidates remain ambiguous. Supporting disclosure components must come from the same table block.

The rule definitions use the existing taxonomy and distinguish totals from components. The notebook binds presentation-dependent rules to reviewed snippets from the original PDFs. Optional rows become required only when the source layout establishes them with their coefficients. Missing operands and printed dashes remain unavailable. Alternate statement arrangements or separately presented cash adjustments require a source-supported layout and an applicable canonical operand. The equity statement remains outside the eligible sample.

| Rule | Expected expression for the reported result |
|---|---|
| `bs.equation` | `total_equity_and_liabilities` → `total_assets` |
| `bs.equity_liabilities` | `total_equity + total_liabilities` → `total_assets` |
| `bs.asset_maturity` | `total_current_assets + total_noncurrent_assets` → `total_assets` |
| `bs.liability_maturity` | `total_current_liabilities + total_noncurrent_liabilities` → `total_liabilities` |
| `bs.equity` | `equity_share_capital + other_equity` → `total_equity` |
| `pl.income` | `revenue + other_income` → `total_income` |
| `pl.expenses` | `material_costs + inventory_changes + employee_benefits + finance_costs + depreciation_amortization + other_expenses` → `total_expenses` |
| `pl.before_tax` | `total_income − total_expenses` → `profit_before_tax` |
| `pl.after_tax` | `profit_before_tax − current_tax − deferred_tax_expense`, minus applicable `prior_year_tax` → `net_income` |
| `cf.operating` | `cf_cash_generated_from_operations + cf_income_taxes_paid`, with source-signed tax → `cf_operating_cash` |
| `cf.net` | `cf_operating_cash + cf_investing_cash + cf_financing_cash` → `cf_net_cash_change` |
| `cf.rollforward` | `cf_opening_cash + cf_net_cash_change` → `cf_closing_cash` |
| `cf.supporting_closing` | `cf_cash_breakdown_closing` → `cf_closing_cash` |
| `cf.supporting_components` | `cf_cash_on_hand_component` plus the source-applicable bank line or the current-account and cash-credit lines → `cf_cash_breakdown_closing` |
| `cf.borrowings` | Opening plus proceeds, less positive-labeled repayments, plus signed fair-value adjustments and the applicable current borrowing movement → `cf_debt_reconciliation_closing` |

The borrowing codes are `cf_debt_reconciliation_opening`, `cf_debt_reconciliation_proceeds`, `cf_debt_reconciliation_repayments`, `cf_debt_fair_value_adjustment`, and either `cf_debt_reconciliation_current_proceeds` or `cf_debt_reconciliation_current_net`. The cash-component alternatives are `cf_bank_balance_component`, `cf_current_account_component` and `cf_cash_credit_component`.

The engine sizes a private Decimal context for the exact calculation and traps rounding. Signed residual is expected minus reported. Relative residual is absolute residual divided by absolute reported value with 34-digit half-even rounding. A zero denominator leaves it empty. A supported nearest-increment policy allows half the sum of each source increment weighted by the absolute equation coefficient, including the reported result. This bound assumes the participating displayed amounts were individually rounded to the applicable increment. It measures numerical compatibility and establishes neither cause nor materiality.

`index_reconciliations` associates only actual participants with their equation results. An observation passes when every applicable finding is exact or within a justified bound. An unexplained discrepancy fails the check. Missing, ambiguous, incompatible or incomplete fiscal evidence leaves it unresolved. Execution errors are separately recorded. An assessed observation outside every applicable equation receives not applicable. The existing policy applies blocking findings to reconciliation use. Approval and the other validation dimensions retain their original gates.

### Results and reproduction

The balance sheet headline equation is exact in all four report columns. The evaluated profit-and-loss income, expense and tax equations also agree exactly. All four cash opening-to-closing equations agree using each reported net change. The FY 2024–25 current cash-flow subtotal equation retains a +INR 1,000 residual, within the INR 2,000 bound justified by PDF p. 161. The older policy's wording “nearest lakhs” does not explicitly specify the two-decimal increment, so the runner leaves its tolerance unset. The four comparative differences remain separately traceable. [Financial findings](financial_findings.md)

Across 404 observations the engine evaluates 60 rule instances. The results include 38 exact agreements, one agreement within a supported tolerance, 13 with missing inputs, four unresolved borrowing periods, and four not applicable. No unexplained residual, ambiguous input, incompatible context or execution error occurred in this sample. Sixteen representative equations were independently recomputed using original source glyphs and exact rational arithmetic. Missing published or extracted balance-sheet subtotals account for 12 instances. The other missing input is an FY 2023–24 cash-credit dash. All 19 previously incomplete debt periods remain unchanged.

The 60 rule instances reached 144 distinct observations. At observation level, 106 pass, 38 remain unresolved, and 260 are not applicable. All other validation dimensions match Task 6.6. Passed checks increase from 5,618 to 5,724, unresolved from 38 to 76, and not applicable from 404 to 664. Not evaluated decreases from 808 to 404, and failed remains zero. Blocking occurrences decrease from 846 to 480, comprising 404 account-context, 38 period and 38 reconciliation occurrences. All 404 observations, transformation traces, earlier enrichment decisions, 614 exclusions and four comparative discrepancies remain intact. Approval remains zero.

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m notebooks.evaluate_reconciliation
```

The runner reads the saved Tasks 6.2–6.6, ingestion and financial artifacts. It writes the Git-ignored `data/processed/reconciliation-assessment.json`, including report, statement, period, rule, participant and evidence detail.

## Financial review and approval readiness

Task 6.8 implements an automated gate for **within-report calculation approval readiness**. It returns `approval_ready` or `withheld` in an immutable `ApprovalDecision`. The original observation, derived interpretation, validation results, explicit policy version, evidence, binding and use restrictions remain available. Even a ready interpretation remains `needs_review` until an actual authorized human review. This workflow does not create human events or change the existing `FinancialObservation` approval invariant. Company linking requires external evidence binding the source-verified legal identifier to an existing company ID. A report's CIN alone supplies no such internal link.

`verify_account_context` checks that the existing mapper, label, account, metric, statement and row agree. It requires independent, cell-attributed evidence with a source page and bounds. The evaluator associates the pre-existing selected benchmark assertions with cell coordinates, verifies the original PDF glyph and reporting column, and locates applicable headings at their original positions. The verifier replays account matching using independently located context in place of inferred hierarchy. Conflicting source labels, definitions or hierarchy fail. Missing, unattributed or insufficient evidence remains unresolved. A successful mapper result supplies no independent evidence on its own.

`assess_approval` reruns the validation checks for the source. Passing requires original eligibility and provenance, exact parsed value, canonical account and verified context, verified company and scope, complete and verified period, currency where required, applicable units and conventions, normalized amount with replayable trace, and the applicable reconciliation policy. Missing, failed, unresolved or unevaluated required checks withhold readiness. A documented nonmonetary exemption can satisfy the currency or additive monetary reconciliation requirement. The structural domain invariant remains a second gate on the derived interpretation. Historical review reasons and ambiguity remain attached to the original source.

The 260 Task 6.7 `not_applicable` reconciliation checks meant no implemented equation involved those observations. For approval, the distinction is explicit. The eight EPS observations lie outside additive monetary reconciliation and are exempt from that rule. The other 252 are monetary observations outside the supported catalog and are now `not_evaluated` for approval. The 38 unresolved checks and 106 passes retain their outcomes. The existing reconciliation validation policy still governs the reconciliation use. Approval additionally treats absent applicable coverage as a blocker. Historical Task 6.7 artifacts retain their original interpretation.

Normalization readiness, record approval, suitability for a specific calculation, cross-report comparability and authoritative source selection require different evidence. An accurate source interpretation can carry a comparison restriction. FF-002 and FF-004 restrict comparison and source selection for the eight affected cells. FF-001 restricts disclosure-dependent interpretation of the two current-loan observations linked to the affected notes. FF-003 stays visible on four participants and carries no extra restriction because the exact +INR 1,000 residual is within the p. 161-supported INR 2,000 bound. Its underlying cause remains unknown. None of these findings selects an authoritative row or disqualifies unrelated observations. [Financial findings](financial_findings.md)

### Both report results

The review assessed 404 observations. Account context passed for the 29 selected source cells (14 in FY 2023–24 and 15 in FY 2024–25) and remained unresolved for the other 375. No account-context check failed, was not applicable, or remained unevaluated. The sample includes 29 independently located labels and 26 observations with independently located headings. These are selected cells from two reports, and do not establish account-mapping accuracy across all observations.

FY 2024–25 current revenue of 78,131.96 lakhs (PDF p. 149) and the supporting cash breakdown total of 49.26 lakhs (p. 153) pass evidence and reconciliation gates, and are held for the missing company binding. Current other financial assets of 816.34 lakhs (p. 148) pass the hierarchy check and still lack reconciliation coverage and a company binding. Opening borrowings remain held for the unresolved date and roll-forward as well as missing account context and company binding.

| Validation result | Task 6.7 | Task 6.8 |
|---|---:|---:|
| Passed | 5,724 | 5,753 |
| Failed | 0 | 0 |
| Unresolved | 76 | 451 |
| Not applicable | 664 | 412 |
| Not evaluated | 404 | 252 |
| Blocking validation occurrences | 480 | 703 |
| Approved observations | 0 | 0 |

The readiness gate records 1,107 blocking occurrences, comprising the 703 validation occurrences and 404 missing verified links to an internal company record. There are six distinct combinations of required rule and unsatisfied status or readiness requirement. All 404 remain `needs_review`, with zero calculation-ready, approval-ready or approved observations. The synthetic complete case establishes that the gate can return readiness with an evidenced company binding. All 19 original period gaps, 614 exclusions, four comparative discrepancies, and original observation and enrichment payloads remain preserved.

### Reproduction

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m notebooks.evaluate_approval
```

Run with the saved extraction artifacts, the selected source annotations and the Tasks 6.2–6.7 assessments. The evaluator writes Git-ignored `data/processed/approval-assessment.json`.

## Unified validation pipeline

Task 6.9 provides `validate_financial_results` for one or more precomputed extraction results and `validate_pdfs` for one or more original PDFs. It runs source integrity, currency and units, entity and scope, fiscal periods, normalization, comparative analysis, reconciliation, account context, and approval readiness in dependency order. Source integrity cross-checks the actual table cell and page as well as upstream extraction counts. The approval stage consumes the independently verified context from the preceding stage. No stage repeats the extraction for a typed result. Comparisons can run within a single document, with cross-document comparison explicitly unavailable in that mode.

Normal runtime collects automatic evidence from the typed ingestion payload, including supported accounting layout patterns on those original pages. `ValidationInputs` accepts document-keyed source declaration collections, cell-keyed account evidence and company bindings, reviewed layouts, revision evidence, and use restrictions. Supplying an evidence collection replaces automatic collection for that dimension in that document. The benchmark runner opts in to independently bound source excerpts, selected account annotations, reviewed source layouts, and historical finding labels. The production package has no benchmark or saved-assessment dependency. Human review and actor authorization remain separate events for the future persistence layer.

Software errors have a stage and a diagnostic. An interrupted validation retains completed decisions and marks dependent stages skipped. If valid and failed source files share a batch, the successful source results remain available and review stays withheld for the partial batch. A fully evaluated batch with unresolved financial requirements still completes successfully. Missing rules, source discrepancies, and applicability retain their component-level meanings. `completed`, `completed_with_unresolved` and `no_observations` are successful statuses. `partial`, `financial_extraction_failed` and `validation_failed` identify execution failures.

Version 1 JSON stores one original financial extraction per document. Observation records are linked by the complete source target and carry currency, period, normalization trace, account context and review. Statement-set decisions, comparisons, reconciliations, warnings, errors and metrics appear at the batch level. The extracted document carries the original observation and exclusions. Decimals are strings, dates are ISO dates, and bounding boxes preserve PDF coordinates. Unavailable stage results are null. The metrics count outcomes, blockers, affected observations and analytical relationships separately. Monotonic stage timings sit alongside the outer wall time. Upstream ingestion and extraction work are reported separately for a fresh run and are zero for reuse. Their historic timings remain in the original extraction payload.

Task 6 is complete at its intended MVP architectural scope. The system produces traceable normalized drafts and readiness decisions. Both reviewed report sets still need independent context coverage, reliable company bindings, supported reconciliation equations, complete fiscal evidence where missing, and authorized human review. Production certification and durable evidence persistence remain open. A future analysis feature must explicitly label draft results and keep certified uses gated. A successful pipeline run or a normalized number supplies no calculation approval.

### Run the pipeline

```powershell
.\.venv\Scripts\python.exe -m src.financial.validation.pipeline "data/raw/moldtek/27th Annual Report 2023-24.pdf" --save
.\.venv\Scripts\python.exe -m src.financial.validation.pipeline "data/raw/moldtek/27th Annual Report 2023-24.pdf" "data/raw/moldtek/Moldtek Packaging AR 2024-25_.pdf" --save
.\.venv\Scripts\python.exe -m notebooks.evaluate_validation_pipeline
.\.venv\Scripts\python.exe -m pytest -q
```

The CLI writes JSON to stdout or stores it under Git-ignored `data/processed/validation/` with `--save`. It prints the summary to stderr. Exit codes are 0 for completed or empty workloads, 1 for failed extraction, 2 for invalid CLI arguments, 3 for partial execution, 4 for output errors, and 5 for failed validation without completed enrichment. The evaluation writes `runtime.json`, `benchmark.json` and `evaluation.json` under the same directory. The fresh runtime starts with PDFs and the benchmark reuses the extraction. Preparing the optional benchmark evidence is outside the timed pipeline run.

### Two-report evaluation

Both modes retain 404 observations, 404 normalized values and transformation traces, 614 exclusions, 385 verified periods and 19 incomplete periods. Each mode yields 287 comparison groups and 101 pairs, including four discrepancies and two reclassification candidates. Both produce 60 reconciliation instances with 38 exact, one within tolerance, 13 missing, four unresolved-period and four not-applicable outcomes. Each mode carries eight comparison restrictions and two disclosure restrictions. The original FF-001 through FF-004 remain traceable. The benchmark explicitly attaches the historical finding labels. Runtime uses source-derived finding IDs and retains the supported cash residual as information.

| Metric | Runtime | Benchmark-assisted |
|---|---:|---:|
| Account-context passed / unresolved | 0 / 404 | 29 / 375 |
| Passed validation checks | 5,724 | 5,753 |
| Unresolved validation checks | 480 | 451 |
| Failed / not applicable / not evaluated | 0 / 412 / 252 | 0 / 412 / 252 |
| Validation blocking occurrences | 732 | 703 |
| Approval-readiness blocking occurrences | 1,136 | 1,107 |
| Withheld / approved | 404 / 0 | 404 / 0 |

Equivalent-evidence decisions match the saved component assessments and original extraction payloads after excluding measured runtimes. Two fresh runs and two benchmark-assisted runs reproduce all non-timing fields within their respective mode. PDF ingestion dominates fresh execution. Fiscal period verification and approval readiness are among the longest validation stages. See `evaluation.json` for all stage timings. The reported wall times cover extraction and validation computation as applicable. Evidence preparation, parity checking and JSON writing are outside those measurements.

The two fresh runs measured 11.74 s and 12.87 s in total. Ingestion took 10.48 s and 11.89 s, financial assembly took 0.05–0.06 s, and validation took 0.92–1.22 s. The two benchmark runs reused the typed extraction and took 0.76 s and 0.65 s. These are local measurements for the two sample reports.

## Task 6 sequence and open design questions

| Subtask | Scope |
|---|---|
| 6.1 | Implemented preliminary models and policies. |
| 6.2 | Implemented source-backed currency and reporting unit resolution. |
| 6.3 | Implemented source-document reporting entity and scope verification. |
| 6.4 | Implemented fiscal period completion and source verification. |
| 6.5 | Implemented exact, traceable financial value normalization. |
| 6.6 | Implemented source-preserving duplicate and comparative analysis. |
| 6.7 | Implemented source-scoped accounting reconciliation. |
| 6.8 | Implemented evidence-backed review and approval readiness. |
| 6.9 | Implemented unified validation pipeline and end-to-end evaluation. |

Subsequent tasks must decide how verification evidence is authorized, how relationship tolerances are calibrated, and which review decisions can unblock specific uses.
