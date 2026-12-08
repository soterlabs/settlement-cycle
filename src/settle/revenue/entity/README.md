# Entity reporting: Grove and Skybase

## Approved accounting-reference publications

Skybase's completed January–September 2026 statements use the approved workbook
`input/Prime Financial Reporting Standard - Framework Proposal.xlsx` and
`soterlabs/accounting-reference` commit
`6f937d8fb343de3b0f2a91d00c6f7c8af0d4ebb7`. The original generated JSON is retained
under `reference_data/`, hashed in the per-prime configuration. The workbook hash
and checked-cell counts are retained alongside it; reproduce the comparison with
`scripts/check_accounting_reference_workbook.py --prime skybase --workbook PATH`.
It checks all three tabs without executing workbook formulas or macros.

The reference corrects historical demand true-ups, excludes Sky-funded costs,
includes the Demand Subsidies Multisig's incentive spending and Pendle holdings,
and supplies inception-based receivables, payables and equity. The same cluster
adds the DSM wallet to later chain captures, and the separately verified 5m USDS
genesis mint brings supported contributed capital to 15m (not another revenue
entry). Later balance sheets use the sourced 2025 opening retained earnings.
Formula totals are
recomputed from the reference's published inputs; source estimate flags and
non-zero reconciliation gaps are retained. The API remains 2026-only; the same
offline `reference.frame` function can reproduce the artifact's 2025 months.

One newer user decision overrides the source: direct GAR belongs to its earned
month. `gar_recognition: earned` explicitly applies this to income, the cash-flow
receivable adjustment, and receivables/retained earnings together. Actual cash and
both reconciliation gaps are unchanged. The source's older D-150 receipt-month
rule is not silently reinstated. Historical GAR true-up corrections in the
reference change January–May; with this exception, January–October GAR is
1,601,807.90 USDS (the earlier snapshot's 1,651,298.14 is superseded).

Skybase's newer accrual-only income instruction also overrides D-150 for the
1,680,846.40 direct DR payment of March 4. The pinned source's monthly earned
split moves 215,996.55 to January 2026 and 1,464,849.85 to pre-2026 opening
receivables/retained earnings; it removes the receipt from March revenue.
The monthly split remains estimated. Cash receipts, net cash flow and both gaps
are unchanged; balance sheet receivables clear on receipt. Stablecoin incentive
expense periods remain a disclosed receipt-basis gap pending campaign dates:
never change the metadata alone to claim these are accrued expenses.

The publisher never extrapolates the reference beyond September or into MTD.
October onward retain the existing observed publications and explicit gaps.
Raw chain evidence is not fabricated for imported historical figures: their
source manifest names the pinned artifact, and event/balance-evidence requests
return an explicit reference-backed response instead of claiming no transfers.
Old immutable report selections and expense-source revisions remain readable.
The dashboard uses the API-owned row hierarchy with its existing typography,
category rows, two-level expenses and estimate markers; no source colours or
2025 columns are imported into the UI.

This publisher adds frozen Grove income, approved provisional expenses, cash
flow, closing assets/debt and cash reconciliation. It never writes MSC results
or invokes monthly settlement calculation. Spark keeps its existing policies.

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
holder, plus Base, Avalanche, Plume and Monad ALMs. Token roles are explicit:
configured USDS, USDC, DAI and USDT are cash; earning AUSD/PYUSD/RLUSD/USDG and
receipt tokens are allocations. A token's symbol alone does not establish cash.
Cash-position aliases are excluded from allocation assets. Relay E36 and the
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
balance sheet. Unknown Foundation/DevCo wallets, native/noncash treasury token
inventory, transit balances, initial equity and expense opening payables remain
explicit. The Plume cash-token registry is not established by the current
configuration. SDE assets with unresolved closing ownership remain unavailable;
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

Skybase uses `skybase-entity.events.v1` and `business_model: demand_only` through
the same three annual endpoints, expenses endpoint and retained evidence reads.
Its root configuration has no allocator ilk or allocation venues; incompatible
future configuration fails rather than suppressing real allocation revenue.
The income statement contains AR, DR and historically eligible GAR, expenses
and net income. GAR was included in MSC January–July 2026. From August it
continues as a separate Core Council Buffer → Skybase SubProxy payment; the MSC
cutoff is not an entitlement cutoff. Do not remove the MSC cutoff from
`config/skybase.yaml`, because historical MSC calculations must stay unchanged.

`direct_gar` supplies the reporting-only rule: 1% of the same earned month's
positive consolidated Sky net revenue (zero when negative). Monthly
`settlements/sky_total/YYYY-MM/summary.md` files supply the source, with their
byte hashes retained in each publication. Include new monthly summaries in the
deployment; the hourly publisher picks them up without more receipt mappings.
Full-month sources cannot supply MTD GAR, and missing summaries remain TBD.
Income is rounded to cents consistently with January–July; the matching cash
payments are rounded to whole USDS. Never replace accrued GAR with cash amounts.

Verified direct receipts are August GAR paid September 18 (157,453 USDS),
September GAR paid October 14 (146,359), and October GAR paid December 3
(186,004). Future receipts require the exact Ethereum USDS token, Core Council
payer and SubProxy recipient, and a unique whole-token amount match against a
completed service month. Ambiguous/unmatched transfers stay unclassified unless
separately reviewed. Cash belongs to its actual receipt month, with the matched
`earned_period` retained as evidence; it never creates another income entry.
August–October cash payments total 489,816, with a 0.55 rounding difference
versus their accruals. January–July now use the approved accounting reference
true-up ledger described above, rather than the older uncorrected summaries.

`skybase-monthly-income-2026.v1.json` retains exact January–October published
settlement summary bytes, Git commit/blob and SHA256 hashes. Only Skybase is
overlaid; other primes and historical source selections are unchanged. Preserve
monthly demand totals and their cent-rounding bridge. Later AR uses retained
financial observations; missing later DR/expenses remain missing. Import a new
versioned monthly snapshot when additional approved summaries arrive.

The provisional workbook import includes only rows 6–27, Jan–Dec 2026. Staff
functions are retained; memo cash flows, legacy teams paid by Sky and the
historical DR true-up are not added as expense. SFF-paid marketing stays in the
provided expense schedule and does not create another onchain payment.

The cash perimeter includes SubProxy `0x08978e3700859e476201c1d7438b3427e3c81140`,
Foundation `0x58b945c8ce34bd8cea3fc0437626f9f87d58a621` and DevCo
`0x32675687746bcea0f0e37106f1bd8048bdc2f916`, supported by the supplied workbook
Sources and matched transfers. USDS/USDC/DAI/USDT are cash. Independently checked
SubProxy/Foundation sUSDS opening/closing shares and all 2026 transfers through
December 4 were zero. There is no invented allocation revenue or balance.
The February 2 10m USDS initial treasury contribution has an exact retained
receipt; it is financing and supported partial capital, never revenue.

The March 1,680,846.40 USDS DR true-up is an operating receipt covering September
2024–January 2026. It is not extra March income on top of service-period summary
revenue. Opening receivables/equity still need a full schedule. Internal grants
and authenticated PSM conversions are internal. Positive operating-wallet
remittances identified by the supplied audit are provisional operating cash,
only through its November 2 coverage. Zero-value transfer spam does not create
a counterparty classification. Later/unidentified flows remain unclassified.
Fiat/exchange balances, native gas and complete payables remain missing.

`settle-reporting-skybase` runs hourly at :30. All entity jobs retain their 2026
end-date after year rollover, and an occupied per-prime publication lock is an
explicit successful skip rather than a failed publication. Backend and frontend
must be deployed before publishing a full new prime's annual source selection.

## Keel wind-down and treasury runoff

`keel-entity.events.v1` uses the same API-owned statements and expenses. Exact
January–October published summaries provide AR/DR. Keel has no allocator ilk or
venue business. The supplied handover record ends operating programmes on June
19, with the last Elodin payment July 2; published July DR is preserved as runoff.
DR is N/A from August, while supported ongoing SubProxy AR and residual balances
remain visible. Cessation is not evidence that treasury assets disappeared.

The Ethereum scope names the configured SubProxy plus the Matariki transition,
Matariki operating and Elodin wallets, resolving supplied Source labels against
positive Core Council Buffer transfers. The Sky-owned Pioneer pool is excluded.
Its abbreviated Solana references cannot establish a full wallet/token registry:
cash totals remain partial with `solana` in missing coverage. Native, fiat and
exchange assets, opening receivables/equity and residual payables remain missing.

The exact March 30 10m USDS receipt is financing/partial capital. Exact later Sky
payments and operating funding are cash receipts, never extra income on top of
service-period revenue. Payroll processors are provisional cash expenses within
the supplied audit coverage; unexplained transfers remain unclassified.

Workbook rows 6–27 retain aggregate compensation even where the staff split is
unsupplied. Parent and child amounts never both feed totals. Supplied August–
October runoff zeros stay provisional; November/December blanks stay unknown.
`settle-reporting-keel` runs hourly at :40, refreshing all 2026 closed months and
current MTD without running MSC calculations.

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
