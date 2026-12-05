# Spark statement follow-up — December 2026

Reporting changes only. Published MSC settlements are not rewritten. Existing selections keep their saved inputs; revised figures require new reporting publications.

| Item | Treatment | Evidence / limitation |
|---|---|---|
| 1. PYUSD routing | Recognize the second payer to the same ALM, token and chain. Reject duplicate/unreviewed sources. | Jan 14, 2026: 1.25M PYUSD, tx `0x109c22ebdbdb3a975221ae7ea2b931bbae6fc40d0bcf6e37c0f4553b0c06dc05`, log 430. Feb 3 issuer-to-intermediary replenishment is not another Spark receipt. |
| 3. Savings cash flows | Add Arbitrum USDT and XLayer USDC/USDT to the principal/interest history and cash perimeter. | Same contracts already used by the closing balance sheet; complete history required, including transferred-share principal. |
| 5. MSC corrections | Recognize signed gross claim components in their original earning months. Clear only on the executed spell date. Cash remains on transaction dates. | Versioned `spark_msc_gross.v2.json`; every component sum equals the independently authenticated payout/debt increment. Recomputed investment income is not increased again by a correction payment. |
| 6. Provisional equity | December 2025 retained earnings −61,828,587.67; token awards 81,612,739.67; operating opening capital 1,628,504.60. Genesis remains 25M separately. | User-approved estimate from accounting-reference commit `abce5e97ac8fee1535eb62bd20041f340d173926`. Includes pre-launch token awards and offsetting expenses. Subsequent earnings use our own income inputs, not reference closing-equity totals. |
| 7. Launch liquidity | Expense on send; credit expense on return; no loan/receivable asset. | Exact reviewed transfer logs, including 860,000 USDC returned in June 2026. Finite event list, not an unrestricted payer rule. Historical 2025 movements are included in the provisional opening, not booked again in 2026. |
| 8. Savings ETH | Retain ETH assets, depositor liabilities and interest. Keep deposit/withdraw principal in a noncash token-unit memo. | WETH is never valued at $1 or included in stablecoin cash flow. |
| 9. Bridge transit | Reuse the capital replay's authenticated native-USDS and CCTP v1 matching. Add outstanding claims separately from wallet cash and allocations. | Supported subtotal only; CCTP v2 and non-ALM cluster routes remain unverified. Missing collection never means zero. |

## Reproduction and publication

1. Publish reviewed Spark income components using `python -m settle.revenue.spark_reporting_job --from 2026-01-31 --to 2026-09-30 --review-inputs` (see command help for environment options).
2. Publish cash-flow evidence using `python -m settle.revenue.cash_flow.job --from 2026-01-31 --to 2026-09-30 --review`.
3. Publish closing snapshots using `python -m settle.revenue.balance_sheet_job --from 2026-01-31 --to 2026-09-30`.
4. Check the reporting API's selected revisions and coverage. Do not interpret partial totals as a complete reconciled balance sheet.

Monthly jobs retain raw inputs and append new revisions. Earlier selection tokens remain valid. API deployment must contain this code before serving the new revisions.

## September checks

The new gross ledger yields **4,467,262.52 receivable** and **12,412,673.57 payable**. Differences of cents from the reference sheet are retained execution-rounding residues, not additional revenue. MSC #14 was executed on **23 November 2026**, tx `0x4babaf4be2f91bdcf19e8c7213144ed0481d05ac468bb27aae24de272a644e29`: 4,188,099 USDS paid and 14,048,690 USDS debt, plus normalized-debt rounding.

Previous independent bridge research found **573,659.762129 USDC + 30,000 USDS = 603,659.762129** outstanding on September 30. The collector reruns message matching at each closing cutoff; it does not import the reference cash-flow residual of 603,659.65.

## Remaining limitations

- Opening equity and July 2026 cash-settled awards (1,260,870.02) remain provisional authored inputs. Missing current-year expenses must not become zero.
- Contractual issuer accrual less receipts remains the rewards policy; the routing fix does not decide disputed historical terms or payment coverage periods.
- No new loan-interest estimate is inferred from Anchorage principal movements.
- A bridge subtotal does not certify every bridge route, and unsupported routes keep the balance sheet partial.
- Full statement reconciliation remains separate; no balancing adjustments are introduced to match the reference sheet.
