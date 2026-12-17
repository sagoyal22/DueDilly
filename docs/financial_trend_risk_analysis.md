# Financial trend and risk analysis

Task 8.7 is complete at the offline MVP scope. The interfaces consume selected observations, calculated draft metrics and existing validation findings. They produce provisional, structured evidence for investigation.

## Interfaces and calculation conventions

- `SeriesPoint` wraps one calculated draft metric or one pinned monetary account observation with an explicit runtime or benchmark-assisted evidence mode.
- `compare_trend(metric_id, points)` accepts points in chronological order. It checks registered operand and formula policy, derived evidence, pinned identities, permitted analytical uses, evidence mode, entity, scope, currency, unit and reporting intervals. Windows must be comparable and nonoverlapping.
- Absolute change is later minus earlier. Relative change is `100 × (later − earlier) / earlier` for a strictly positive earlier value. Percentage metrics also report percentage-point change directly from their percentage values. Arithmetic uses Decimal and preserves unrounded values.
- Two points establish a change. Three or more consecutive comparable points can be classified as sustained increase, sustained decrease, stable or mixed. Missing periods are neither filled nor annualized.
- `evaluate_risk(rule_id, points, threshold=Decimal(0))` returns triggered, not triggered, insufficient evidence or restricted. Change rules use the most recent pair once the supplied series passes compatibility checks. The strict, finite nonnegative threshold uses native output units, such as percentage points for margins or days for collection. Equality with a threshold does not trigger. The earnings/cash rule uses fixed zero boundaries for the same interval.
- Results expose stable identities, exact typed inputs and dependencies, source citations and producer references, restriction reasons and provisional status. The `to_dict()` methods preserve Decimal values as strings.

## Risk rules

| Rule | Observed condition |
| --- | --- |
| Revenue contraction | Revenue decreases |
| Profitability deterioration | Net profit margin decreases |
| Operating cash flow deterioration | Operating cash flow decreases |
| Positive earnings, negative cash | Net income is positive and operating cash flow is negative |
| Negative free cash flow | Free cash flow is below the negative threshold |
| Negative working capital | Net working capital is below the negative threshold |
| Deteriorating liquidity | Current ratio decreases |
| Increasing leverage | Debt-to-equity increases |
| Deteriorating interest coverage | Interest coverage decreases |
| Increasing collection days | Days sales outstanding increases |
| Increasing inventory days | Days inventory outstanding increases |
| Lengthening cash conversion cycle | Cash conversion cycle increases |

A triggered rule offers a question for investigation. Negative free cash flow can accompany growth investment, and negative working capital can reflect the operating model. Revenue declines, rising leverage and low cash conversion alone cannot establish distress, insolvency or manipulation. These interfaces supply neither aggregate scores nor causal explanations.

## Validation evidence

`collect_validation_evidence(findings, mode=..., citations=...)` retains original run/result identity, family, status, parent relationship, exact participants, original payload and arithmetic. This preserves existing tolerance, materiality and unresolved explanation fields when supplied by validation. Citations match the exact extraction run and cell, with exact record matching for versioned participants. Draft participants retain their null record identity even when source-matched citations are available. Repeated copies of the same finding collapse by identity within the evidence mode. Related findings retain their original links and are unsuitable for simple aggregation into an issue total. Comparative discrepancies remain matters for investigation.

## Offline verification

Synthetic cases verified revenue declining from 100 to 90 (−10%), margin declining from 20% to 15% (−5 percentage points and −25% relative change), and the distinction between two-period changes and consecutive multi-period trends. Other cases covered positive earnings with negative operating cash flow, negative free cash flow and working capital, rising leverage and collection days, explicit thresholds, unavailable and restricted inputs, incompatible periods and dimensions, ambiguous evidence and exact lineage.

The suite passed with 987 tests and two skips with SQLAlchemy warnings as errors. `pip check` passed. The skips were the Windows symbolic-link case and opt-in PostgreSQL integration.

## Saved Mold-Tek assessment

The saved evidence reproduced the two explicitly pinned benchmark-assisted draft outputs. Basic EPS growth was `-9.217737917289486796213253612356751%` and asset turnover was `0.8895173302671769565119135465036089x`. One year-over-year growth result and one turnover observation provide insufficient series evidence. Runtime remained restricted for both calculations, and no additional financial calculations were performed. [Pinned inputs and source references](financial_calculations.md)

Revenue contraction, operating cash flow deterioration and positive earnings with negative operating cash flow were restricted in both modes. The saved revenue, OCF or earnings evidence used for these checks retained `account.context` restrictions. The other nine rules returned insufficient evidence. The saved inputs supplied no suitable comparable net margin, current ratio or debt-to-equity series and no usable FCF, working capital, interest coverage, collection days, inventory days or cash conversion cycle inputs.

Each saved mode preserved four unresolved comparative discrepancies, two potential reclassification candidates and 60 reconciliation findings. The reconciliation outcomes were 38 exact, one within tolerance, 13 missing, four unresolved-period and four not applicable. Runtime and benchmark views remain separate. These are original validation outcomes, including unresolved items, rather than risk rule outcomes.

## Task 8.8 handoff

Start with source-backed account context for revenue, net income and operating cash flow. Review the exact statement section, line meaning, scope and period for each pinned observation so a generic account match cannot clear `account.context`. Resolve overlapping observations with sourced, explicit selections. Metric availability still depends on complete gross cash capex, current assets and liabilities, complete debt and lease components, operating earnings and gross interest, cost of sales, and evidenced credit sales and purchases with comparable balance endpoints. Preserve the 31-definition registry and current 21 executable definitions until an evidence-backed change is reviewed. The offline benchmark results carry no runtime authority.
