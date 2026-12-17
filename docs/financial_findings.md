# DueDilly — Financial Findings

## FF-001: Inconsistent Subsidiary Lending Disclosures

**Company:** Mold-Tek Packaging Limited  
**Reporting period:** FY 2024–25  
**Status:** Requires analyst review

### Finding

The credit-risk disclosure references loans to a wholly owned subsidiary, while multiple corporate and auditor disclosures indicate the absence of subsidiaries.

### Supporting evidence

| PDF page | Reported evidence |
|---|---|
| 37 | Absence of subsidiaries |
| 74 | Corporate structure disclosures |
| 130 | Corporate governance disclosures |
| 146 | Auditor's statement regarding absence of subsidiaries, associates and joint ventures |
| 170 | Current loans disclosure lists employee advances |
| 197 | Credit-risk disclosure references subsidiary lending |

### Possible explanations

- Outdated boilerplate disclosure.
- Reporting inconsistency.
- Additional circumstances requiring management clarification.

No explanation has been confirmed.

### Task 6.3 follow-up

The directors explicitly call the accompanying FY 2024–25 statements standalone on PDF p. 45. The no-subsidiary disclosure on p. 37 and the corporate structure statement on p. 74 both specify 31 March 2025. The auditor on p. 146 also reports no subsidiaries, associates or joint ventures. The credit-risk wording on p. 197 uses present tense, including “loans to wholly owned subsidiary” and “advances are given to its wholly owned subsidiary and employees only.” The prose names no borrower, identifies no loan date or amount and does not say the reference is historical. The dated general-model table immediately below it lists employee advances only, 116.70 and 91.18 in the two year columns. Note 8.4 on p. 170 shows the same employee advances as the entire current-loan total.

The source leaves an unresolved inconsistency about subsidiary lending. It supplies no confirmed subsidiary balance, counterparty, historical explanation or contradictory perimeter declaration. A parent may issue standalone statements even when it has subsidiaries. The standalone verification therefore retains the supporting directors’ declaration and the open subsidiary-disclosure issue separately. [Reporting entity and scope verification](financial_validation.md#reporting-entity-and-scope-verification)

### Future application

Use this case as an evaluation scenario for DueDilly's AI-powered financial discrepancy detection module.

The future system should independently identify the inconsistency, retrieve supporting evidence, and generate a management clarification question without making unsupported accusations.

**Suggested management question:** Can management clarify the reference to subsidiary lending given the other disclosures indicating that the company has no subsidiaries?

**Verification status:** The original investigation identified the discrepancy. Task 6.3 confirmed the conflicting wording directly in the report. A factual explanation still requires management or analyst follow-up.

## FF-002 — Differing FY 2023–24 Cash Flow Figures

**Company:** Mold-Tek Packaging Limited  
**Status:** Source difference and candidate comparability verified in Task 6.6. Cause remains open.

| FY 2023–24 cash flow line | FY 2023–24 report, PDF p. 148 | FY 2024–25 report comparative, PDF p. 152 |
|---|---:|---:|
| Foreign exchange fluctuation gain | (18.40) | (5.92) |
| Amortisation of government grants | (5.92) | (18.40) |
| Combined | (24.32) | (24.32) |

Both PDFs show the figures reproduced above in ₹ lakhs. Each extraction agrees with its own source. The initial review predated source verification of the older report's scope. Task 6.6 matched the verified issuer, standalone perimeter, 1 April 2023–31 March 2024 interval and INR units. The underlying primary cash-flow rows map to the distinct exchange gain adjustment and grant amortisation accounts. The newer exchange gain label adds “(net)”. The exact difference is INR 1,248,000 per account, in opposite directions.

The original exchange gain of 18.40 also appears in FY 2023–24 Note 22 on p. 179. The profit-and-loss grant lines in Note 22 on pp. 179 and 184 are separate disclosures. The review found no note tying a declared cash-flow reclassification or restatement to these two comparative cells. The reciprocal values are a potential reclassification signal. The discrepancy remains unexplained and neither a restatement nor a reporting error has been established.

## FF-003 — FY 2024–25 Cash Flow Reconciliation Residual

**Company:** Mold-Tek Packaging Limited  
**Status:** Difference verified and compatible with the published rounding convention. Cause remains open.

The operating, investing, and financing subtotals on PDF pp. 152–153 are 11,041.61, (13,570.81), and 2,547.89 in ₹ lakhs. They sum to 18.69, while p. 153 reports a net change of 18.68. Opening cash of 30.58 plus the reported change of 18.68 agrees with reported closing cash of 49.26.

The difference is 0.01 lakh at displayed precision. Rounding is a possible explanation. The unrounded amounts and cause have not been verified, and the source comparison did not identify an extraction error in these figures.

Task 6.7 checked the primary cash-flow layout directly. The reported net movement immediately follows the financing subtotal on p. 153. There is no separate exchange-effect or other adjustment line between the section totals and the net movement. The exchange gain appears in operating adjustments on p. 152 and is already represented in operating cash. The calculated and reported normalized totals are INR 1,869,000 and INR 1,868,000, yielding a signed residual of **+INR 1,000**. The accounting policy on PDF p. 161 says the statements and notes are rounded to the nearest lakh with two decimals unless otherwise stated. The four participating increments are INR 1,000 each, giving a conservative additive bound of **INR 2,000** under nearest-increment rounding. The engine records agreement within that supported bound and preserves the residual. The cause remains unverified. The separate opening-to-closing cash reconciliation is exact using the reported net change.

## FF-004 — Offsetting comparative liability presentation

**Company:** Mold-Tek Packaging Limited  
**Status:** Comparative presentation difference verified. Underlying classification rationale remains open.

| Balance at 31 March 2024 | FY 2023–24 report, PDF p. 144 | FY 2024–25 comparative, PDF p. 148 | Change in INR lakhs |
|---|---:|---:|---:|
| Other current liabilities | 695.14 | 695.99 | +0.85 |
| Other non-current liabilities | 552.90 | 552.05 | −0.85 |

Older Note 16 on p. 173 includes 21.31 in non-current deferred government grant on property, plant and equipment. Newer Note 16 on p. 178 shows 20.46 as comparative non-current reimbursement of land cost and stamp duty. Newer Note 18 on p. 181 includes 0.85 as comparative current reimbursement of land cost. Older Note 18 on p. 176 has no such current component. The notes show the changed breakdown and support a possible current/non-current split with different labels. They do not state why the comparative presentation changed or declare a restatement.

## Task 6.8 treatment by intended use

| Finding | Affected observations | Review treatment |
|---|---|---|
| FF-001 | Two FY 2024–25 current-loan amounts tied to Note 8.4 | Restrict disclosure-dependent use concerning counterparty or subsidiary lending. Ordinary within-report calculations follow the standard readiness gate. |
| FF-002 | Four exchange gain and grant amortisation cells across the two reports | Restrict cross-report comparison and authoritative selection pending clarification. Preserve the amount each report printed. |
| FF-003 | Four FY 2024–25 current cash-movement equation participants | Retain the residual and supporting rounding citation for review. The supported bound satisfies this specific reconciliation gate. |
| FF-004 | Four current and non-current liability cells across the two reports | Restrict cross-report comparison and authoritative selection. The offsetting presentation alone does not authorize replacing either historical source. |

All four findings remain available for analyst review. These findings render no broader conclusion about either report. [Financial review and approval readiness](financial_validation.md#financial-review-and-approval-readiness)

Task 6.9 preserves the eight comparison restrictions, two disclosure restrictions, and the four cash-rounding participants in the unified workflow. Normal runtime records source-derived finding identifiers. The evaluation explicitly attaches the historical labels FF-001 through FF-004. The underlying dispositions and original evidence remain the same. [Unified validation pipeline](financial_validation.md#unified-validation-pipeline)
