# Spark balance-sheet accounting: review scope

Updated 2 December 2026. Reporting only; this change does not amend MSC calculations or published settlement reports. Chain evidence establishes balances and transfers. Ownership policy and legal entitlement require their own sources.

## Included

- Exclude historical SDE legs from Spark assets and offset the same values against debt. Keep gross on-chain debt and the deduction visible in a memo, outside liability totals. Missing ownership evidence makes net debt unavailable.
- PSM3: value the ALM's USDC share as `USDC balance × ALM shares / totalShares`, at each chain's closing block; retain USDS/sUSDS in Spark assets. This is a balance-sheet ownership calculation, not a new borrowing-cost venue.
- S62 after designation: all uncollected fees belong to Sky. Exclude them from Spark assets and from the debt deduction; only USDT principal offsets debt. Preserve gross principal plus fees in the evidence. Other pools retain their existing treatment.
- Recognize $25m genesis capital from four exact USDS Transfer receipts, including the $1 test and $1,999,999 remainder, the $2.4m advance, and the $20.6m mint. Missing evidence leaves capital unavailable. New accounting v2 snapshots use this policy; v1 snapshots remain reproducible.
- Add the Arkis SAFE at **confirmed $4m historical cost**, contingent on successful payment evidence. User confirmed the investment on 3 December 2026. This is separate from the Arkis lending vault and is not a market valuation. Older snapshots retain their provisional classification.
- Preserve all Savings vault liabilities and controlled-holder eliminations, small holdings, and cumulative issuer reward accrual less receipts (negative = prepaid). These already exist; no new minimum holding threshold.
- Preserve previously pinned statement publications. New rows/offsets apply only to newly collected accounting snapshots.

## Historical SDE policy

Source: [Atlas, commit 6daa019](https://github.com/sky-ecosystem/next-gen-atlas/blob/6daa01968a0fc3fe67fdedc45761cf33ba114515/content/A.2%20-%20The-Support-Scope.md).

| Leg | Start | Last included day |
|---|---|---|
| PSM3 USDC, non-Ethereum | 13 Nov 2025 | Ongoing |
| Curve sUSDS/USDT: USDT | 13 Nov 2025 | 25 Jun 2026 |
| Uniswap USDS/USDT: USDT | 26 May 2026 | Ongoing |

Dates are inclusive UTC calendar dates. MSC's simplified venue configuration is not used to override these reporting dates.

## September reconciliation

Retained September closing stocks were compared with fresh historical PSM3 getters and the Arkis transaction receipt. LP fees use the independently reconstructed September fee-growth observations. Values below are USD, rounded only for display.

| Item | Amount |
|---|---:|
| Gross on-chain debt | 3,686,615,117.41 |
| PSM3 USDC excluded from Spark assets/debt | 12,036,805.62 |
| S62 USDT principal attributable to Sky | 40,036,067.42 |
| S62 uncollected fees attributable to Sky, excluded from debt deduction | 1,060.31 |
| Total SDE deduction | 52,072,873.05 |
| Reported net debt to Sky | 3,634,542,244.37 |
| S62 uncollected fees attributable to Spark | 0.00 |
| Provisional Arkis SAFE | 4,000,000.00 |

Arkis payment: [2 Dec 2025 transaction](https://etherscan.io/tx/0x742a35dbd975d28770014edb1a55e52597555a6ca801c80980230651fde33ab3), Foundation `0x92e4629a4510af5819d7d1601464c233599ff5ec` to `0xd5ff8bdef23fc3c8ff6815c6b4051f9809c877a5`. The collector stores receipt and canonical block evidence; it does not infer SAFE ownership from arbitrary transfers to that recipient.

## Remaining work before publication

1. **Gross MSC receivable/payable implemented:** new snapshots use separately verified approved cycle obligations, recognised at month-end and cleared on execution. Receipts verify both the USDS transfer and normalized debt increment at the historical ilk rate. Coverage is January–September 2026 including opening outstanding cycle 4. Seven month-end pairs match the reference directly. June/July are now available: the differences are explained by Reconciliations I/II excluded from the sheet, with a $1 June receivable rounding residual. This is a retrospective approved-obligation ledger, not an income restatement. Older snapshots retain their original projection.
2. **Trading-fee income:** current `spark_ownership.py` already assigns S62 post-designation return to Sky. The revised closing treatment now agrees: no fee enters Spark assets or the debt offset.
3. **Equity:** opening equity and token-award valuation remain pending. The full $25m genesis funding is now independently receipt-verified and implemented; token awards and opening earnings remain incomplete. Reviewed buybacks need complete opening-to-closing coverage before a cumulative equity row is published. No balancing plug or invented zero.
4. **SAFE resolved:** user confirmed Spark ownership and the $4m cost treatment on 3 December 2026. Payment evidence remains required; any later impairment or disposal needs dated evidence.

The existing reporting dashboard renders API rows dynamically; no UI change is included. A separate, reviewed refresh is needed after merge. No production refresh is triggered here.

## Issuer terms supplied by Spark

Daily EOD balances, ACT/365. RLUSD: 4.5% APR on idle ALM RLUSD, unborrowed SparkLend supply and open v4 RLUSD legs; Morpho receives only `max(4.5% − fee-net vault APR, 0)`. PYUSD: convert APY `DFEDTARL − 0.625% + 1.8%` to APR with `365 × ((1 + APY)^(1/365) − 1)`; spread 2.575% before 9 March. Apply to idle, unborrowed lending and open v4 legs; Curve eligibility ends in June. Confirm the applicable historical year/terms before extending coverage. USDG receipts every eight hours approximate accrual at cut-off.

Outstanding claim = opening supported claim + earned accrual − receipts. A negative supported balance remains prepaid; absence of full historical terms is a coverage gap, not proof that a liability should be deleted. These terms do not change cash-based MSC revenue.

ALM: `0x1601843c5e9bc251a3272907010afa41fa18347e`. RLUSD payer: `0xb70e0fad7d0cf4c187365a84e728802ab24ca78b`; PYUSD payer: `0xfc0539d019482d311c161ae3b756cdccdec45e87`. Morpho RLUSD: `0xfc8c624b6080a0a780583799f2a862de936f6e22`.

## Updated statement inputs and September comparison

The three methodologies and CSVs in the user's local `spark_stmt_input` folder are reference inputs, not authoritative balances or production import files. Their CSV exports do not retain the red-cell estimate flags. Source hashes, numerical comparison and limitations are retained in [the comparison artifact](spark-statement-reference-comparison.json).

Read-only replay: retained September closing getters and LP fee checkpoints, plus newly fetched genesis receipts. No new monthly MSC calculation or production database write. Twenty-one mapped lines match the supplied September sheet to the nearest dollar, including all six stablecoin SparkLend markets, three Spark Morpho vaults and Sentora, Anchorage, idle PYUSD/RLUSD, PSM3, Savings liabilities, genesis capital, SAFE and net Sky debt. S62 Spark principal is $9,964,152.95; net debt is $3,634,542,244.37. The sheet rounds these to $9,964,153 and $3,634,542,244.

This is not a full statement reconciliation:

| Item | Retained-data replay | Reference sheet | Outstanding issue |
|---|---:|---:|---|
| Cash | $225,472,230.91 known subtotal | $228,840,778 | Missing chain balances/transit; classification must also align. Not a certified cash gap. |
| MSC receivable | $4,218,121 | $4,218,121 | Verified gross obligation. |
| MSC payable | $11,627,438 | $11,627,438 | Verified gross obligation. |
| Total assets | Incomplete | $4,531,722,750 | Cash, rewards, perimeter and other missing components. |
| Total liabilities | Incomplete | $4,475,958,813 | Other payable coverage. |
| Total equity | Incomplete | $54,249,026 | Opening earnings, awards, buybacks and complete income bridge. |

Across the supplied CSVs, all 16 monthly income/cash-flow net-income figures agree; retained earnings movements agree within $1 rounding. Their September cash-flow gap is $43,870 and balance-sheet gap is $1,514,911; December 2025 balance-sheet gap is -$1,462,241. Those are internal checks of the references, not independent confirmations.

### Disposition of additional methodology proposals

- **Implemented here:** S62 fee ownership/principal-only deduction; independently evidenced genesis capital; `Equity investments` display label. Existing full-precision valuation, Savings coverage, SDE history and small holdings are retained.
- **Issuer rewards:** do not silently replace contractual daily accrual with receipt-date interpolation. That interpolation is an estimated historical fallback, requires opening-period coverage, and cannot finalize a period until its following payment arrives. The extra PYUSD payer is already known in `capital_income_sources`; integrating it into a complete historical issuer-accrual ledger still requires coverage verification. No change to MSC receipts.
- **Opening equity and token awards:** the updated May 2025 opening, programme allocations, contributor schedule, cash-settled awards and operating-wallet onboarding are useful specifications, but contain non-chain valuation/ownership assumptions. No spreadsheet equity totals are imported. The reference itself identifies unresolved opening USDe receivables and grant-funded expense coverage.
- **Launch liquidity:** recoverable advances, expenses, returned principal and token-sale proceeds must be classified separately. Do not adopt the sheet's expense/credit convention merely from transfer direction; agreements or confirmed classifications are needed.
- **Assets/cash:** staked tokens, bridge transit, pass-through user rewards, wrapped-token conversion and out-of-ALM savings holdings require source-specific evidence and consistent three-statement treatment. No balance is copied from the sheet to close a gap. The historical snapshots used here remain incomplete for some chains.
- **Gross MSC balances:** January–September execution evidence is complete. June/July reconciliation inclusion is supported by the linked posts; later cycles and Reconciliation IV need explicitly reviewed recognition dates before extending coverage.
- **Daily checks:** remain solely in the local follow-up PRD; neither monitoring endpoints nor daily check implementation is added by this PR.

Local reproduction/evidence: `/data/spark-bs-review-20261202/compare.py`, `genesis.json`, `september-stocks.json`, `september-report.json`. These contain retained public-chain evidence and local reference inputs; they do not travel with a Git checkout. Only the compact comparison artifact is tracked.

## Additional collection and gross-ledger evidence

`msc_gross_ledger.py` stores and revalidates public receipts, block metadata and historical Vat rates. The checked-in compressed fixture reproduces the ten executions without RPC access. [Monthly comparison](spark-gross-msc-comparison.json) exposes June/July differences instead of selecting the sheet by default. Both legs are cleared by the same full historical executive; this manifest is not a generic implementation of partial future settlement-module executions.

`scripts/collect_spark_cash_gaps.py --cutoff 2026-09-30 --output-dir <local-directory>` collects named XLayer, Gnosis and BSC stablecoin registries at historical closing blocks. It retains raw reads, chain pins and registry/config hashes, with per-chain checkpoints. Optional `--env-file` loads RPC configuration. No balances are published by this script. Empty or wholly failed reads are unavailable, never zero; registry completeness does not establish all-token or transfer-history completeness.

Local run `/data/spark-bs-gaps-20261202/`: XLayer and Gnosis named cash balances are zero; BSC archive reads remain unavailable. A separate canonical native-USDS scan identifies $30,000 in ALM-to-ALM transit at September close. CCTP v1 USDC scan started separately, with checkpoints; no claim of CCTP v2, non-ALM or all-bridge coverage. These research outputs have not been added to production totals.

Full pending accounting/evidence register: issuer opening claims and payment coverage; launch-liquidity classification; opening equity and pre-period awards; operating-wallet onboarding; token-award pricing/vesting and cash-settled awards; actual expenses versus budgets and accrued payables; complete buyback/dividend/capital coverage; Anchorage terms and accrued interest; future SAFE valuation changes; historical SDE caps and prime-funded seeding; later MSC correction cutoffs and combined-cycle allocation; cash versus allocation classification and out-of-ALM/transit ownership; token pricing and wrapped/staked conversions; measurement of Spark-owned and unclaimed rewards; Savings ETH principal/yield/FX separation. Capital/liquidity definitions and daily-check tolerances remain follow-up PRD matters.

## June/July MSC differences resolved

[Reconciliation I](https://forum.skyeco.com/t/msc-5-msc-9-reconciliation/28037) adds $5,645,919 owed to Spark (supply $5,888,835 minus demand $242,916), and $5,629,356 of debt (supply $5,888,835 minus Sky correction $259,479). The sheet's June receivable plus the correction is $9,746,442 versus the executed $9,746,443: retain the $1 rounded residual explicitly. June payable reconciles exactly to $16,923,682.

[Reconciliation II](https://forum.skyeco.com/t/settlement-reconciliation-msc-5-10-january-june-2026/28150) adds $521,619 owed to Spark (supply $563,527 minus demand $41,908) and $868,003 of debt (supply $563,527 plus Sky correction $304,476). Both July sheet amounts plus these corrections match execution exactly: $4,442,924 receivable and $9,465,419 payable.

These public posts explain composition and inclusion in cycles 10/11, not a requirement to restate earnings in June/July. The existing ledger is explicitly retrospective: approved cycle amounts recognized at cycle month-end, including subsequent reconciliation publication. A contemporaneous known-at-date statement would require a separate policy. No earning-month income, cash flow, original MSC report or execution amount is changed here.

## Confirmations of 3 December 2026

- **Anchorage:** Spark confirms interest is invoiced and settled monthly; the contractual rate is in legal agreements, not an on-chain accrued-value getter. Retain the existing `Anchorage · interest received` income line, net of registered principal repayments, and the separately reconstructed principal asset. Do not invent a rate, interpolate payment dates into interest periods, or assert zero unpaid interest. This resolves the reporting approach for now; a fully accrued loan-interest figure still needs invoice coverage/contract terms. No historical MSC income is changed.
- **Arkis SAFE:** user confirms the investment. New snapshots label the $4m receipt-backed historical cost as supported rather than provisional. The chain proves payment; user confirmation supplies ownership. It does not establish a current market price or future impairment. Older pinned snapshots retain their original quality.
- **Other holdings and rewards:** user confirms these belong to Spark, not Sky. Record that policy in new snapshots and the API methodology; do not subtract a Sky share. This closes the ownership question for those items, not their measurement coverage. Explicit historical SDE legs and S62's previously agreed all-Sky fee treatment remain unchanged. No new reward amount or missing balance is fabricated.
- **Issuer terms:** the repeated RLUSD/PYUSD formulas support the existing daily-accrual policy; USDG frequent receipts remain the practical cutoff proxy. This does not resolve historical opening claims, exact payment coverage or missing eligible balances. Do not erase a negative balance merely because payments are usually in arrears.

New accounting snapshots retain an exact versioned confirmation record, validated before projection; API methodology identifies its scope. Local comparison artifacts made before this confirmation remain historical evidence, not newly refreshed publications.
