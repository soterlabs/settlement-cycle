# Reporting | Fill Grove and Spark October–November balance sheets and close the Spark November cash-flow gap

## Summary

Stages approved dashboard release `7f8c7ddd`: the Grove and Spark balance sheets carry their October–November claim, wallet, accrual and equity rows from the registered MSC settlement instructions and reviewed inputs, and the Spark cash flow carries the November MSC settlement, expense accrual, off-chain funding and net-income rows with the gap diagnostics recomputed. January–September stays on the exact revisions recorded in the approved release `a9755ca06` selection, and the November MSC (#15) settlement instructions are registered in both November settlement summaries. The release activates when this branch merges and deploys; the API serves the deployed commit's approved release.

## What ships

| View | Before | After |
|---|---|---|
| Grove balance-sheet | `b223187d9424` | `be73ca942ee2` |
| Spark balance-sheet | `a2421c4926c8` | `63aa095ed56f` |
| Spark cash-flow | `3cadcfda833b` | `b8950044fb4f` |

Plus the November MSC instruction registration: instruction sections + workbook sheets appended to `settlements/spark/2026-11/summary.md` and `settlements/grove/2026-11/summary.md`.

## Spark cash flow, November — the gap closes

| Row | Before | After | Source |
|---|---:|---:|---|
| net-income | 0 | −2,829,359.35 | workbook income statement (estimate) |
| sky-settlement-noncash | unavailable | 11,301,039 | registered November MSC instruction (supported) |
| expenses-booked | 0 | 928,282 | November expense schedule (estimate) |
| token-incentives | 0 | 0 | income statement: no SPK accrual |
| funds-from-offchain | 0 | 90,000 | workbook (+90,000 increment) |
| **reconciliation-gap** | **8,519,735** | **−970,227** | recomputed: measured − statement |
| cumulative-gap | 7,932,855 | −1,557,107 | chains Nov; Dec follows |

The reconciliation-gap and cumulative-gap diagnostics recompute from the row's own component definition (measured-change − net-cash-change) at 300-digit precision, exceeding decimal.js's 100-digit validation context. The remaining |gap| of ~$970K is the Sky receipts (4,188,099: 3,287,879 allocation + 900,220 demand-side) that the event collector observed as 0 — they settled after the November collection window — plus the cash-perimeter difference.

## Spark balance sheet — the equity contract holds

`test_spark_equity_uses_approved_cash_months` ties BS `current_earnings` to the cumulative CF `net-income`. The net-income fill moves the cumulative through November to −7,689,584.24, so:

- `current_earnings` Nov and Dec = −7,689,584.24 (Dec matches: December CF net-income is zero so far)
- `total_equity`, `liabilities_equity` (Nov + Dec + totals) absorb the same −2,829,359.35 roll
- The workbook's retained earnings moved by exactly −2,829,359.35 (row 92, Oct→Nov), confirming the roll

Other November fills (unchanged from the earlier staging): MSC receivable 2,042,585 / payable 11,301,039, accrued expenses 1,109,881.61, token awards 106,652,806.62, funds-from-offchain +90,000, XLayer vault 49,228,306.79 as new `position.S73`.

## Grove balance sheet, October–November

January–September byte-identical to `b223187d9424` (pinned to the accounting-reference revisions in its selection); October–December advance to the latest merged-code entity months with the claims filled: receivables, payables, wallet rows, non-stable, equity, JTRSY Basin (E41). Total liabilities ties the workbook exactly both months; October total assets within $0.50.

**Grove cash flow is not amended**: every cell already carries the pipeline's value; the gap (2,900,800 Oct / 464,985 Nov) equals the `unclassified-net` residual exactly — transfers the event collector saw but could not classify into the direct-method rows. The workbook classifies them (its own gap is $0.58), but the release's row values are the pipeline's own classification; closing this needs a classification pass on the transfer ledger, not a cell fill. Follow-up.

## Verification

- `python scripts/approved_dashboard_release.py verify --base origin/main` → 33 releases, 92 immutable statements
- `node scripts/review_dashboard_release.mjs` (CI command, local) → no validation errors
- `pytest tests/unit/test_approved_dashboard.py tests/unit/test_autumn_income.py` → 11 passed
- November instruction arithmetic ties to the cent: spark mint 9,833,842.36 + 1,467,196.61 = 11,301,038.97 → 11,301,039; grove 4,703,659.06 + 1,908,281.71 = 6,611,940.77 → 6,611,941

## Rollback

`python scripts/approved_dashboard_release.py rollback a9755ca066b02b4d2c2bbcae2290fa844b22ac9adf531e8d956bfbc344c6a437`
