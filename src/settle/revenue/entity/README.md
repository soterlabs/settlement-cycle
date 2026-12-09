# Prime entity reporting

## Native calculations and external controls

Every new publication uses native chain/normalized position inputs and original
settlement and expense records. Generated accounting-reference statements are
not production inputs. See [the port requirements](../NATIVE_ACCOUNTING_PORT.md).
Historical imported database revisions remain immutable and readable, but new
jobs cannot create more of them. Missing evidence remains missing.

Run the entity job with `--dry-run --output-dir PATH` first, then compare those
outputs using `scripts/check_accounting_reference_workbook.py --prime PRIME
--native-dir PATH --workbook PATH`. The comparison reports missing sources and
unmapped rows as well as numerical differences; it never fills a statement.
For a newer external generated control, use
`scripts/compare_native_accounting_json.py --prime PRIME --reference-json PATH
--source-commit FULL_SHA --native-dir PATH --output PATH`. This offline command
evaluates only the benchmark's sum/signed-reference formulas. It does not import
the reference repository or make benchmark cells available to a publisher.
Keep the source commit/hash with the comparison: the supplied workbook and a
later reference build can embody different policies and expense versions.

Authored `prime_expenses.xlsx` inputs are retained as provisional source records,
not replaced by aggregate expense cells copied from the accounting statements.
Skybase's direct DR allocation uses original referral-code payout records and
the actual Ethereum receipt. The source-weighted split is estimated.
Skybase's campaign spending includes all reviewed dollar cash tokens (USDS,
USDT and USDC), net of campaign returns and documented Sky reimbursement. A
token swap is not campaign expense; only the campaign-facing transfer is.

## Reading

The existing `/v3/reporting/statements`, `/cash-flow` and `/balance-sheet`
endpoints accept `prime=grove&year=2026`. Each latest response selects published
month ends and the latest MTD observation, with the same bounded refresh as the
other reporting views. `cutoff` selects completed UTC days; `revision` pins a
report selection including absent months. A selection cannot be reused for a
different prime, year or statement kind. A read does not run provider calls.

`entity_reporting: true` and `grove-entity.events.v1` identify this separate
contract. The signed row components, report hash, immutable month revisions and
source manifest can be independently validated. Income totals use the latest
closed month covered by the approved expense snapshot; later MTD/month cells
remain visible. Cash flows use actual event dates. Stocks use Latest, never a
sum of closing balances. Existing pre-onboarding income selections remain
available through their original policy.

Cash evidence endpoints accept the selected month revision:

- `/v3/reporting/cash-flow/events?prime=grove&month=2026-10&revision=...`
- `/v3/reporting/cash-flow/balances?prime=grove&month=2026-10&revision=...`

## Inputs and agreed boundaries

`grove.json` names the legacy ALM, SubProxy, Diamond PAU and configured alternate
holder, the reviewed Foundation, DevCo, reimbursement, contributor and genesis
wallets, plus Base, Avalanche, Plume and Monad ALMs. Token roles are explicit:
configured USDS, USDC, DAI and USDT are cash; earning AUSD/PYUSD/RLUSD/USDG and
receipt tokens are allocations. A token's symbol alone does not establish cash.
Cash-position aliases are excluded from allocation assets. Yield-bearing cash
equivalents are valued by pinned `asset()` and `convertToAssets` reads. Their
yield remains revenue, while their stock appears only in cash. Captured issuer
allocation-token transfers remain evidence but never enter cash totals.
Relay E36 and the
synthetic issuer-reward E38 do not create an additional closing asset.

The income source preserves the already reviewed RWA, offchain and archive
policies, including their missing months and reference-only scenarios. The
Grove expense snapshot is the existing approved dashboard import, moved into a
shared API source; calculations use disjoint leaves, not cached parent totals.
All workbook expenses remain estimates. An incomplete current month is not
filled with its full-month expense budget. The dashboard must not apply its
older expense overlay to these API-owned amounts again.

Cash classification uses:

- Direct transfers within the controlled-wallet set: internal.
- Authenticated converter/PSM cash legs: internal only when both signs and
  exact same-transaction cash conservation are observed. Fees/unmatched legs
  remain unresolved.
- USDS to/from documented Grove allocator buffers: financing, not revenue.
- Underlying supplied to configured vaults: invested capital.
- Vault withdrawals: principal and interest only when lifetime owned-share
  cost basis reconciles to independent closing share balances and an exact
  semantic withdrawal matches a unique actual cash transfer. The cash payer
  can be an adapter; identity/asset/receiver/amount must still agree. No spot
  price is substituted for missing acquisition history.
- Configured yield-only cash-distribution payers: operating receipts. Loan
  principal counterparties are separate from these payers.
- Retained settlement payments: exact transaction, log, token, receiver and
  amount matches. Unseen payments remain unresolved rather than inheriting a
  classification from an unrelated payment by the same sender.

Accrued income/funding and booked expenses are reversed in the indirect cash
bridge before the corresponding observed cash receipts/payments are added.
Principal never becomes income. Unmatched flows remain outside classified
statement totals and contribute to the independently measured gap; the gap is
not used as an operating expense or balancing plug.

## Known source limitations

This is operational management reporting, not a certified consolidated entity
balance sheet. Native/noncash treasury token inventory, Robinhood allocation
coverage, transit balances, initial equity and expense opening payables remain
explicit. The Plume USDC registry is configured; provider failures remain
missing evidence. SDE assets with unresolved closing ownership remain unavailable;
the actual gross Vat debt is independently read without guessing an offset.
Historical NFT inventories require separate evidence where no retained position
publication exists. Offchain schedules must actually cover the closing date;
an October 25 schedule does not certify October 31.

Grove's supplied archive is historical evidence, not a live feed. Update the
curated monthly schedule imports when new statements arrive. Do not extrapolate
coupons, fees, reward periods or GRV compensation without supported terms.
Separate fees and GRV grant/service valuation remain unknown unless supplied.

Missing is TBD, supported zero is zero, inactive is N/A and future is not an
actual. A zero cash gap establishes net agreement within the selected evidence,
not complete ownership/classification or the absence of offsetting errors.

## Publication and operations

Prepare an inspectable preview without publishing entity results:

```sh
python -m settle.revenue.entity.job --prime grove \
  --from 2026-10-01 --to 2026-10-31 --dry-run --output-dir /private/preview
```

After the backend PR is merged and deployed, use the same command without
`--dry-run` against production DATABASE_URL for all eligible 2026 months and
the latest completed day. `--env-file` can load existing private provider
configuration; never print its contents or put credentials into artifacts.

`reporting_entity_months` stores the full source-backed bundle, its hashes and
code/configuration revisions. Publishing identical inputs/code is idempotent;
corrections append revisions. `reporting_entity_attempts` records progress and
failures. Transfer and allocation-history captures reuse the durable PostgreSQL
cache; source failures do not invent zero balances. Jobs have separate per-prime
advisory locks and a six-hour hard deadline. They process latest MTD first,
then cached month ends, so newly supplied historical inputs can fill old TBDs.

The Railway service `settle-reporting-grove` is declared hourly at :25 UTC.
Deploying code alone does not create/configure that service: apply a reviewed
infrastructure plan or configure the exact service and provider references.
Never delete unrelated resources when applying a plan. Check actual retained
cutoffs, attempt outcomes and source gaps; a scheduled or partial job is not
proof of complete financial coverage. Current and historical imports publish to
the API's durable database, not an ephemeral local database.

Validation covers immutable PostgreSQL publication/HTTP replay, per-prime
isolation, source/amount/subtotal tampering, conversion conservation, financing
versus income, missing versus zero/N/A, source period selection and unchanged
Spark policies. The dashboard must validate this policy separately rather than
relax its historical Spark validators.

## Reviewed genesis receipt

The April 13, 2026 receipt of 20,797,477 USDS is explicitly classified as a
capital contribution after matching its successful transfer log, block hash,
recipient, amount and execution date against the retained chain receipt. It is
financing cash flow. Contributed capital includes this supported cash component
from April onward, marked partial: the opening balance and treatment of earlier
advances, expense deductions and the launch penalty still require a complete
opening-equity schedule. The published forum arithmetic initially had a 200 USDS
typo; the retained transfer controls the amount. This receipt is not revenue.

Grove fee-proof queries are restricted to its verified cash vaults within the
existing authenticated MetaMorpho registry. Unrelated vault histories are not
loaded. An unrecognized fee-share mint still blocks its capital-basis proof;
the narrower query does not turn an unknown mint into a cash subscription.

## Skybase

Skybase is demand-side only: no allocator debt or allocation venue placeholders.
Its approved January–September statements and current earned-month GAR/DR timing
exceptions are described above. Later periods use retained observations and
explicit source gaps, never carried-forward reference revenue.

The current cash cluster comprises SubProxy, Foundation, DevCo and the Demand
Subsidies Multisig. The 10m SubProxy + 5m DSM genesis receipts are capital, not
income. The DSM's incentive spending and Pendle holdings/gains belong within
that perimeter. Source estimates remain estimates. Legacy Sky-funded teams and
SFF-paid marketing are excluded from Skybase's operating expenses under the
approved reference; prior onboarding assumptions do not override it.

Direct GAR remains earned-month even though payments now bypass MSC. The March
DR true-up follows its sourced earning-month split, with pre-2026 earnings in
opening balances. Actual payments retain their transfer dates in cash flow.
Stablecoin incentive expenses currently remain the explicitly disclosed
receipt-basis exception awaiting campaign/service-period evidence; never relabel
cash payments as accrued expenses. Internal grants and conserved PSM conversions
are internal movements. Unknown remittances remain unclassified.

The hourly :30 publisher retains all 2026 periods and current MTD. Historical
source selections and expense-source revisions stay readable. The source
manifest distinguishes approved historical snapshots from event-backed periods.

## Keel: approved perimeter, start and treasury runoff

The approved reference starts income/cash-flow reporting in March 2026, with a
February 28 opening balance sheet. Unposted/unpaid January–February report figures
are not revenue; those income months are N/A. All 656 numeric workbook controls
match exactly. The opening 2.51, 10m genesis capital and later receivables/equity
come from the approved artifact, not balancing plugs.

The perimeter is the SubProxy and ALM only. Sky funded the operating teams without
charging Keel (D-099/D-101), so Foundation/DevCo payments are excluded from Keel
expenses and cash. Pioneer and its Solana partner payments are excluded under
D-269, an explicitly open source decision. They are not controlled cash accounts
with missing Solana coverage. The complete configured Ethereum scope replaces
old provisional company-wallet/processor assumptions. Existing source selections
and expense-snapshot revisions remain readable.

Wind-down on June 19 does not erase treasury AR, subsequent receipts or cash.
July's DR runoff remains; August/September's 0.23/-0.19 are published whole-USDS
rounding differences. Later published corrections below 1 USD are retained as
estimated rounding; a new material DR amount still fails the retired-eligibility
check. Cash uses actual spell dates. July's -1 cash gap and the -1 balance-sheet
gap from July remain visible, as in the source.

After September, the hourly :40 publisher continues event-backed treasury and
published entitlement observations; it does not extrapolate reference values.
Zero sUSDS/sUSDC holdings are checked; a future nonzero share balance/flow requires
underlying valuation before publication, never one-dollar share pricing.
The dashboard retains its shared 2026 layouts, typography and estimate markers.

## Osero: approved opening and allocation revenue

The approved `accounting-reference` artifact covers July–September 2026 with a
June 30 opening balance sheet. Earlier costs and receipts enter the opening
balances; January–June income/cash-flow periods are N/A, not zero revenue.
The workbook checker reconciles all 324 numeric cells. Historical publications
retain their selections; new publications use the approved artifact.

The 1.095m Stablewatch/SFF receipts are grants/contributed capital, not services
revenue. Sky capital includes the Foundation's 500,001 USDS (including its test),
the SubProxy's 10m and these grants. Plasma's confirmed 2.5m USDT SAFT capital
also includes its test transfer. Together these total 14,095,001 by September.
Unconfirmed early fundraising remains in the approved opening retained earnings,
not confirmed contributed capital. The returnable 8m XPL is not proprietary
revenue/equity. Exact receipts retain successful transaction/log evidence.

USDS/USDC/DAI/USDT in the Foundation, DevCo, SubProxy and ALM perimeter are cash;
SparkLend and Gauntlet shares are allocation assets. Raw ALM USDS is not a second
allocation. Debt remains gross Vat Art×rate. Principal/redemptions never become
income: September SparkLend revenue is 72,864.63, not the position's NAV.
The approved September reconciliation gap of 3,959.60 remains visible; it is not
plugged into income or equity.

After September, existing event-backed collectors continue independently of the
reference. Ethereum Gauntlet O3 starts October 12 and Base Gauntlet O4 November
27; neither creates earlier balances or income. The Base ALM and USDC are in
the reporting perimeter and the publisher has BASE_RPC. Unknown later expenses,
valuation and classification remain missing/estimated rather than extrapolated.
The hourly :50 publisher refreshes all 2026 periods. Shared statement layout,
whole-dollar formatting and estimate markers apply unchanged.

## Obex: allocation-system statements

The approved D-267 perimeter includes only the SubProxy and ALM on Ethereum.
Foundation Rubicon and DevCo Treadstone are deliberately excluded known gaps;
zero operating-company expenses mean out of scope, not free company operations.
The 22-row expense input encodes that scope consistently for later periods.
The approved November 2025–September 2026 source supplies all three statements;
2026 cached workbook controls compare 846 numeric cells (maximum cached rounding
variance 0.05 USD). Original source precision and small genuine gaps are retained.
The offline frame can also reproduce the source's 2025 months.

Maple syrupUSDC V1 is an allocation: only yield enters income. Its historical
and later API metric is `investment.maple_syrup_usdc`; a single venue asset row
retains principal on the balance sheet. Later native yield/funding reuse retained
reporting inputs, demand uses published settlement summaries where available,
and absent amounts remain missing. No GAR row is introduced for Obex.
The independently verified 21m genesis cash transfer is capital, not revenue;
pre-2026 retained earnings come from the approved December opening source.

Cash includes par stablecoins and savings cash equivalents at underlying value.
Live capture explicitly checks sUSDS/sUSDC holdings and transfers. Zero balances
prove absence; a future nonzero share balance/flow blocks live publication until
its underlying-value evidence is implemented. Share units must never be treated
as dollars. Approved historical snapshots already carry the correct valuation.
Unknown receipts and asynchronous redemption splits remain visible gaps.

The independent hourly :55 `settle-reporting-obex` service publishes all 2026
month ends/current MTD, independently of MSC. API-owned layout and shared UI
components give Obex the same income, cash-flow, balance-sheet and reconciliation
tabs and formatting as other primes.

Grove's completed months through September 2026 now use the explicitly pinned
`0fa4450` full-entity reference (`reference_data/grove-0fa4450.json`). It includes
operating-wallet pass-throughs, accrued expenses, JAAA's daily settlement split,
conversion returns and the June duplicate-charge correction. Publish with the
existing entity job; later months continue to use native captures and disclose
their narrower scope. Do not copy September amounts into later periods.
