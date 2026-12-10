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
| Equity | Independent opening evidence or approved provisional opening inputs, then historical earnings/awards | No closing equity or assets-minus-liabilities plug |
| Grove/Spark special cases | Port documented SDE, issuer, self-curator, token and pass-through rules | Independent calculation with explicit missing inputs |
| Reference comparison | Local workbook or external generated benchmark supplied to the comparison command | Read only; never used by a publisher |

Remove the reference publication shortcut and generated production statement artifacts. Keep old immutable
DB publications readable. Run reporting-only jobs, compare every mapped cell,
and publish a discrepancy report that distinguishes missing sources from real
numeric differences. Unknown values must remain unknown.

## Opening evidence

Spark carries the approved December 2025 opening and the July 2026 cash-settled
award deduction as provisional inputs. Grove and Obex carry approved December
2025 retained earnings. These values cite the approval records and carry
`quality: estimate`. A later version will supersede them when the independent
replay is available. Replace the opening inputs only; continue using native
sources for current-year earnings and movements.

Grove's December 2025 award balance consists of contributor vesting. Calculate
it once from the service schedule, including service through the cutoff day.
Roll forward the separately sourced own-token incentives and reviewed July
listing awards from the expense lines already booked in income. Missing later
months and unreviewed cash/token splits leave the relevant award component
partial.

Spark's stock job requires the current approved policy. Grove, Obex and Skybase
balance-sheet reads skip newly generated months when opening earnings are
unavailable, retaining the last eligible revisions. Income and cash flow can
still publish. Existing Spark selections replay their exact stored policy,
including the earlier provisional and unmeasured variants.

## Reproduction status and source differences

The reference control used for the current comparison is commit
`0fa4450dfabfe816147c463e9105f7be079f7765`. Original monthly settlement
summaries are pinned separately to `soterlabs/settlement-reports` commit
`ebe6775a092f940d62052a127327b6c322ed6863`. Neither generated reference JSON
nor workbook cell values are publisher inputs.

The completed frozen previews through 8 December cover all twelve 2026 periods.
Comparisons of mapped income cells for Skybase, Keel, Osero and Obex match within
50 cents (216, 147, 72 and 261 controls respectively). These counts **do not**
claim complete statement parity: unmapped presentation rows and missing cash,
claim and opening-equity inputs are reported separately by the comparator.
New finalized-cache replay runs must be checked before declaring this draft
ready to replace existing API selections.

### Approved rollout

The [January–September review](https://github.com/soterlabs/settlement-cycle/pull/324#issuecomment-7597295086)
identified materially incomplete coverage in Grove income and balance sheet
and in the Obex and Osero balance sheets. Carry forward those four approved
statement revisions intact. The approved manifest records the held scopes.
The jobs still produce native candidates for review. A later data PR can
advance each held view after the named gaps are checked against source
evidence. Keeping whole views preserves the original rows, subtotal math,
accounting basis and cutoff together. Grove uses direct operating cash rows while its approved accrual income statement is held. The previous accrual bridge reversed in full, so this presentation preserves the event-derived cash totals.

For subsequent release staging, pass `--retain grove:income --retain
grove:balance-sheet --retain obex:balance-sheet --retain osero:balance-sheet`
until the data PR explicitly advances a held view.

| Review scope | Treatment in this release |
| --- | --- |
| A1–A3, A13 | Use verified MSC transfers in cash flow and Skybase's receivable roll-forward. Present prepaid operating expenses as assets. Classify Osero's reviewed July outflows. |
| A4, B13–B15 | Retain Osero's approved balance sheet pending the prelaunch external-cash, receivable, payable and expense-accrual replay. |
| A5, A11, B8 | Grove cash flow includes the three verified Q1 reimbursements. The native balance calculation uses the gross $25M allocation once its net payment and governance deductions tie out. The approved Grove balance sheet remains pinned while the earlier opening and other balance rows are reconciled. |
| A6–A7, B1–B3 | Retain Grove's approved income statement until the rewards, non-stable gains and fee-rebate treatments are reconciled. |
| A8–A10, A12 | Publish the verified cash classifications and preserve unresolved transfers. Compare the remaining allocation, financing and expense differences independently of the cash-gap total. |
| B4–B10 | Retain Grove's approved balance sheet pending independent reconstruction of receivables, payables, non-stable assets and remaining allocation positions. |
| B11–B12 | Retain Obex's approved balance sheet pending separate Sky receivable and payable evidence. |
| A14–A19, B16–B17 | Spark's differences were already on the dashboard. Review recognition and expense sources before changing its approved methodology. |

Grove's reporting-only port now also includes:

- Exact Aave scaled-unit accounting using the contract's floor/ceil rules and
  actual Pool Supply/Withdraw principal, rather than a one-wei tolerance.
- Chronicle backlog from historical farm balances and onchain SSR, assigned to
  earning months and included once in Distribution Rewards.
- Borrowing corrections reaggregated from retained native daily old/new charge
  journals; their remaining cash adjustment must match the original posted
  settlement instruction. Already refunded credits still belong to their
  original expense months.
- The negative June share withheld in addition to the full Sky charge, sourced
  from the original settlement post, as an additional unrefunded June cost.
- Token-launch penalties from original settlement instructions. The signed
  retrospective split is estimated: a loss-making correction can create a
  credit. The genesis withholding is settlement of prior expense, not a new
  April cash expense. Aggregate genesis cent-rounding still needs the opening
  schedule; no reference opening figure is used to absorb it.
- Galaxy CLO distributions and Warehouse interest from configured onchain
  payers. The reviewed reference treats these as received, replacing the older
  Warehouse coupon-accrual estimate. Report the Warehouse closing balance as
  funded principal from the reviewed schedule and funding transfers. An
  off-chain servicer statement would be needed to confirm carrying value.
  The principal relay is distinct from the interest payer. Match reviewed
  relay flows by transfer log, because the same relay can also receive
  non-principal payments. The November MSC #15 evidence identifies $33.25M
  of new funding and $5.25M of expense payments. The expense payments are
  classified in cash flow and do not increase funded principal or establish a
  new accrual expense.
- Robinhood vault shares and direct USDG holdings, both reporting-only. Direct
  USDG payer receipts replace the archive issuer-reward row; they are not
  additional income beside that row. USDG remains an allocation, not cash.
- Configured custom NFT managers are passed to both LP valuation and capital
  readers. A canonical Uniswap manager cannot stand in for Monad's deployed
  manager. Failed LP source reads remain missing, never empty capital/phantom yield.
- Centrifuge collection cash is matched to actual underlying transfers in the
  same transaction. Batched receipts from other venues and immediate
  redeployments are not netted into that collection. Actual share transfers
  reconcile the owned wallet inventory; asynchronous redemption requests prove
  custody exits separately from later collections. Rounded shares declared in
  a fulfilment event are retained as evidence, not used to invent a share
  adjustment. Existing issued/uncollected capital and ownership bridges remain
  necessary; this adapter alone does not establish full statement parity.
- November JAAA's two remints are a separately proved custody migration, not
  a rounded collection or token-award income. Reviewed request/issuance
  transaction identities contain no configured quantity. Actual V3 BalanceSheet
  `Issue` events must match the owned share mints; the onchain Spoke registry
  must identify that same token. The old manager's state must show the exact
  requested claim created, present before issuance, and fully released after
  the last issuance, with no overlapping subscription/cash claims. There must
  be no underlying cash in the issuance transactions. Missing legs, registry
  mismatches and partial MTD migrations remain unavailable. A live November
  replay gives 553,145.433986617458 of JAAA return with this proof; this is a
  source result, not a supplied amount or a November benchmark match.
- Synchronous Grove Morpho vaults E4/E5/E6/E25 opt into exact cash capital in
  reporting only. Gross mint/burn events must match underlying cash and pinned
  wallet inventories. The legacy Grove Maple E37 path now independently verifies
  actual deposit cash even though its queue still uses the older configuration
  format. Other queued withdrawal assumptions remain estimated. No canonical
  settlement venue flags are changed by either opt-in.
- Identified-source RLUSD receipts to the ALM are excluded from raw-token
  capital, so the stock/flow calculation recognizes them once as revenue.
  RLUSD remains an allocation, not measured cash. Independent May transfer reads
  reproduce 49,596; the payer registry supplies classification scope, not amounts.
  The counterparty is unidentified and the reference notes a possible
  conversion adjustment: recognition follows D-277 provisionally, at estimated
  quality. These are not confirmed issuer rewards. Matching future principal or
  cash consideration can change this treatment. No earning-rate formula or
  accrued issuer receivable is asserted.
- Grove's July Maple sale to Spark uses actual USDS consideration from the
  explicitly linked payment and share-delivery transactions, twelve blocks
  apart. It does not assume a redemption, match the nearest payment, or substitute
  event/day NAV for sale consideration. The same independently captured payment
  is investing cash proceeds, not another operating-income receipt.
- Unissued and cancelled Centrifuge subscription cash is a separate owned
  asset at cost, using the deployed manager's raw investment-state fields.
  Asset/share/manager identities and decimals are verified onchain. It is not
  included again in NAV yield or deducted as issued-share Sky exposure. The
  independent March JTRSY manager read supplies the missing 25m subscription
  asset; the fixed-SDE rule itself does not change. Missing deposit-cash reads
  remain unknown even if issued-share ownership is known to be zero.
- RLUSD acquisition/redemption results use actual owned USDC and RLUSD
  transfers. Atomic swaps require opposite cash/coin directions with the
  registered converter. Cross-transaction Ripple conversions reuse this repo's
  reviewed transaction groups, validating their identities and quantities
  against captured logs; no monthly profit input is used. Missing or unfinished
  groups are unavailable, including incomplete MTD cutoffs. The matched cash
  is investing flow, not a second operating receipt. All nine January–September
  RLUSD controls reproduce independently, including conversion costs.
- Grove's Curve AUSD/USDC pool uses actual underlying deposits and withdrawals
  alongside LP mints/burns and exact opening/closing LP inventories. Month-end
  NAV applied to a net share change misses yield when a position opens and
  closes within the same month. Swaps without an LP change are not LP capital;
  observed NG liquidity events must independently match the actual amounts,
  with checked ABI array bounds. Mixed-direction batches and direct share transfers remain
  unavailable pending explicit attribution. Only the cash-classified underlying
  legs enter investing cash flow; AUSD remains an allocation. Canonical MSC
  calculation and other pools keep their existing methods.

Keel's initial retained-equity measurement follows the reviewed commencement
policy once, at 28 February: independently measured cash less actual legacy
allocator debt. It is not a recurring assets-minus-liabilities plug. Confirmed
genesis receipts form capital; short-paid settlement claims remain receivable
until a write-off is supported. The actual July payment is one dollar below the
reference's instruction-based control, so the native receivable differs by that
dollar in July–September. Do not copy the instructed amount into the cash ledger.

Spark contributor compensation now derives from award 1 on the actual
contributor DssVest, `0x6bad07722818ceff1deacc33280dbbfda4939a09`, including its
beneficiary, token, amount and service timestamps. The grant-price proxy is
recomputed from original Binance launch-minute quote/base volumes, with explicit
six-decimal policy. No monthly expense schedule is supplied as an input. All
nine available January–September compensation controls independently match.
Claims are equity/custody movements, not a second compensation expense. The
earlier flat-month input remains archived solely for immutable old selections.

Direct Warehouse receipt probes independently reproduce July–November:
0.25, 474,488.89, 1,658,948.54, 1,894,876.53 and 2,130,725.58. These are observed receipts,
not asserted accruals. The USDG source independently reproduces August's
30,355.272510 in reward receipts. Such validation results belong in this note,
not in production amount constants.

The full native preview at `e05d031` produced all twelve 2026 periods through
8 December for each entity prime. The external controls at `0fa4450` cover
January–September. Offline comparison across all three statements, at a
USD 0.50 tolerance, gave:

| Prime | Matching cells | Different | Missing input | Unmapped reference cells |
|---|---:|---:|---:|---:|
| Grove | 738 | 37 | 233 | 720 |
| Skybase | 287 | 2 | 143 | 467 |
| Keel | 296 | 12 | 3 | 433 |
| Osero | 97 | 0 | 61 | 197 |
| Obex | 389 | 3 | 85 | 450 |

These are coverage counts, including derived totals, not accuracy scores or
full-statement parity. Every mapped income cell matched for Skybase, Keel,
Osero and Obex; unmapped rows still need review. The later exact Curve adapter
independently reproduced all nine Grove Curve controls and generated all twelve
monthly proof outputs; it is not included in the earlier full-preview counts.
Keel's dollar short payment remains visible. Skybase's February accrued-expense
difference is USD 0.781012; Obex's June operating-cash difference is USD 1.31.
Neither is erased by substituting a reference amount. None of these previews
selected new statements for the live API.

Remaining work before complete replacement includes independent opening equity,
complete gross settlement/other-claim roll-forwards, Grove partner-token
inventory/valuation and pass-throughs, and matching actual cash consideration
for issuer-coin conversions. The original authored expense inputs also differ
from the latest external control by about one dollar in Grove's January and
February operating-cost totals; do not silently adjust the input to force a
match. Missing historical sources remain unavailable rather than becoming zero.

Headline agreement alone is insufficient. The comparison command now also maps
Grove's generated control venue IDs to native leaves and stocks, keeping pool
captions with identical names distinct. Whole Aave venue controls include the
separately exposed external rewards; the raw AUSD control includes Agora rewards.
Those combinations exist only in the offline comparator and never alter API
rows or totals. More detailed coverage exposes additional differences rather
than hiding them behind unmapped rows. In particular, verify AUSD/USDG
conversion/mint consideration and queued redemption timing before claiming
parity. The fixed-SDE policy is not silently overridden to hit a target.
January JAAA's independently captured gross return and the D-276 contractual
daily-wallet split reproduce the posted settlement. The pending-inclusive daily
series remains in evidence for asset valuation; it must not replace the original
MSC wallet denominator for this income allocation. No venue profit is read as a
yield fallback. Newly observed share returns must be supported by collection or
migration evidence; the November JAAA proof is a scoped exception, not permission
to classify arbitrary token mints as principal or to infer migration from a
matching quantity alone.

## Replay and compare

Run jobs from a frozen commit worktree, using an empty output directory per run.
The CLI requires durable database inputs by default and establishes the shared
finalized input policy both in the invoking thread and inside venue workers.
A fatal cache/finality failure cannot be swallowed into a valid zero. Provider
error strings and credential-bearing configuration must not enter the output.

```sh
PYTHONPATH=src python -m settle.revenue.entity.job \
  --prime grove --from 2026-01-01 --to 2026-12-08 \
  --env-file /path/to/private.env --dry-run \
  --output-dir /tmp/native-preview-unique/grove

PYTHONPATH=src:scripts python scripts/compare_native_accounting_json.py \
  --prime grove --reference-json /path/to/external-control.json \
  --source-commit 0fa4450dfabfe816147c463e9105f7be079f7765 \
  --native-dir /tmp/native-preview-unique/grove \
  --output /tmp/native-comparison.json
```

Advance the cutoff only to a completed UTC date. The comparison command is
read-only, and the reference file stays outside this repository. A successful
preview may write normalized source caches but does **not** publish new statement
revisions or change the dashboard. Publication and API verification remain
separate from comparing a local result.
