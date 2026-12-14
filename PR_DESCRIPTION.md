# Reporting | Fill Grove and Spark October–November balance sheets and Spark cash flow, with Grove history pinned

## Summary

Stages approved dashboard release `526ef10d`: the Grove and Spark balance sheets carry their October–November claim, wallet, accrual and equity rows from the registered MSC settlement instructions and reviewed inputs, and the Spark cash flow carries the two November rows derivable from published statements. January–September stays on the exact revisions recorded in the approved release `a9755ca06` selection, and the November MSC (#15) settlement instructions are registered in config and in both November settlement summaries. The release activates when this branch merges and deploys; the API serves the deployed commit's approved release.

## What ships

Three views change; the other fifteen are retained at their approved revisions.

| View | Before | After | as_of |
|---|---|---|---|
| Grove balance-sheet | `b223187d9424` | `6620dda7003a` | 2026-12-13 |
| Spark balance-sheet | `a2421c4926c8` | `ca25b9986a18` | 2026-12-09 |
| Spark cash-flow | `3cadcfda833b` | `66260affac70` | 2026-12-09 |

Plus the November MSC instruction registration: `msc_preview 2026-11` pinned in `config/sky_total.yaml` (whole-token mint/send for all six primes) and "MSC settlement instructions — November 2026" sections + workbook sheets appended to `settlements/spark/2026-11/summary.md` and `settlements/grove/2026-11/summary.md`.

## Grove balance sheet, October–November

January–September is byte-identical to `b223187d9424` (pinned to the accounting-reference revisions in its selection); October–December advance to the latest merged-code entity months with the claims filled from `scripts/bs_claims_2026.json`:

| Row | October | November | Source |
|---|---:|---:|---|
| Receivable from Sky | 2,170,826.00 | 2,024,753.00 | MSC settlement instructions |
| Payable to Sky | 8,866,792.00 | 6,611,941.00 | MSC settlement instructions |
| Accounts payable | 10,766,176.88 | 8,538,836.88 | instructions + expense accrual (estimate) |
| Total liabilities | 1,573,696,016.01 | 1,345,377,323.86 | recomposed |
| Retained earnings | 4,124,945.22 | 2,957,469.76 | roll: September 4,283,876.03 + statement net income |
| JTRSY Basin escrow | 100,000,000.00 | 100,000,000.00 | settlement per-venue E41 |
| Wallet rows, non-stable, other assets, token awards | filled | filled | workbook cells, quality flagged |

Totals tie the reviewed workbook: accounts receivable and payables exact, total liabilities exact both months, October total assets within $0.50.

## Spark balance sheet, November

| Row | Value | Source |
|---|---:|---|
| MSC receivable from Sky | 2,042,585 | registered November instruction |
| MSC balance due to Sky | 11,301,039 | registered November instruction |
| Accrued expenses | 1,109,881.61 | workbook (estimate) |
| Token awards | 106,652,806.62 | workbook (estimate, final November award) |
| Funds from off-chain accounts | 1,290,001.00 | workbook (estimate, +90,000 increment) |
| Spark Blue Chip USDC (XLayer) | 49,228,306.79 | workbook (estimate), new position under Morpho vaults |

`current_earnings` keeps the cash-flow-consistent roll (−4,860,224.89), per `test_spark_equity_uses_approved_cash_months`; equity moves by exactly the +90,000 increment.

## Spark cash flow, November

Two derivable rows: `token-incentives` 0 (income statement shows no SPK incentive accrual) and `funds-from-offchain` +90,000. Statement-side aggregates move by exactly +90,000 and the reconciliation and cumulative gaps absorb −90,000; measured rows stay untouched.

## Guardrails

- `scripts/stage_grove_bs_pinned.py`: January–September value cells identical to the approved statement, pinned months resolve to their recorded reference revisions, dropped layout rows carry no displayed history.
- `scripts/stage_bs_claims.py`: Spark changes stay inside the intended November row whitelists, `position.S73` is the only added line, the Spark cash-flow line set is unchanged.
- Every claims entry in `scripts/bs_claims_2026.json` carries value, quality and source; MSC-instruction rows are supported, workbook-only cells are estimate.

## Verification

- `python scripts/approved_dashboard_release.py verify --base origin/main` → 33 releases, 92 immutable statements.
- `pytest tests/unit/test_approved_dashboard.py tests/unit/test_autumn_income.py` → 11 passed.
- November instruction arithmetic ties to the cent: spark mint 9,833,842.36 + 1,467,196.61 = 11,301,038.97 → 11,301,039; grove 4,703,659.06 + 1,908,281.71 = 6,611,940.77 → 6,611,941.

## Rollback

`python scripts/approved_dashboard_release.py rollback a9755ca066b02b4d2c2bbcae2290fa844b22ac9adf531e8d956bfbc344c6a437`

## Commits

1. `2afbad8` — pinned-staging tool with history guardrails
2. `8bcbdd7` / `139310f` — intermediate staging and retraction (one release per PR)
3. `a86de2fe` — register the November 2026 MSC settlement instructions
4. `2632bdf3` — balance-sheet claims release staging
5. `e2c71fef` — retract to fold the cash-flow fills into one release
6. `f76d1ea9` — derivable Spark November cash-flow rows, final release `526ef10d`
