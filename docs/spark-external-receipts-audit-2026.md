# Spark external operating receipts, January–September 2026

This audit explains item 15 of the review following #324 and #332. The reviewed Spark cash-flow publication uses a separate row for verified external cash realizations. Accounting-reference uses a zero for row 14 under D-272 and presents such cash through its net-income, retained-yield and settlement bridge. The row-level difference is therefore a presentation and recognition-timing comparison. The table below reproduces the original review baseline. See the [refreshed ledger controls](../reconciliation/spark-2026/external-receipt-ledgers.csv) for the current revisions.

| 2026 | ERC-4626 yield realized | Maple-related receipt | Steakhouse yield realized | SKY staking receipts | Published external receipts |
| --- | ---: | ---: | ---: | ---: | ---: |
| Jan | 555,236.12 | 383,178.08 | 0 | 0 | 938,414.20 |
| Feb | 5,926.80 | 0 | 0 | 0 | 5,926.80 |
| Mar | 27,284.67 | 0 | 0 | 2,095.07 | 29,379.74 |
| Apr | 190,187.58 | 0 | 6,946.08 | 0 | 197,133.66 |
| May | 3,047.06 | 0 | 0 | 0 | 3,047.06 |
| Jun | 110,399.07 | 0 | 0 | 0 | 110,399.07 |
| Jul | 2,866.52 | 0 | 0 | 0 | 2,866.52 |
| Aug | 156,404.32 | 0 | 0 | 0 | 156,404.32 |
| Sep | 546,107.10 | 0 | 0 | 0 | 546,107.10 |
| **Total** | **1,597,459.24** | **383,178.08** | **6,946.08** | **2,095.07** | **1,989,678.47** |

To reproduce, resolve the Spark cash-flow report's monthly revisions, read each retained event ledger and group `external-receipts` by classification reason. Exclude Anchorage events ending in `:loan-interest` when reconciling to the published row. The [cash accounting bridge](../src/settle/revenue/cash_flow/accounting_bridge.py) already carries authenticated Anchorage interest through net income and deducts those events from external cash receipts. The ERC-4626 entries use redemption or withdrawal proceeds above carried principal. January's Maple-related transfer is transaction `0xe8e9fa97ba936198cb147decccb93e24852503d25240f82f4bfc3612800eebed`, log 724, and is tagged as cash realization in the retained ledger.

## Refresh against 43ec48f

The [January Maple transfer](https://etherscan.io/tx/0xe8e9fa97ba936198cb147decccb93e24852503d25240f82f4bfc3612800eebed) is now included in net income. Deduct its 383,178.08 USD from the original row along with the loan interest already excluded by the bridge. January now shows 555,236.12 USD and January–September total 1,606,500.39 USD. September remains 546,107.10 USD.

Re-read each approved cash-flow revision from the retained reporting database and verified its full evidence digest. In the attached CSV, group by period and sum the ERC4626, Steakhouse and LSSKY categories. Loan and Maple are shown as separate control amounts. This reproduces the current external-receipts row in every month. The comparable row in accounting-reference afd038b remains zero. This answers which receipts are present. Matching presentation would also require moving the corresponding income and retained-yield offsets. Zeroing this row alone would lose cash.

The baseline is [settlement-cycle release 71d2bd3e](../reporting-publications/releases/71d2bd3e10af02a1539dc408e3a5039308e84a45aeecff40e6a9019ee700a2fe.json). The comparison control is [accounting-reference 0fa4450, cash flow row 14 and D-272](https://github.com/soterlabs/accounting-reference/tree/0fa4450dfabfe816147c463e9105f7be079f7765).

## Check after operating-payment reclassification

[Updated ledger hashes and monthly controls](../reconciliation/spark-2026/external-receipts-after-payees.csv) correspond to cash-flow statement `358cb0323136b76cdea4ab0d8039f7a0dd7b1966739fe9a66ad837a83ad0f5e1`. Recomputed the full event digests after the sUSDS changes. The counts and amounts in every external-receipts category are identical to the earlier audit in each of the nine months. No further adjustment is required for finding 15.
