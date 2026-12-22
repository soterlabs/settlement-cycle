# Building a prime income statement

Updated 9 November 2026 after the Spark review. Start with
[ACCOUNTING_RULES.md](ACCOUNTING_RULES.md); the
[cash-flow guide](CASH_FLOW_STATEMENT_GUIDE.md) uses the same income selection.
Apply the principles to Spark, Grove, Osero and other primes, but establish each
prime's own contracts, ownership, grant terms and source coverage.

## 1. Define each source and period

Record the reporting entity's full wallet/chain and offchain position scope.
Enable reporting independently from settlement eligibility. RWA positions may be
presented as vaults, but token activity alone does not establish accrued revenue.
Preserve contract/service records and use estimates when terms/history are gaps.

Every leaf must have a reporting API metric, a period, its recognition method,
quality/status and retained source revision. A configured venue is not evidence
of zero income. Do not sum daily estimates on top of an authoritative monthly
source. DR remains missing until the approved monthly publication exists.

## 2. Separate principal, yield and price movements

| Component | Income statement | Evidence/control |
|---|---|---|
| Principal subscription/redemption | Exclude from revenue | Pinned balances and actual capital events; loan principal overrides |
| Native supply/LP/RWA return | Allocation revenue | Closing position − opening position − subscriptions + redemptions, with event-time valuation; separate reward tokens and price effects |
| Interest on a non-USD asset | Allocation revenue, translated to USD | Interest units earned, priced at the supported daily/event methodology; closing total position value is not revenue |
| Prime-owned asset price change | Net gains on non-stable assets | Flow-adjusted daily/transaction revaluation; exclude income already recognized on receipt |
| Matched Savings-funded ETH principal FX | Net out of gross management gains and funding cost | Match backed asset and depositor claim units at the same boundaries/prices; retain both gross audit metrics |
| Residual own ETH/reserve exposure | Retain genuine price gains/losses | Net ALM asset FX less matched depositor FX; retain separate own Ops gains |
| Savings depositor interest | Cost of capital | Reconciled VSR/index/Drip interest units and pending interest, translated to USD; exclude depositor principal and its matched principal FX |
| Fees/rewards received in nonstable tokens | Income at earned/receipt value under the approved method | Subsequent changes go through gains; selling later does not recreate the original revenue |

Example: 100 ETH of depositor principal backed by 100 ETH appreciates by 10,000
USD. Asset and liability price effects offset; neither is interest revenue/cost.
If interest owed grows by 1 ETH, its USD value remains funding expense. Any ETH
exposure owned by the prime above the backed depositor claim still has gains.
Do not describe this correction as removing principal that had been booked as
revenue: principal balances were excluded already; their price revaluation was
the gross presentation issue.

## 3. Handle curator self-fees once

| Item | Treatment |
|---|---|
| Vault yield before a performance fee | Do not add a self-fee rebate again |
| Vault yield after a performance fee | Add back the portion returned to the prime on its own supplied capital |
| External-depositor fee portion | Curator fees |
| Own-deposit fee portion | Same vault's allocation revenue, as a reversal of the internal deduction |
| Fee shares minted to controlled recipient | Income in kind/entitlement evidence, not cash received or new supplied principal |

100 of underlying interest less 10 paid back to the same reporting entity is
90 net vault yield + 10 own-deposit rebate = 100 allocation revenue. Moving 10
out of gross curator fees into that allocation leaves total revenue unchanged.
Fees paid to an outside recipient remain a real cost. External fees received
are additional revenue from external capital, not a self-charge.

Authenticate fee mints and value at event NAV. Split with controlled share
ownership immediately before the fee mint; account for V1/V2 event ordering and
pending unminted entitlement at both boundaries. Reconcile transfer histories to
onchain supply/balances. Keep attribution provisional where scope/method is
unconfirmed. Public dashboard totals are cross-checks, never balancing targets.

Spark's API retains net NAV yield/supply rates in `native_revenue_usd`, a separate
`self_curation_rebate_usd`, and their sum in `allocation_revenue_usd`. Family
allocation totals use the sum. Fee ledger gross entitlement is evidence;
`external_curator_revenue_usd` is the statement amount. Never sum gross ledger
fees again on top of the two economic revenue buckets.

## 4. Own-token compensation: SPK, GRV and others

| Question | Required treatment |
|---|---|
| Contributor services or user incentive programme? | Compensation and benefits for services; incentives expense for user programmes. Keep beneficiary/programme sets disjoint. |
| What is the expense period and valuation? | Approved grant terms: total award, valuation basis, service start/end, vesting/conditions, amendments and cancellations. Claims do not define service expense. |
| Spark's provisional grant | 1.2bn SPK × 0.065117 USD / 48 months = 1,627,925 USD monthly, June 2025–May 2029. In this implementation only 2026 is exposed; MTD is calendar-day prorated and future cells stay blank. |
| Grove/GRV | Obtain Grove's grant terms and valuation policy. Do not copy Spark's price, quantity or schedule, or equate every GRV transfer with compensation. Unknown remains TBD. |
| Expense sheet later includes the grant | One source of expense: set the explicit inclusion flag for the new archived sheet revision; suppress the extra expense feed and retain the matching noncash add-back. |
| Native token cash purchase | Actual cash transaction in its own category; never add it as a second service expense solely because tokens were acquired. |

Archive authored inputs under their content digest. Income selections and cash
flow dependencies pin the same expense-input revision. Missing or provisional
grant data must retain its status; do not silently assume zero or certify costs.

## 5. Build the statement and verify

Rows in the Sheet's order (accounting-reference `is_layout.py`):

| Statement row | Calculation/source |
|---|---|
| Allocation revenue | Native yield + relevant own-fee rebate + allocation-linked issuer/lending rewards, each once; exclude Sky-owned yield using effective dates |
| Cost of capital | Base rate (chargeable Sky funding) plus user deposit rate (depositor interest), excluding matched Savings principal FX |
| Net interest income | Allocation revenue − cost of capital |
| Demand-side revenue | Published agent rate and DR; GAR only for an eligible prime (currently Skybase) |
| SparkLend fees | Verified reserve treasury receipts, including nonstable receipts valued once |
| Curator fees | External fees only, as above |
| Noninterest revenue | Demand-side revenue + SparkLend fees + curator fees |
| Net operating revenue | Net interest income + noninterest revenue |
| Other income: Incentives and rewards | Programmes not tied to an allocation; exclude rewards already in allocation revenue |
| Other income: Gains (losses) on non-stable assets | Genuine own price gains/losses, after matched Savings principal FX removal |
| Total net revenue | Net operating revenue + other income |
| Total expenses | Operating expenses + incentives expense (including DR paid to partners) + other expenses; contributor compensation once |
| Net income | Total net revenue − total expenses |

Category captions have no amount. Hidden dust rows retain their underlying
revenue in totals/API evidence; hiding them must not erase historical data.
Gains are signed; negative values use minus signs. Match comparable YTD revenue
and expenses to the last common supplied month without suppressing live MTD
revenue cells. Use source revisions for exports and refresh live API reads so
new publications replace TBD without manual UI edits.

Test: capital-flow neutrality; interest versus price effects; source before/after
fees; gross-fee split conservation; token compensation exactly once; old selection
replay; effective ownership dates; missing ≠ zero; no orphan layout rows. Removing
matched ETH gross FX and reclassifying self-fees must not alter net revenue.
Contributor compensation lowers net income and is added back once in cash flow.

## Source locations / rollout

`financial.py`, `financial_spark_review.py`, `spark_curator_attribution.py`,
`statement_rollups.py`, `spark_reporting_job.py`, `expense_inputs.py`, and
`cash_flow/build.py` implement the Spark reference. Use
[the review audit/runbook](SPARK_REVIEW_2026_11.md) for reviewed v3.11/events.v2
rollout, source/cash backfill and legacy-policy preservation. No MSC replay is
part of a reporting methodology correction.

### Treasury vault example: 3F x Steakhouse USDC

`spark_steakhouse.py` reconstructs the owned shares, independent boundary quotes
and actual cash funding events. It publishes monthly native accrual and a
separate cash principal/yield split. Do not book the full redemption or all
lifetime yield in the redemption month. The Jan–Apr 2026 revenue sums to
6,946.081435 USDC; the principal is 1,107,900 USDC and is excluded from revenue.
Receipt of previously accrued income clears that accrual; it is not a second
income source. Adding a cash receipt cannot replace checking its earning period.

## Grove entity publications

See [the Grove entity reporting contract](entity/README.md) for frozen cross-statement sources,
shared provisional expenses, month-end stock collection, lifetime vault redemption
cost-basis proof, explicit missing ownership/treasury inputs and recurring replay.
Use the per-prime perimeter and policy; never reuse Spark opening balances or token terms.

## December 2026 Spark/Grove alignment

Follow [the December 9 accounting rules](ACCOUNTING_RULES.md#december-9-reference-alignment-spark-and-grove) for retained allocation yield, noncash Sky obligations, issuer payment periods, capped JAAA, conversion results and pass-through payments. Keep principal out of income; net self-curator fees into allocation return, preserve the matched Savings ETH principal-FX elimination, and add own-token compensation back exactly once. Historical source coverage never authorizes extrapolating later months. Rebuild dependent reporting publications together; never recalculate MSC as a reporting side effect.

## Sheet layout (22 Dec 2026)

`statement_layout.py` lays every prime's published statements out in the Sheet's rows
(accounting-reference 505f039: `is_layout.py`, `line_labels.py`, `is_token_rows.py`). It runs over
the finished API payload in `dashboard_publication_job` and in
`approved_dashboard_release.py stage-layout`, and it changes no figure. Payload lines keep their
cells; the subtotals it adds (`statement.noninterest_revenue`, `statement.net_operating_revenue`,
`statement.other_income`, `statement.incentives_expense`) are signed sums of payload lines under the
payload's own coverage rules; Total net revenue and Net income are the lines they were. Token rows
under Incentives and rewards and under Gains list the five largest by the sum of monthly absolute
amounts, then "Other tokens". A Sheet row that needs a figure the payload does not carry belongs in
the build, not in this pass; splitting a payload line into the parts it was built from is the one
exception, read from the same pinned input and checked against the line's own sources.

The rest of the Sheet's rows (23 Dec 2026):

- Shared rows (is_layout.py) show on every prime, nil where it has none: Curator fees, User
  deposit rate, and Other income with Incentives and rewards and Gains. A row the payload lacks is
  added as nil ("None."). These rows carry `always`, so the dashboard shows them even when nil.
  Keel and Skybase keep no allocation rows. Two exceptions, from the owner (23 Dec 2026):
  Governance Accessibility Rewards is Skybase's alone, so no other prime gets a nil row; and
  Skybase's income statement keeps its rows as they were, with no nil or unmeasured rows added.
- Gains (losses) on stablecoin swaps, Other interest income and Unidentified receipts sit under
  Other income as unavailable: the engine does not measure them yet. They are not components of
  Other income, so Other income and Total net revenue keep their figures.
- Grove's Compensation and benefits splits into Cash and Prime tokens. Prime tokens is the
  contributor grant (`grants.accrued` over the pinned `grove.json` terms the line was built with),
  and Cash is the rest. The Adjusted block (D-281) follows Net income: Total expenses, Less: Prime
  token expenses (the grant, Prime token incentives, Token liquidity and listing costs), Adjusted
  expenses and Adjusted net income. Spark's split and Adjusted block are composed by the dashboard
  with its expenses.
- A month an entity statement does not cover (Net income not applicable, as before Osero's July
  2026 start) shows every row as not applicable. Osero's Cost of capital and External lending
  rewards came out of the projection as unavailable there; the pass marks them not applicable and
  takes their year totals again without those months. No amount moves.

## The Sheet's decisions of 15 to 22 Dec 2026

accounting-reference 505f039 records decisions that move figures. Live statements take them from
code; the approved statements of 9 Dec take them from `scripts/stage_sheet_december_decisions.py`.

- Base rate is what Sky charged (D-291). The June and July 2026 reports were re-run in September
  with the rate formula that starts in August; settled months stand, so what the re-run added is
  left out: Spark 53,607.89 (June) and 43,705.50 (July), Grove 39,939.59 (July)
  (`sky_rerun_exclusions.py`). Spark's statement carries it as the Base rate component
  `funding.sky.rerun_after_settlement` from statements built on 22 Dec 2026; earlier retained
  selections reproduce. Grove's July correction is in its funding journal
  (`entity/funding_corrections.py`). Nothing is owed, so Payable to Sky does not move; the cash flow
  shows it in the gap, as the Sheet's check 1 does.
- A cost Sky paid for a Prime Agent and a settlement took back is the Prime Agent's expense in the
  month Sky paid it (D-283). Grove: 34,902 in April 2026 External services (paid 21 Apr 2026, taken
  off MSC #10), in `entity/sky_paid_costs.py`. Owed to Sky in Other payables at 30 Apr and 31 May;
  settled by offset, so no expense is paid in cash.
- SPK sent for liquidity (D-052): 20,000,000 SPK on 17 Jun 2026, 393,819.84 at the day's
  average price, booked in Token liquidity and listing costs (`spark_liquidity_tokens.py`, Spark
  expenses v4). It is an own-token expense: added back in the cash flow and credited to Prime
  token expenses.
- Spark DevCo's 10 Apr 2026 payment to the Arkis SAFE payee is an ordinary expense paid (D-237),
  not an excluded investment outflow.
- Other income takes the Sheet's last three rows (`sheet_other_income.py`), from statements built on
  22 Dec 2026:
  - Unidentified receipts (D-259): stablecoins from senders not identified, in the month received.
    Spark 33,129.32 (January), 10,750 (July), 8,502.75 (September) and 90,050 (November); Grove
    105.47 (March), 5,768.94 (April), 9,259.28 (June) and 6,500 (July). Each receipt is pinned to
    its transaction. November's 90,000 from Coinbase Prime is no longer funds from off-chain.
  - Gains (losses) on stablecoin swaps (D-284, D-297): the Sheet's monthly amounts for Spark.
  - Other interest income (D-028, D-055, D-308): interest on savings tokens held outside the
    allocation system, and the interest only on swept fee tokens over non-stable assets. That
    interest leaves the reserve gains (`revaluation.ops_reserves_interest`). The Sheet's row also
    holds the Steakhouse vault and SKY staking, which the statements show on their own lines.
  The cash flow reverses the interest that is not cash: fee-token interest in Non-stable transfers,
  savings-token interest in Other non-cash. Savings ETH, net is in gains every month (D-239).
- Spark's allocation revenue takes what the Sheet books and the engine does not measure
  (`sheet_allocations.py`), from statements built on 22 Dec 2026: sUSDC at the Ethereum ALM Proxy
  (D-056), 153,236.93 (October) and 125,127.34 (November); Spark Blue Chip USDC on XLayer (D-047),
  6,389.04 (November); and the Uniswap v4 USDT / USDS fees the settlement did not charge (D-063),
  from 26 May 2026. The cash flow reverses them as allocation yield kept.
