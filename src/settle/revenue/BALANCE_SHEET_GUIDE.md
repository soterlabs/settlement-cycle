# Spark balance sheet — first slice

Read-only endpoint: `/v3/reporting/balance-sheet?prime=spark&year=2026`.
Optional `cutoff=2026-10-31`, or `revision=<selection>` for an immutable export.
The endpoint reads saved reporting publications only. It triggers no collection,
backfill or settlement writes. Existing 2026 snapshots supply the initial history.

## Stock versus flow

A balance sheet measures closing **principal plus earned yield**. An income
statement measures revenue and expenses. A cash flow statement measures movements.
Never sum closing balances into YTD or derive outstanding principal by summing
cash flows without an independently verified opening balance and noncash changes.
`Latest` copies the latest elapsed period, including its missing-data status.
It never falls back silently to a previous complete month.

| Line | Saved source / treatment |
|---|---|
| Cash and cash equivalents | Cash-flow `measured-cash`, using the same controlled wallets, token registry and closing block pins. Retain missing-chain coverage. |
| Allocation assets | Explicit mapped reporting venue **closing position values**. Group as SparkLend, Aave, Morpho, Maple, Arkis, RWA vaults, Anchorage, AMMs, sUSDS and earning stablecoins. Include principal; exclude raw cash venues already counted in cash. |
| 3F x Steakhouse USDC | Validated treasury-vault `closing_value`, not monthly revenue or cumulative deposits. |
| Non-stable treasury assets | TBD until closing holdings/valuation evidence is composed; monthly gains are not closing asset values. |
| MSC receivable / payable | Signed closing approved MSC control from the cash-flow projection, reclassified to its positive asset or liability side. A partial entitlement/receipt control stays TBD rather than certifying a balance or its sign. Treasury-vault and staking revenue are not owed by Sky. |
| Accrued issuer rewards | Positive RLUSD/PYUSD/USDG earned-minus-received balances. These are separate from the received tokens still held as allocations. Do not add vault-embedded yield again. |
| Prepaid issuer rewards | Negative earned-minus-received balances, shown as positive liabilities. Do not clamp an advance to zero or book it again as income. |
| Savings depositor liabilities | Gross closing vault claims (principal **and** interest), translated at the closing USD price for ETH. Reporting savings venues are liabilities, not additional allocation assets. Controlled-holder share eliminations remain TBD until proven. |
| Sky debt | TBD. Net draws are not proof of outstanding debt; require an independently pinned debt balance and the approved Sky-direct ownership treatment. |
| Other assets, receivables and payables | TBD where the closing balance is unsourced. Expense accruals minus payments alone do not establish opening payables. |
| Current-year net income | Cumulative published cash-flow `net-income`, retaining the reporting-income/approved-expense dependency, missing months and estimates. This is the sole flow intentionally accumulated into an equity component. |
| Contributed capital, reserves and opening retained earnings | TBD until independently sourced. Contributor own-token compensation may also require an equity credit; transfer/claim quantities do not establish grant valuation. Never use the balancing residual as equity. |

## Perimeter and dates

* Use reporting-enabled positions only. Savings claims, raw cash and issuer accruals
  have separate roles; never sum every row returned by the venue API as assets.
* Do not treat an AMM's revenue share as its closing ownership share. A nonzero
  Uni v4 USDT/USDS balance, and historical designated Curve USDT exposure, stay
  unavailable until closing Sky/prime ownership is independently proved. Do not
  designate PYUSD/USDS or RLUSD/USDS as Sky direct merely because they are AMMs.
* Historical columns require exact month ends. MTD prefers a common cutoff across
  venue, cash-flow and supplemental publications. If no common cutoff exists,
  expose only sources at the selected date; never mix dates within one closing
  stock. Immutable selections retain absent inputs as absent.
* Partial totals sum known disjoint components once. The unsourced asset,
  liability and equity rows mean this first slice is **not** a complete balanced
  statement. Do not publish a zero reconciliation residual as proof of accuracy.
* API rows own the hierarchy, metric values, provenance and status. The dashboard
  reuses statement typography and indentation, rounds display values, preserves
  exact CSV amounts and marks estimates. TBD is never a zero-only row.

## Next independent evidence

Pinned Sky debt; non-stable treasury inventory; gross savings-funded asset and
controlled-share eliminations; closing Sky-direct ownership; offchain loan
principal/interest receivables; accrued expense opening balances; opening capital,
retained earnings and own-token equity credits. Extend these source-backed rows
before describing the statement as complete. Do not infer them from the gap.

## Chain closing snapshots (policy v2)

`balance_sheet_sources.py` captures only month-end and completed-day stocks.
It never calls BA Labs or calibrates to benchmark balances. Chain state is the
authority; the benchmark comparison only identified contracts worth checking.
The collector saves finalized boundary headers, raw getter responses, closing
LP ownership and a content hash in `reporting_balance_sheet_snapshots`.
HTTP reads remain RPC-free. V1 immutable selections retain their original layout,
inputs and hash; v2 selections additionally pin the `stocks` publication.

| Gap | Closing source / treatment |
|---|---|
| Sky debt | Vat `ilks(ilk)`: normalized debt × rate / 10^45; no invented netting against Sky-owned pools |
| RLUSD / USDG SparkLend | ALM receipt-token balances, with the configured token scale |
| Savings-funded WETH | Full SparkLend WETH asset at closing onchain ETH/USD; savings claims are separate liabilities |
| Sentora RLUSD | Owned ERC4626 shares converted to underlying RLUSD |
| PAU sUSDC | PAU's ERC4626 claim, separate from idle wallet cash |
| PSM3 | ALM `shares(address)` converted through `convertToAssetValue`; not PSM reserves and not direct ALM sUSDS |
| Arbitrum / XLayer savings | Verified vault `asset()` and gross `totalAssets()`; historical absence requires an empty-code proof |
| Savings idle assets | Add only underlying balances outside the existing measured-cash perimeter |
| Pending subscriptions/redemptions | Reuse the reviewed async ownership adapters: issued/escrowed shares at current NAV plus fixed unsettled underlying. A zero wallet balance does not extinguish these claims |
| AMMs | Actual owned NFTs / LP shares at the pinned closing state, including V4 fee-growth claims |
| Sky-direct pools | Historically designated USDT principal leg belongs to Sky. Other legs and V4 fee claims belong to Spark. PYUSD is not SDE |
| Treasury | Reuse the entity's authenticated closing token inventories; market-quote valuations remain estimates and retain their component source |
| Anchorage | Offchain loan claim remains unavailable until principal repayments and opening principal are independently supported; an escrow wallet balance is not the loan |

Approved stablecoins use the existing USD-par accounting convention. ETH uses
the onchain Chainlink ETH/USD feed, with freshness and round checks. Bridged or nested sUSDS uses the local PSM3 rate provider where applicable. A missing
RPC, unsupported getter or stale oracle produces an unavailable value, never zero.
XLayer uses `XLAYER_RPC` when configured, otherwise OKX's documented public
mainnet endpoint (`https://rpc.xlayer.tech`). Never store private RPC URLs in proof
bundles or logs.

Replay closing stocks without recalculating daily P&L or MSC:

```sh
python -m settle.revenue.balance_sheet_job --from 2026-01-01 --to 2026-11-09 --workers 3
```

Set `SPARK_BALANCE_SHEET_ENABLED=1` on the existing Spark reporting publisher to
refresh closing evidence going forward. Run the reporting publisher only; this
must never trigger an MSC replay. Recheck partial publications and their `errors`.
Opening equity, contributed capital, controlled-share eliminations and payables
remain explicit gaps. Do not force the balance sheet to balance or relabel its
known subtotal as complete equity merely to match another dashboard.

### Differences that must not be “fixed” to a benchmark

Keep the existing, broader controlled-wallet cash perimeter. Do not omit Ops,
Foundation or DevCo cash to match a narrower ALM-only inventory. Keep prepaid
issuer rewards as liabilities when supported by the accrual/receipt ledger.
Do not replace actual claim ownership with a dashboard's gross AMM figure.
A residual labelled “surplus” elsewhere does not prove opening book equity.
Remaining incomplete categories must stay visibly partial/TBD, with their real
source references retained, rather than receiving a balancing amount.

Maple's later queue implementation `0x9dafee2bfc8eeb46c4fa80c998bc0c7e4804c644`
is accepted by the closing collector for S14/S15 only, alongside the configured
historical implementation. Its deployment identity is independently confirmed
by [Maple's address registry](https://github.com/maple-labs/address-registry/blob/dcfa876d95a2f2dd0158f0597f2882e324b5e876/MapleAddressRegistryETH.md);
the documented owner-specific queued/manual-share getters and all existing
asset/pool/controller checks still apply. The pointer and deployed implementation
code are captured from chain. This does not expand the MSC allowlist.

## Controlled Savings shares (closing evidence extension)

The closing-stock job now captures `savings_control`: a full Cartesian check of
all configured Savings vaults against the reviewed cash-flow controlled wallets
on each chain, plus the Savings vault contracts themselves. `balanceOf(owner)`
proves the shares; nonzero shares are valued through `convertToAssets(shares)`
and the same underlying/USD basis as the gross vault liability. `totalSupply`
and `totalAssets` bound the combined internal claims. The evidence keeps all
raw getters and pins; the API does not make these calls.

The existing `savings.eliminations` row deducts the supported internal claims
from gross Savings depositor liabilities. There is no additional asset to remove:
Savings receipt shares are already excluded from allocation assets and measured
cash in this reporting policy; the underlying investments/cash remain assets.
Zero is published only with complete zero-share evidence. Missing reads or
unsupported valuation leave the elimination TBD. Old pinned snapshots without
this extension reproduce their former unknown elimination exactly.

Independent historical reads found Spark ALM Ops Multisig
`0x2e1b01adabb8d4981863394bea23a1263cbaedfc` held Ethereum spUSDC
(`0x28b3a8fb53b741a8fd78c0fb9a6b2393d896a43d`) at January–May 2026 closes:

| Month | Internal claim, USD |
|---|---:|
| January | 1,138,408.001475 |
| February | 1,141,838.301370 |
| March | 1,145,479.550492 |
| April | 647,905.163815 |
| May | 649,876.261393 |
| June–October | 0 |

These are monthly **stocks**, not amounts to sum or settlement refunds.
`tests/fixtures/spark_savings_control_january.json.gz` retains the January raw
chain proof and scope. The adjustment affects only newly collected reporting
B/S snapshots: no MSC settlement, income, cash flow, or margins are recalculated.
A source backfill must be separately selected; the code change does not rewrite
existing publications. Other payables and opening equity remain unresolved.

### Other controlled-wallet ETH

Closing snapshots also add native/wrapped ETH held by reviewed entity wallets
outside the existing ALM inventory. Exclude Savings idle and intents custody;
exclude each primary ALM's native/WETH (already in `alm_eth`) and Ethereum Ops
WETH (already in the reserve-token inventory). Ops native ETH remains eligible.
Use the pinned Ethereum ETH/USD oracle for the additional disjoint stock.

October 31 chain checks found 33.279422951849623186 additional ETH/WETH,
worth $74,900.99885503939141603462. Most belongs to the DevCo and its reviewed
contractor Safe. January–October checks found nonzero omitted balances at every
month-end. These are balance-sheet assets, not newly earned revenue. No MSC
settlement is changed. Both this inventory and Savings consolidation run only
in the closing publisher; daily margin sampling keeps its existing call scope.

### Other reviewed treasury tokens

The closing publisher includes canonical Ethereum LINK and EURC held in reviewed
entity wallets, excluding Savings idle/intents custody and any token already in
the measured cash perimeter. These are explicit contract identities, never a
symbol-based discovery rule. The aggregate is labelled **Other treasury assets**
when these inputs are present; EURC is a euro-denominated claim, not a USD-par
stablecoin.

| Asset | Token | USD mark | Maximum age |
|---|---|---|---:|
| LINK | `0x514910771af9ca656af840dff83e8264ecf986ca` | `0x2c1d072e956affc0d435cb7ac38ef18d24d9127c` | 3,600 seconds |
| EURC | `0x1abaea1f7c830bd89acc67ec4af516284b1bc33c` | EUR/USD `0xb49f677943bc038e9857d61e7d053caa2c1734c1` | 86,400 seconds |

Addresses and heartbeats were checked against Chainlink's official
[reference directory](https://reference-data-directory.vercel.app/feeds-mainnet.json),
which is used by its [documentation](https://github.com/smartcontractkit/documentation/blob/main/src/features/data/chains.ts).
Token identities are documented by [Chainlink](https://docs.chain.link/resources/link-token-contracts)
and [Circle](https://developers.circle.com/stablecoins/eurc-contract-addresses).
Balances, decimals and oracle rounds are historical onchain reads at the same
closing block. Invalid/stale marks remain unavailable; there is no price fallback.

At October 31 this adds 308.696891100682853602 LINK ($3,589.848494485485) and
128.05 EURC ($143.06578325). These assets are absent from the existing MORPHO,
AVAX and reserve-token inventory. Other discovered tokens need verified
identity, entitlement and valuation evidence before they are added; unsolicited
tokens advertising stablecoin symbols are not priced at par.

### Anchorage loan principal (reporting only)

S23 uses reviewed USDC transfers between the configured escrow
`0x49506c3aa028693458d6ee816b2ec28522946872` and the main/OTC loan wallets
`0x8149c53ea54de2a62c9e4caef29478f1af4c7bd3` /
`0x8bcd4b0a1ad17521aa12057cabd40c1b32d23181`. The immutable v1 transfer policy
is `spark_anchorage_principal.v1.json`; raw positive transfers must match it
exactly through the pinned closing block. Unknown transfers, changed amounts
or missing history leave S23 unavailable. Zero-value poisoning logs are ignored.

**Approved assumption (17 November 2026):** the 17 August receipt of 51,267,944
USDC comprises **50,000,000 principal + 1,267,944 interest**:
[escrow receipt](https://etherscan.io/tx/0x3f9d9db712d79b632e4e4f5e7ea2e4386335efa20060b5c1f3fa2584314bfb08).
July's OTC repayment is interpreted as the funded 10M principal plus 36,438
interest. September's OTC 10M repayment and interest are separate transfers.
Other reviewed loan-wallet receipts are classified as interest. These are
explicit accounting interpretations, not fields encoded by ERC-20 transfers.

Month-end loan principal is 150M January–April, 250M May, 260M June–July,
and **210M August–October** (also November 15). September moves the remaining
10M OTC exposure to the main route; it does not add another 10M overall.
S23 is marked **estimate**, with the reviewed policy and events retained in the
closing evidence. No unmeasured interest receivable or impairment is inferred.

ALM→escrow funding alone overstates the loan: duplicate advances/refunds and
133,499.72 of separate April payments are not advances to these loan wallets.
The separate payments' expense/other-claim classification remains unresolved;
this change neither expenses them nor invents another receivable. Excess escrow
funding returned alongside interest is also excluded from loan principal.
Escrow cash and other assets are not included in this loan row.

This logic runs in the closing reporting publisher only. It does not modify
MSC cash-receipt classifications, settlement reports, current-year earnings,
or already selected historical reporting revisions. A source refresh and new
reporting publication are required to expose the new calculation in the API.

## Grove entity publications

See [the Grove entity reporting contract](entity/README.md) for frozen cross-statement sources,
shared provisional expenses, month-end stock collection, lifetime vault redemption
cost-basis proof, explicit missing ownership/treasury inputs and recurring replay.
Use the per-prime perimeter and policy; never reuse Spark opening balances or token terms.

## Sheet layout (22 Dec 2026)

For Grove, Obex and Osero, `statement_layout.py` gives the balance sheet the Sheet's rows
(accounting-reference 505f039: `line_labels.py`, `equity_layout.py`, `equity_of_which.py`):

- labels User deposits, Other payables, Opening balance, Other contributions, Add back: Prime token
  expenses and Token buybacks;
- equity in the order contributed capital, opening balance, retained earnings, prime-token add-back,
  token buybacks;
- Other payables inside Accounts payable, and Other contributions inside Contributed capital, each
  parent including its new child;
- Of which rows under Total equity: SubProxy (the SubProxy cash line) and Other (total equity less it).
  A month where either SubProxy cash or Total equity is unknown shows neither row, not all of
  Total equity as Other.

Total liabilities and Total equity do not move.

The rest of the Sheet's rows (23 Dec 2026), on every prime:

- **Spark** is regrouped into the Sheet's tree (`balance_sheet_grid.json`): Cash holds measured
  cash, assets in bridge transit and undeployed stablecoin savings deposits; Allocations by venue
  family (SparkLend markets, Aave, Morpho vaults, Maple, Fluid, Uniswap v4, Curve, then single
  venues); Accounts receivable (Receivable from Sky, Rewards receivable, Other receivables);
  Non-stable assets (the Savings ETH vault's WETH and the other tokens); Investments (Arkis SAFE,
  SKY (Galaxy deal)); Other assets (3F x Steakhouse vault, SparkLend deposits). User deposits sum
  Savings USDC and Savings USDT over their chains; Accounts payable holds Payable to Sky, Expenses
  accrued, not yet paid and Other payables (prepaid issuer rewards); Retained earnings is the
  opening balance plus this year's income. The Sky debt memo reads "Sky direct exposure (not part of
  the balance sheet)". Of which rows are blank: measured cash is not split by wallet.
- **Grove, Obex, Osero** get Investments before Other assets. Grove's Other assets row (the Arrakis
  vault's USDC leg plus the Galaxy deposits) splits into SKY (Galaxy deal), read from the pinned
  `grove.json` deposits that built it and checked against the row's own sources, and the
  GROVE/USDC pool, the rest.
- **Keel, Skybase** get the Sheet's face lines they hold: Accounts receivable and Other assets;
  Accounts payable; Retained earnings (opening plus current). The Sheet's nil face lines
  (Investments, User deposits, Opening balance, Add back: Prime token expenses, Token buybacks) are
  not added: the owner hides them on these two primes (23 Dec 2026).

Investments, User deposits and the five equity lines carry `always` on Spark, Grove, Obex and Osero:
the dashboard shows them nil or not, as the Sheet does. Token rows under Non-stable assets are not shown: Spark's
payload carries no per-token values, and Grove's per-token holdings cover October and November only.
In a month the balance sheet does not cover (Total equity not applicable, as before Osero's
30 June 2026 opening), the Of which rows are not applicable too, like every other row.

### Spark's opening equity, restated to the Sheet of 22 Dec 2026

Spark's 2026 equity rolls forward from a policy opening at 31 Dec 2025 (`spark_opening_equity.py`).
Policy v5 is the Sheet's 31 December 2025 at accounting-reference 505f039, restated from v4
(afd038b) by named movements, each with the decision behind it:

- Spark's start moves from 30 June to 31 May 2025 (D-101 to D-106). The Opening balance is two
  lines (D-103): Operating wallets 1,992,053.16 and Allocation system −1,341,568.07, the
  allocation system's holdings less its vault debt when it joins (D-088). The allocation system's
  2025 result before then leaves retained earnings (D-088, D-089, D-221).
- Retained earnings take the Sheet's other 2025 changes: Lido wstETH reward tokens leave the
  statements (D-249); unidentified receipts (D-259), other interest income (D-028), gas paid out
  (D-007), SPK sent to an unidentified payee (D-052), June 2025's operating expenses, tokens paid
  out and wallet gains (D-102, D-134, D-007), and the Nov–Dec 2025 Sky charges (D-061, D-253).
- Add back: Prime token expenses takes D-052's 195,250.89.

Total equity at 31 Dec 2025 is 43,658,391.32, down 39,739.66: the wstETH leaves Non-stable
assets, and Expenses accrued, not yet paid opens at 1,116,976.10 (`spark_payables.py` v2;
D-168, D-270, D-040). Retained closing documents keep the policy they were captured with, so v4
selections stay reproducible; `balance_sheet_job --replay-opening-equity` carries v5 and payables
v2 into the 2026 documents.

### Spark's allocations, from the Sheet of 22 Dec 2026

Balance sheets built on 22 Dec 2026 hold what the Sheet does and the closing snapshots do not
measure (`sheet_allocations.py`):

- Spark Blue Chip USDC on XLayer (D-047, Morpho vault `0xdb6c283f`), under Morpho vaults:
  49,228,306.79 at 30 Nov 2026.
- USDG held by the Ethereum and Robinhood ALM Proxies (D-070, D-302), under Allocations: from
  50.04 at 31 Jul to 3,936.78 at 30 Nov 2026.
- sDAI held outside the ALM Proxies (D-069, D-316), under Cash: 446.93 at the ALM Ops Multisig at
  28 Feb 2026.
- Uniswap v4 USDT / USDS: the fees earned and not collected are Spark's (D-063). The stored
  closings kept them out as Sky's (`excluded_sky_fees`); the builder returns them to the position
  (1,060.31 at 30 Sep, 3,631.80 at 31 Oct, 565.92 at 30 Nov 2026).

Each pinned cell cites its decision and the input's hash, and the month's closing stock
publication.

### Grove's trading desk and own pool, from the Sheet of 22 Dec 2026

- FalconX's working wallet (`0x94b398ac`) is outside Grove's cluster (D-306): its cash is not in
  Cash, and what it pays or takes in is not Grove's cash flow. The positions Grove's money funds
  there stay allocations, by look-through (`config/grove.yaml` holder overrides).
- What FalconX holds for Grove and is seen on-chain is in Other receivables at cost, not
  re-priced, until it comes back or is expensed (D-307; `grove-balance-2026.v1.json`, `desk`):
  2,254.27 at 31 Jan, 12,380.84 from February (the MON reward), 22,448.70 at 31 Oct (pool earnings
  swept) and 122,448.70 at 30 Nov 2026 (the 100,000 sent on 13 Nov to buy GROVE, in the cash flow's
  Purchases of investments).
- GROVE traded through Grove's own pool is equity, not income (D-305): Token buybacks has one
  child, Traded through Grove's own pool, net, the pool's USDC at month end less the 20,000 Grove
  put in (August 2026). Other assets keeps the pool's USDC; there is no cash flow row.

FalconX's six October payments are no longer Grove's expenses paid, so Expenses accrued, not yet
paid carries them (218,382.27) until Grove pays them.
