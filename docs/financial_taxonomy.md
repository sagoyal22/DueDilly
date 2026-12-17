# Financial observation models and account taxonomy

This is the source-backed observation contract for Phase 1 Task 5. The catalog describes financial lines a publisher might report. It contains no formulas and assigns no accounts to extracted rows. The ingestion pipeline still returns the same raw evidence and eligibility decisions.

## Model design

| Model | Fields and responsibilities |
|---|---|
| `FinancialSource` | Identifies the document, run when persisted, statement set, statement, block, row, value column, and one-based PDF page. Reuses the original `FinancialCell` for the column ID, raw text, bounding box, extraction status, and eligibility. Retains note references, supporting text, and raw currency/unit evidence as `SourceText` excerpts. |
| `ReportingPeriod` | Holds a supplied instant or interval, start and end dates, original header text and coordinates, current/comparative context, and optional as-of/opening/closing role. A draft can hold an interval end without a confirmed start. |
| `FinancialValue` | Holds supplied `Decimal` amounts, reported scale, metric kind, currency code and verification, reported unit, multiplier, normalized unit/value, unit verification, and convention version. Null fields express unknowns. This constructor neither parses text nor computes normalized amounts. |
| `FinancialObservation` | Combines that source with reporting entity and verified company identity, statement type, scope, original label, original category path, canonical code, period and value. Mapping status, review status, reasons, unresolved fields and ambiguities remain distinct. `value_origin` is always `reported`. |
| `CanonicalAccount` | Describes a stable code, readable name, statement, hierarchical category, definition, metric kind, expected period semantics, line kind, and candidate aliases. `CANONICAL_ACCOUNTS` is the ordered catalog and `ACCOUNTS_BY_CODE` is a read-only lookup for already known codes. |

Frozen dataclasses keep the original and interpreted fields together without copying the document or carrying the whole table. One interpreted record points to one cell. A later comparison can keep both versions of the same period without overwriting the observations. The database design will supply persistent IDs and append-only correction history. [Database design](database_design.md)

Source eligibility means a raw cell can enter normalization. Approval requires eligible reported or explicit-zero source evidence, a resolved company and scope, a mapped account compatible with the statement and metric kind, a complete compatible period, finite amounts and reported scale, verified units and convention, and verified currency for monetary and per-share observations. A remaining interpretation ambiguity blocks approval. The model checks that the supplied decision is internally complete. Verification flags still need an evidence-backed writer and review process. The model preserves the original extraction warnings even if later interpretation resolves one of them.

## Taxonomy organization

- **Balance sheet** uses as-of dates. Current and non-current classes are distinct, and equity share capital is a monetary carrying amount. Categories can organize both detail accounts and printed subtotals. A heading with no values does not become a subtotal.
- **Profit and loss** uses intervals. Revenue, other income, expenses, tax, profit and OCI are separated. Basic and diluted EPS are interval metrics expressed in currency per share. The monetary scale printed at statement level does not establish their scale. [IAS 33 · Earnings per Share](https://www.ifrs.org/issued-standards/list-of-standards/ias-33-earnings-per-share.html/)
- **Cash flows** distinguish operating adjustments, working capital, investing and financing flows, cash movement, and supporting reconciliations. Opening and closing balances are instants even when displayed under a year-ended header. The catalog does not derive their dates. [IAS 7 · Statement of Cash Flows](https://www.ifrs.org/issued-standards/list-of-standards/ias-7-statement-of-cash-flows.html/)

Account, subtotal and total describe the role of a **reported** line. A printed total can be a canonical account. A calculated total requires its own future metric contract and lineage. The catalog does not generate EBITDA, free cash flow, total debt or ratios. The reported borrowing roll-forward is preserved in its own context. It does not establish a total-debt definition. Likewise, the cash flow line combining plant, intangible and right-of-use assets remains separate from a straightforward capital expenditure line.

## Coverage on the two local annual reports

The inventory reads both saved ingestion JSON files. A distinct label is a pair of statement type and extracted label text after collapsing whitespace. Case, punctuation and printed numbering still distinguish entries for counting. Value-bearing rows have a reported amount, explicit zero, or dash in a value column. Count the label once across both reports even if it occurs in different categories or blocks. Structural labels have no such slot. Equity and notes were outside this inventory. An empty label, such as the detached older EPS note row, contributes no distinct label.

| Statement | Value-bearing labels | One candidate after statement-specific text review | Require further context | Unsupported value-bearing labels | Structural labels |
|---|---:|---:|---:|---:|---:|
| Balance sheet | 33 | 22 | 11 | 0 | 12 |
| Profit and loss | 25 | 22 | 3 | 0 | 6 |
| Cash flow, including supporting blocks | 57 | 44 | 13 | 0 | 10 |
| **Total** | **115** | **88** | **27** | **0** | **28** |

The **143 distinct labels** include 28 structural labels deliberately outside value mapping. Of the 115 value-bearing labels, 69 have literal alias evidence and 46 need conservative spelling cleanup in the audit. Cleanup covers case, typographic apostrophes and leading list markers, with line breaks already collapsed. Those figures include labels needing context. This is an exploratory inventory against the same documents used to design the catalog. A candidate is neither a measured mapping result nor an approved observation.

| Source example | Mapping requirement |
|---|---|
| `Revenue from operations`, note `21`, FY 2024–25 PDF p. 149 | Direct candidate for `revenue`. Each date column remains an independent observation. |
| `(ii) Other financial assets` and `(v) Other financial assets`, FY 2024–25 p. 148 | Preserve current/non-current ancestor headings. The numbered prefixes alone are unstable between layouts. |
| `(i) Borrowings` and `Provisions` with changing markers, FY 2023–24 p. 144 and FY 2024–25 p. 148 | Resolve the liability section before choosing the code. `Trade payables` is a heading here. Its payable sublines are individual accounts. |
| `Finance costs`, FY 2024–25 pp. 149 and 152 | Statement context distinguishes expense from the operating cash flow adjustment. The two observations should not be summed. |
| `Proceeds from current borrowings`, FY 2023–24 p. 149, and the explicit `(net)` variant, FY 2024–25 p. 153 | Preserve the net qualifier and distinguish the primary financing section from the supporting borrowing reconciliation. |
| `Cash and cash equivalents at the end of the year`, FY 2024–25 p. 153 | Repeated in the primary cash flow and supporting breakdown. Keep both citations and their different contexts. |
| `(1) Basic (in ₹)` and `(2) Diluted (in ₹)`, FY 2024–25 p. 149 | EPS heading supplies account context, and the row text supplies a currency clue. Preserve per-share units and the note reference if attached. |
| `Income tax relating to items (a) & (b) above`, FY 2024–25 p. 149 | The referenced OCI components identify the concept; an isolated label is insufficient. |

Basic and diluted EPS are the two per-share concepts observed. The EPS face-value caption is structural. The three reviewed statement types did not contain distinct value-bearing percentage, ratio, or share-count labels. Those metric kinds are representable, but there are no corresponding fabricated accounts in this initial catalog. Unlabeled equity evidence remains withheld.

### Account mapping in Task 5.4

`map_account(AccountMappingInput(...))` returns a decision for one row. Use `AccountMappingInput.from_row(row, statement_type, ...)` to retain the original label, row kind, and label fragments from ingestion. Supply a canonical `category_path` such as `("assets", "current")`, relevant original `neighboring_headings`, or an explicit `table_context`. Pass only headings that apply to the row. The mapper does not reconstruct heading ancestry from the page sequence.

The lookup compares whole aliases within the statement type. It records a literal match as `exact` and permits conservative Unicode, whitespace, case, and list-marker cleanup. Collisions at either spelling remain candidates until context resolves them. Dotted category paths, recognized headings, table roles, and any supplied account/subtotal/total role constrain the result. The decision retains the input evidence, candidate codes, reason, and chosen account if resolved. Structural or missing labels remain unmapped. Unsupported aliases and ambiguous matches have separate statuses.

With statement type and label alone, the mapper reproduced the local inventory's 88 single-candidate decisions and withheld all 27 context-dependent labels. That check used the same two reports that informed the taxonomy. It measures consistency with the inventory, not mapping accuracy on new companies.

### Requirements for pipeline integration

1. Keep original label, note reference, block, and source position. Identify value-bearing versus structural rows before creating observations.
2. Preserve the qualifiers that the mapper uses, such as `(net)`, cash versus expense, and disposal versus purchase.
3. Use source hierarchy and supporting table context to choose among candidates. Current/non-current sections, the EPS heading, and cash or borrowing breakdown boundaries can be essential. Cross-page hierarchy and detached notes require evidence-aware handling.
4. If context is missing or multiple candidates remain, carry the candidates and route the row to analyst review. Establish currency/unit conventions and period evidence separately. Compare against independent multi-company annotations before making claims about accuracy.

## Financial value parsing in Task 5.5

`parse_financial_cell(cell, metric_kind=...)` carries forward the original text, extraction status, and eligibility object. `parse_financial_value(raw_text, extraction_status, ...)` exposes the same contract for saved evidence. Both return a `FinancialParsingResult` with a separate parser status, exact `Decimal` amount and reported scale when available, grouping and sign notation, and review reasons.

1. Respect extraction status first. Ambiguous and failed extractions are withheld before parsing. A printed dash and an empty slot remain separate outcomes with no numeric amount. A mismatch between a missing-value status and its displayed text is invalid.
2. Recognize an optional plus, an ASCII or supported Unicode minus, or surrounding parentheses. Validate a single dot-decimal fraction and comma grouping before removing commas. Western groups use three digits after each comma. Indian grouping uses a three-digit final group and two-digit groups between it and the first group. A single comma before a three-digit group follows the Western interpretation under this dot-decimal grammar.
3. Call `Decimal` directly on the validated token. The reported scale is the count of digits after the dot, so `5,168.00` preserves two decimal places and remains `Decimal("5168.00")`. No floating-point conversion or arithmetic is involved.
4. A trailing percent sign is recognized only with explicit `MetricKind.PERCENTAGE`; `12.50%` remains the reported magnitude `12.50`. A percent marker without that context is withheld. Currency symbols, annotations, exponent notation, comma-decimal formats, embedded whitespace in numbers, and nonfinite values remain unsupported. The original text is retained when parsing is invalid or withheld.

Parsing recovers a displayed number. Normalization requires decisions about currency, units, scale, and metric conventions. A diagnostic parse of an ineligible value leaves the original restriction in force. The parser does not assign accounts, resolve scope or periods, convert percentages to fractions, or apply a monetary multiplier.

### Evaluation on the saved annual reports

The parser inspected all 1,018 value slots. All 404 ingestion-eligible values parsed and their eligibility was unchanged. The other 614 slots included 125 diagnostic equity amounts, 159 dashes and 330 empty slots. All 529 numeric values in the two reports used two displayed decimal places. No expected status transitions failed, and the saved reports contained no unsupported numeric token. Indian grouping, percent markers, and other formats outside the observed sample are covered by synthetic tests.

## Reporting period resolution in Task 5.6

`resolve_reporting_period(PeriodEvidence(...))` returns a `ReportingPeriod` with its original evidence, resolution status, methods and review reasons. It accepts a source column header, statement heading and set anchor, and a canonical account or explicit period semantics. English month-name dates and ISO dates are supported. Ambiguous numeric dates and year-only labels remain unresolved.

- The column header is the primary date evidence. A statement heading or set end can label it current or comparative. Falling back to that anchor requires an explicitly current column, since the anchor does not date an unidentified comparative column.
- Balance sheet observations are as-of instants. Profit and loss observations are intervals. Use account semantics for cash flows, since the same statement presents both flows and point-in-time balances. Explicit ranges or caller-verified fiscal windows establish starts. A year-ended header alone leaves an interval partial. Closing cash uses the established end date, and opening cash requires a supported opening boundary.
- Continuation inheritance requires a previous column with the same set, statement, logical table and column identity, plus an explicit link to its source page. Shared position alone is insufficient. Conflicting dates, ranges or context are reported for review.

`resolved` means the temporal fields required for that period kind are supported. `partial` retains an interval end without its start. `ambiguous` reports conflicting or unverified context. `unresolved` means the resolver lacks usable evidence for the required date or semantics. These outcomes do not change eligibility or constitute financial approval.

The evidence-only check across the 404 ingestion-eligible slots produced 125 resolved instants, 239 partial intervals and 40 unresolved observations. It used saved column dates and set/statement evidence, with no manually supplied fiscal windows. Supporting cash flow blocks still need reliable account and table context.

## Draft record assembly in Task 5.7

`extract_financial_records(ingestion)` reads the existing typed `IngestionResult`. For each eligible source value slot, it maps the row to a candidate account, parses the original cell and resolves the period from column and statement-set evidence. An `AssembledRecord` carries the draft `FinancialObservation` and all three decisions. Scope evidence and block-level warnings stay separate from row-level review reasons. `RecordExtractionResult` also retains excluded raw cells, eligible assembly failures, and totals by statement type. No eligible slot is dropped when a decision is unresolved.

Identity is local to the input run and follows document, statement set, statement, block, row and column. The exact source cell remains attached to the observation. Two identical labels or amounts remain distinct when their source cells differ. A caller can attach a persistent run ID later.

Heading context resets at block boundaries and at unsupported peer headings. Recognized current/non-current and EPS headings are taken from the original rows. Cash flow captions attach to the next eligible header on the same page where the coordinates support that link. The primary activity headings identify the main cash flow table. Broader reported totals can close a narrower section. Comparative dates come from the individual column, and a missing fiscal start stays missing.

| Saved report | Value slots | Drafts | Excluded | Fully resolved / partial / unresolved periods |
|---|---:|---:|---:|---:|
| FY 2023–24 | 567 | 205 | 362 | 72 / 129 / 4 |
| FY 2024–25 | 451 | 199 | 252 | 70 / 125 / 4 |
| **Total** | **1,018** | **404** | **614** | **142 / 254 / 8** |

All 404 eligible values mapped and parsed in this two-report evaluation. All 27 previously context-dependent labels mapped across 95 eligible cells. Adding supporting cash flow context reduced unresolved periods from 40 to eight. The remaining eight are opening cash or borrowing balances without a supported opening date. All drafts require review, and zero are approved. Currency, units and company verification remain open, and the older scope stays unknown.

Task 5.8 now exposes draft assembly through the [unified financial pipeline](financial_pipeline.md). The mapper, parser, resolver and record extractor remain separately usable.

## Catalog reference

The definitions below mirror the catalog. Candidate aliases are contextual hints. Categories are dot-separated paths, and a code identifies one reported line role.

<!-- Canonical definitions follow. -->

### Balance Sheet

| Code | Account | Category | Kind / period / line | Definition | Candidate aliases |
|---|---|---|---|---|---|
| `property_plant_equipment` | Property, plant and equipment | `assets.noncurrent` | monetary / as_of / account | Carrying amount of tangible assets held for use. | Property, plant and equipment |
| `capital_work_in_progress` | Capital work-in-progress | `assets.noncurrent` | monetary / as_of / account | Carrying amount of incomplete tangible capital projects. | Capital work-in-progress |
| `investment_property` | Investment property | `assets.noncurrent` | monetary / as_of / account | Property held for rentals or capital appreciation. | Investment property |
| `intangible_assets` | Intangible assets | `assets.noncurrent` | monetary / as_of / account | Carrying amount of recognized intangible assets. | Intangible assets |
| `right_of_use_assets` | Right-of-use assets | `assets.noncurrent` | monetary / as_of / account | Carrying amount of recognized rights to use leased assets. | Right-of-use assets |
| `noncurrent_investments` | Non-current investments | `assets.noncurrent.financial` | monetary / as_of / account | Investments classified as non-current. | Investments ? Non-current investments |
| `noncurrent_other_financial_assets` | Other non-current financial assets | `assets.noncurrent.financial` | monetary / as_of / account | Residual financial assets classified as non-current. | Other financial assets |
| `other_noncurrent_assets` | Other non-current assets | `assets.noncurrent` | monetary / as_of / account | Other assets presented in the non-current section. | Other non-current assets |
| `total_noncurrent_assets` | Total non-current assets | `assets.noncurrent` | monetary / as_of / subtotal | Publisher-reported aggregate of non-current assets. | Total non-current assets |
| `inventory` | Inventories | `assets.current` | monetary / as_of / account | Carrying amount of inventories. | Inventories ? Inventory |
| `trade_receivables` | Trade receivables | `assets.current.financial` | monetary / as_of / account | Operating-customer receivables classified as current. | Trade receivables |
| `cash_and_cash_equivalents` | Cash and cash equivalents | `assets.current.financial` | monetary / as_of / account | Cash and qualifying cash equivalents at the balance sheet date. | Cash and cash equivalents |
| `other_bank_balances` | Other bank balances | `assets.current.financial` | monetary / as_of / account | Bank balances presented separately from cash and cash equivalents. | Other bank balances ? Bank balances other than (ii) above |
| `current_loans_receivable` | Current loans receivable | `assets.current.financial` | monetary / as_of / account | Loans presented as assets in the current section. | Loans ? Current loans receivable |
| `current_other_financial_assets` | Other current financial assets | `assets.current.financial` | monetary / as_of / account | Residual financial assets classified as current. | Other financial assets |
| `current_tax_assets` | Current tax assets (net) | `assets.current` | monetary / as_of / account | Net current tax assets separately presented. | Current tax assets (net) |
| `other_current_assets` | Other current assets | `assets.current` | monetary / as_of / account | Other assets presented in the current section. | Other current assets |
| `total_current_assets` | Total current assets | `assets.current` | monetary / as_of / subtotal | Publisher-reported aggregate of current assets. | Total current assets |
| `total_assets` | Total assets | `assets` | monetary / as_of / total | Publisher-reported assets total. | Total assets |
| `equity_share_capital` | Equity share capital | `equity` | monetary / as_of / account | Reported monetary share capital, separate from number of shares. | Equity share capital |
| `other_equity` | Other equity | `equity` | monetary / as_of / account | Equity presented separately from share capital. | Other equity |
| `total_equity` | Total equity | `equity` | monetary / as_of / subtotal | Publisher-reported equity subtotal. | Total equity ? Total shareholders' equity |
| `noncurrent_borrowings` | Non-current borrowings | `liabilities.noncurrent.financial` | monetary / as_of / account | Borrowings classified in non-current liabilities. | Borrowings ? Non-current borrowings |
| `noncurrent_provisions` | Non-current provisions | `liabilities.noncurrent` | monetary / as_of / account | Provisions classified in non-current liabilities. | Provisions ? Non-current provisions |
| `deferred_tax_liabilities` | Deferred tax liabilities (net) | `liabilities.noncurrent` | monetary / as_of / account | Net deferred tax liability disclosed on the balance sheet. | Deferred tax liabilities (net) |
| `other_noncurrent_liabilities` | Other non-current liabilities | `liabilities.noncurrent` | monetary / as_of / account | Other obligations presented in the non-current section. | Other non-current liabilities |
| `total_noncurrent_liabilities` | Total non-current liabilities | `liabilities.noncurrent` | monetary / as_of / subtotal | Publisher-reported non-current liability subtotal. | Total non-current liabilities |
| `current_borrowings` | Current borrowings | `liabilities.current.financial` | monetary / as_of / account | Borrowings classified in current liabilities. | Borrowings ? Current borrowings |
| `trade_payables` | Trade payables | `liabilities.current.financial` | monetary / as_of / subtotal | Reported supplier payable subtotal when a value is printed. | Trade payables |
| `trade_payables_small_enterprises` | Trade payables to micro and small enterprises | `liabilities.current.financial.trade_payables` | monetary / as_of / account | Supplier balance classified as due to micro or small enterprises. | Dues to micro enterprises and small enterprises |
| `trade_payables_other_creditors` | Trade payables to other creditors | `liabilities.current.financial.trade_payables` | monetary / as_of / account | Supplier balance outside the stated micro and small enterprise class. | Dues to creditors other than micro enterprises and small enterprises |
| `current_other_financial_liabilities` | Other current financial liabilities | `liabilities.current.financial` | monetary / as_of / account | Residual financial liabilities classified as current. | Other financial liabilities |
| `current_lease_liabilities` | Current lease liabilities | `liabilities.current.financial` | monetary / as_of / account | Lease liabilities classified as current. | Lease liabilities ? Current lease liabilities |
| `other_current_liabilities` | Other current liabilities | `liabilities.current` | monetary / as_of / account | Other obligations presented in the current section. | Other current liabilities |
| `current_provisions` | Current provisions | `liabilities.current` | monetary / as_of / account | Provisions classified in current liabilities. | Provisions ? Current provisions |
| `total_current_liabilities` | Total current liabilities | `liabilities.current` | monetary / as_of / subtotal | Publisher-reported current liability subtotal. | Total current liabilities |
| `total_liabilities` | Total liabilities | `liabilities` | monetary / as_of / subtotal | Publisher-reported aggregate liabilities, excluding equity. | Total liabilities |
| `total_equity_and_liabilities` | Total equity and liabilities | `equity_and_liabilities` | monetary / as_of / total | Publisher-reported equity and liability total. | Total equity and liabilities |

### Profit And Loss

| Code | Account | Category | Kind / period / line | Definition | Candidate aliases |
|---|---|---|---|---|---|
| `revenue` | Revenue from operations | `income` | monetary / interval / account | Revenue from the entity's operating activities. | Revenue from operations |
| `other_income` | Other income | `income` | monetary / interval / account | Income presented separately from operating revenue. | Other income |
| `total_income` | Total income | `income` | monetary / interval / subtotal | Publisher-reported income subtotal. | Total income |
| `material_costs` | Cost of materials consumed | `expenses` | monetary / interval / account | Materials consumption expense. | Cost of materials consumed |
| `inventory_changes` | Changes in inventories | `expenses` | monetary / interval / account | Expense or credit for the inventory classes named in the income statement. | Changes in inventories of finished goods and work-in-progress |
| `employee_benefits` | Employee benefits expense | `expenses` | monetary / interval / account | Reported employee compensation and benefit costs. | Employee benefits expense |
| `finance_costs` | Finance costs | `expenses` | monetary / interval / account | Finance cost expense recognized in profit or loss. | Finance costs |
| `depreciation_amortization` | Depreciation and amortization expenses | `expenses` | monetary / interval / account | Depreciation and amortization expense recognized in profit or loss. | Depreciation and amortization expenses ? Depreciation and amortisation expenses |
| `other_expenses` | Other expenses | `expenses` | monetary / interval / account | Residual expense line as presented. Its composition depends on the report. | Other expenses |
| `total_expenses` | Total expenses | `expenses` | monetary / interval / subtotal | Publisher-reported expense subtotal. | Total expenses |
| `profit_before_tax` | Profit before tax | `profit` | monetary / interval / subtotal | Reported profit before income taxes. | Profit before tax ? Profit before tax (II - III) |
| `current_tax` | Current tax | `tax` | monetary / interval / account | Current-period current income tax expense or credit. | Current tax |
| `prior_year_tax` | Earlier year's taxes | `tax` | monetary / interval / account | Current tax adjustments relating to earlier years. | Earlier year's taxes ? Earlier year’s taxes |
| `deferred_tax_expense` | Deferred tax | `tax` | monetary / interval / account | Deferred income tax expense or credit in profit or loss. | Deferred tax |
| `net_income` | Profit for the year | `profit` | monetary / interval / total | Reported profit after tax, before other comprehensive income. | Profit for the year ? Profit for the year (IV-V) |
| `oci_benefit_remeasurement` | Remeasurement of defined benefit plans | `oci` | monetary / interval / account | Defined-benefit remeasurement presented in other comprehensive income. | Remeasurement of defined benefit plans |
| `oci_equity_fair_value` | Fair value changes in equity instruments | `oci` | monetary / interval / account | Fair value movements on equity instruments presented in other comprehensive income. | Fair value changes in equity instruments |
| `oci_tax` | Income tax on other comprehensive income | `oci` | monetary / interval / account | Income tax presented on the specified other comprehensive income components. | Income tax relating to items (a) & (b) above |
| `other_comprehensive_income` | Other comprehensive income (net of tax) | `oci` | monetary / interval / subtotal | Publisher-reported other comprehensive income after tax. | Other comprehensive income (net of tax) |
| `total_comprehensive_income` | Total comprehensive income | `oci` | monetary / interval / total | Publisher-reported total of profit or loss and other comprehensive income. | Total comprehensive income ? Total comprehensive income for the year (VI+VII) |
| `basic_eps` | Basic earnings per share | `eps` | per_share / interval / account | Reported earnings per ordinary share on a basic basis. | Basic earnings per share ? Basic (in ₹) |
| `diluted_eps` | Diluted earnings per share | `eps` | per_share / interval / account | Reported earnings per ordinary share reflecting dilution. | Diluted earnings per share ? Diluted (in ₹) |

### Cash Flow

| Code | Account | Category | Kind / period / line | Definition | Candidate aliases |
|---|---|---|---|---|---|
| `cf_profit_before_tax` | Profit before tax | `operating.start` | monetary / interval / subtotal | Reported profit used as the indirect-method starting point. | Profit before tax |
| `cf_depreciation_amortization` | Depreciation and amortization adjustment | `operating.adjustments` | monetary / interval / account | Indirect-method adjustment for depreciation and amortization. | Depreciation and amortisation expenses ? Depreciation and amortization expenses |
| `cf_asset_disposal_gain_loss` | Asset disposal gain or loss adjustment | `operating.adjustments` | monetary / interval / account | Indirect-method adjustment for net gain or loss on disposal of plant and equipment. | (Profit)/Loss on disposal of property, plant and equipment (net) |
| `cf_share_based_payments` | Share based payments to employees | `operating.adjustments` | monetary / interval / account | Indirect-method adjustment for employee share-based payments. | Share based payments to employees |
| `cf_doubtful_debts_provision` | Provision for bad and doubtful debts | `operating.adjustments` | monetary / interval / account | Adjustment for the provision for bad and doubtful debts. | Provision for bad and doubtful debts |
| `cf_bad_debts_written_off` | Bad debts written off | `operating.adjustments` | monetary / interval / account | Adjustment for bad debt write-offs. | Bad debts written off |
| `cf_foreign_exchange_adjustment` | Foreign exchange fluctuation adjustment | `operating.adjustments` | monetary / interval / account | Foreign exchange adjustment shown in the operating reconciliation. | Foreign exchange fluctuation gain ? Foreign exchange fluctuation gain (net) |
| `cf_government_grant_amortisation` | Amortisation of government grants | `operating.adjustments` | monetary / interval / account | Indirect-method adjustment for grant amortisation. | Amortisation of government grants |
| `cf_finance_cost_adjustment` | Finance cost adjustment | `operating.adjustments` | monetary / interval / account | Finance costs adjusted in the operating reconciliation. | Finance costs |
| `cf_dividend_income_adjustment` | Dividend income adjustment | `operating.adjustments` | monetary / interval / account | Removal or adjustment of recognized dividend income under the indirect method. | Dividend income |
| `cf_trade_receivables_movement` | Trade receivables movement | `operating.working_capital` | monetary / interval / account | Operating cash reconciliation movement in trade receivables. | (Increase)/Decrease in trade receivables |
| `cf_other_financial_assets_movement` | Other financial assets movement | `operating.working_capital` | monetary / interval / account | Operating movement in financial assets other than trade receivables. | (Increase)/Decrease in financial assets other than trade receivables |
| `cf_other_assets_movement` | Other assets movement | `operating.working_capital` | monetary / interval / account | Operating reconciliation movement in other assets. | (Increase)/Decrease in other assets |
| `cf_inventory_movement` | Inventory movement | `operating.working_capital` | monetary / interval / account | Inventory movement in the operating cash reconciliation. | (Increase)/Decrease in inventories |
| `cf_trade_payables_movement` | Trade payables movement | `operating.working_capital` | monetary / interval / account | Trade payables movement in the operating cash reconciliation. | Increase/(Decrease) in trade payables |
| `cf_other_financial_liabilities_movement` | Other financial liabilities movement | `operating.working_capital` | monetary / interval / account | Operating movement in financial liabilities other than separately presented lines. | Increase/(Decrease) in other financial liabilities |
| `cf_provisions_movement` | Provisions movement | `operating.working_capital` | monetary / interval / account | Provisions movement in the operating cash reconciliation. | Increase/(Decrease) in provisions |
| `cf_other_liabilities_movement` | Other liabilities movement | `operating.working_capital` | monetary / interval / account | Other liabilities movement in the operating cash reconciliation. | Increase/(Decrease) in other liabilities |
| `cf_cash_generated_from_operations` | Cash generated from operations | `operating` | monetary / interval / subtotal | Publisher subtotal before separately shown operating tax payments. | Cash generated from operations |
| `cf_income_taxes_paid` | Income taxes paid | `operating` | monetary / interval / account | Income tax cash payment as classified by the publisher. | Income taxes paid |
| `cf_operating_cash` | Net operating cash flow | `operating` | monetary / interval / subtotal | Publisher-reported net cash flow from operating activities. | Net cash inflow/(outflow) from operating activities ? Net cash from operating activities |
| `cf_capital_expenditure` | Capital expenditure | `investing` | monetary / interval / account | Publisher-reported cash expenditure on capital asset purchases, with stated asset scope. | Capital expenditure ? Purchase of property, plant and equipment |
| `cf_long_lived_asset_movement` | Combined long-lived asset movement | `investing` | monetary / interval / account | Investing line combining plant, intangible and right-of-use assets as presented. | (Increase)/decrease in property, plant & equipment, intangible assets & right of use assets |
| `cf_assets_under_development_movement` | Assets under development movement | `investing` | monetary / interval / account | Investing line combining capital work-in-progress and intangibles under development. | (Increase)/Decrease in capital work-in-progress and intangible assets under development |
| `cf_capital_advances_movement` | Capital advances movement | `investing` | monetary / interval / account | Reported change in advances for capital spending. | (Increase)/Decrease in capital advances |
| `cf_capital_creditors_movement` | Capital creditors movement | `investing` | monetary / interval / account | Change in creditor amounts for capital expenditure. | Increase/(Decrease) in capital creditors |
| `cf_dividends_received` | Dividend income received | `investing` | monetary / interval / account | Dividend cash receipts classified as investing. | Dividend income received |
| `cf_capital_advances_received` | Capital advance received | `investing` | monetary / interval / account | Cash advance receipt separately presented as investing. | Capital advance received |
| `cf_asset_sale_proceeds` | Proceeds from sale of property, plant & equipment | `investing` | monetary / interval / account | Cash received on disposal of plant and equipment. | Proceeds from sale of property, plant & equipment |
| `cf_investing_cash` | Net investing cash flow | `investing` | monetary / interval / subtotal | Publisher-reported net cash flow from investing activities. | Net cash inflow/(outflow) from investing activities ? Net cash from investing activities |
| `cf_noncurrent_borrowing_proceeds` | Proceeds from non-current borrowings | `financing` | monetary / interval / account | Cash receipts from non-current borrowings. | Proceeds from non-current borrowings |
| `cf_noncurrent_borrowing_repayments` | Repayment of non-current borrowings | `financing` | monetary / interval / account | Principal cash repayments of non-current borrowings. | Repayment of non-current borrowings ? Repayment of non current borrowings |
| `cf_current_borrowing_proceeds` | Proceeds from current borrowings | `financing` | monetary / interval / account | Cash receipts from current borrowings as presented without an explicit net qualifier. | Proceeds from current borrowings |
| `cf_current_borrowings_net` | Proceeds from current borrowings (net) | `financing` | monetary / interval / account | Current borrowing cash movement explicitly reported net of offsetting movements. | Proceeds from current borrowings (net) |
| `cf_dividends_paid` | Dividend paid | `financing` | monetary / interval / account | Dividend cash payments classified as financing. | Dividend paid ? Dividends paid |
| `cf_securities_premium_movement` | Increase in securities premium | `financing` | monetary / interval / account | Financing line for increase in securities premium as presented. | Increase in securities premium |
| `cf_share_warrant_receipts_movement` | Decrease in money received against share warrants | `financing` | monetary / interval / account | Reported financing movement in amounts received against share warrants. | Decrease in money received against share warrants |
| `cf_share_issue_proceeds` | Proceeds from issue of shares | `financing` | monetary / interval / account | Reported financing cash proceeds from share issues. | Proceeds from issue of shares |
| `cf_lease_principal_paid` | Payment for principal component of lease liabilities | `financing` | monetary / interval / account | Cash paid on the principal component of leases. | Payment for principal component of lease liabilities |
| `cf_lease_interest_paid` | Interest on lease liabilities | `financing` | monetary / interval / account | Lease interest cash flow presented separately. | Interest on lease liabilities |
| `cf_interest_paid` | Interest paid | `financing` | monetary / interval / account | Interest cash payments presented under financing. | Interest paid |
| `cf_financing_cash` | Net financing cash flow | `financing` | monetary / interval / subtotal | Publisher-reported net cash flow from financing activities. | Net cash inflow/(outflow) from financing activities ? Net cash from financing activities |
| `cf_net_cash_change` | Net increase/(decrease) in cash and cash equivalents | `cash_rollforward` | monetary / interval / total | Publisher-reported net movement in cash during the interval. | Net increase/(decrease) in cash and cash equivalents |
| `cf_opening_cash` | Cash and cash equivalents at the beginning of the year | `cash_rollforward` | monetary / opening_instant / account | Cash and equivalents at the opening instant. | Cash and cash equivalents at the beginning of the year |
| `cf_closing_cash` | Cash and cash equivalents at the end of the year | `cash_rollforward` | monetary / closing_instant / total | Closing instant balance in the primary cash flow roll-forward. | Cash and cash equivalents at the end of the year |
| `cf_cash_breakdown_closing` | Cash and cash equivalents at the end of the year | `cash_components` | monetary / closing_instant / total | Closing cash total repeated in the supporting cash component block. | Cash and cash equivalents at the end of the year |
| `cf_bank_balance_component` | Balances with banks | `cash_components` | monetary / closing_instant / account | Bank balances counted within the disclosed cash breakdown. | Balances with banks |
| `cf_current_account_component` | Balances in current accounts | `cash_components` | monetary / closing_instant / account | Current account balances counted within the disclosed cash breakdown. | Balances in current accounts |
| `cf_cash_credit_component` | Debit balance in cash credit accounts | `cash_components` | monetary / closing_instant / account | Debit balances on cash credit accounts in the cash components disclosure. | Debit balance in cash credit accounts |
| `cf_cash_on_hand_component` | Cash on hand | `cash_components` | monetary / closing_instant / account | Physical cash in the supporting cash components table. | Cash on hand |
| `cf_debt_reconciliation_opening` | Opening balance of borrowings | `borrowings_reconciliation` | monetary / opening_instant / account | Opening balance in the borrowing reconciliation as reported. | Opening balance of borrowings |
| `cf_debt_reconciliation_closing` | Closing balance of borrowings | `borrowings_reconciliation` | monetary / closing_instant / total | Closing balance in the borrowing reconciliation as reported. | Closing balance of borrowings |
| `cf_debt_reconciliation_proceeds` | Borrowing reconciliation proceeds | `borrowings_reconciliation` | monetary / interval / account | Non-current borrowing proceeds repeated in the reconciliation. | Add:- Proceeds from non-current borrowings |
| `cf_debt_reconciliation_repayments` | Borrowing reconciliation repayments | `borrowings_reconciliation` | monetary / interval / account | Non-current repayments repeated in the reconciliation; displayed sign is preserved. | Less:- Repayment of non-current borrowings |
| `cf_debt_reconciliation_current_proceeds` | Current borrowing reconciliation proceeds | `borrowings_reconciliation` | monetary / interval / account | Current borrowing proceeds repeated in the reconciliation. | Proceeds from current borrowings |
| `cf_debt_reconciliation_current_net` | Net current borrowing reconciliation proceeds | `borrowings_reconciliation` | monetary / interval / account | Explicit net current borrowing movement repeated in the reconciliation. | Proceeds from current borrowings (net) |
| `cf_debt_fair_value_adjustment` | Borrowing fair value adjustment | `borrowings_reconciliation` | monetary / interval / account | Fair value movement in the borrowing roll-forward; may be noncash. | Fair value adjustment ? Fair value adjustments |

## Fiscal periods during validation

The accounting taxonomy distinguishes balances measured at an instant, opening and closing snapshots, and movements over an interval. Task 6.4 uses those semantics to interpret local PDF column dates and verify fiscal boundaries in a separate decision. A net debt table's closing balance can use an “As at” date while the movements in the same column still require interval evidence. Original extraction periods and comparative identities remain intact. [Fiscal period completion and verification](financial_validation.md#fiscal-period-completion-and-verification)
