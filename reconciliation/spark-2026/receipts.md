# Finding 15 · Spark external cash receipts

The original review found 1,989,678.47 USD through September. In settlement-cycle 43ec48f, [January’s Maple receipt](https://etherscan.io/tx/0xe8e9fa97ba936198cb147decccb93e24852503d25240f82f4bfc3612800eebed) of 383,178.08 USD at log 724 already flows through net income. January’s external row fell from 938,414.20 to 555,236.12. September remains 546,107.10.

| Jan–Sep 2026 | USD |
| --- | ---: |
| ERC-4626 cash realized above carried principal | 1,597,459.24 |
| Steakhouse yield | 6,946.08 |
| SKY staking receipts | 2,095.07 |
| Published external receipts | 1,606,500.39 |

[Monthly evidence](receipts.csv) uses the approved Spark cash-flow revisions on 43ec48f. For each revision, filter the retained event ledger to external-receipts, then sum amount_usd by reason. The [cash bridge](../../src/settle/revenue/cash_flow/accounting_bridge.py) deducts loan interest and the direct Maple realization already recognized in net income. Gross less those two columns equals the published amount in all nine months.

The comparison column is cash-flow row 14 in accounting-reference afd038b, zero under D-272. A zero in that row alone does not establish duplicate income. Preserve the observed cash and reconcile the allocation and retained-yield offsets together before moving any more receipts. This check identifies the sources of the line. It does not certify every underlying accrual.
