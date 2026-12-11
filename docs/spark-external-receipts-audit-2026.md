# Spark external operating receipts, January–September 2026

This audit explains item 15 of the review following #324 and #332. The reviewed Spark cash-flow publication uses a separate row for verified external cash realizations. Accounting-reference uses a zero for row 14 under D-272 and presents such cash through its net-income, retained-yield and settlement bridge. The row-level difference is therefore a presentation and recognition-timing comparison. The retained ledger contains the cash below.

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

Retain the reported cash until a transaction-level remapping proves equivalent treatment across operating cash, investing cash, and the income-to-cash bridge. Item 18 still needs a Maple accrual-period check. This audit does not establish whether the January repayment earned all of its yield in January. Keep that determination separate from the verified cash receipt.

The baseline is [settlement-cycle release 71d2bd3e](../reporting-publications/releases/71d2bd3e10af02a1539dc408e3a5039308e84a45aeecff40e6a9019ee700a2fe.json). The comparison control is [accounting-reference 0fa4450, cash flow row 14 and D-272](https://github.com/soterlabs/accounting-reference/tree/0fa4450dfabfe816147c463e9105f7be079f7765).
