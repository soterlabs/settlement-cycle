# Native accounting reproduction

The reporting API must compute its statements from chain evidence, existing
normalized pipeline inputs, official settlement documents, and authored raw
expense/contract records. `accounting-reference` supplies methodology and
external comparison controls, not production monthly statement values.

This port is developed in `reporting/settlement-cycle`, on
`feat/native-accounting-reference-reproduction`. The sibling checkout is not
modified. Never run or import the reference repository from a production job.

## Required work

| Component | Native source/calculation | Acceptance |
|---|---|---|
| Allocations | Existing position pricing and capital normalizers; closing − opening − capital | Primitive and source hashes; principal excluded |
| Skybase/Keel demand | Official monthly settlement lines and earning-period corrections | Match effective month, not payment month |
| Cash flows | Existing finalized transfer collector/classifier and balance reads | No statement number used as an observed cash flow |
| Sky claims | Approved spell components, earning months, actual executions | Receivable/payable roll-forwards; no balancing plugs |
| Expenses | Raw expense records and explicit service-period/own-token schedules | Recompute subtotals; retain estimate coverage |
| Equity | Independent opening evidence and historical earnings/awards | No copied closing equity or assets-minus-liabilities plug |
| Grove/Spark special cases | Port documented SDE, issuer, self-curator, token and pass-through rules | Independent calculation with explicit missing inputs |
| Reference comparison | Local workbook or external generated benchmark supplied to the comparison command | Read only; never used by a publisher |

Remove the reference publication shortcut, production statement artifacts and
all expense/opening overlays derived from those artifacts. Keep old immutable
DB publications readable. Run reporting-only jobs, compare every mapped cell,
and publish a discrepancy report that distinguishes missing sources from real
numeric differences. Unknown values must remain unknown.

## Opening evidence

New Spark stock publications no longer attach copied opening earnings, opening
capital or token-award totals. Its opening policy lists the independent inputs
still needed: historical income and expense reconstruction, inception capital
movements, pre-2026 grant-valued awards and buybacks, and cash-settled award
repayments. Until that replay is complete the corresponding opening metrics
remain unavailable; known current-year movements can only make partial totals.
Do not publish this draft as a complete replacement for Spark's balance sheet.

Already published Spark selections retain their exact opening policy inside the
stored document, authenticated by the legacy policy hash. Reading them uses
that selected policy, not whichever opening policy is current in code. The
legacy hash permits reading historical reports; it is not an input for a new
publisher and contains no financial statement amounts.
