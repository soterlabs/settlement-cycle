# Prime entity reporting

## Native calculations and external controls

Every new publication uses native chain/normalized position inputs and original
settlement and expense records. Generated accounting-reference statements are
not production inputs. See [the port requirements](../NATIVE_ACCOUNTING_PORT.md).
Historical imported database revisions remain immutable and readable, but new
jobs cannot create more of them. Missing evidence remains missing.

Entity jobs also retain a monthly transaction-discovery report, independently
of financial recognition. See [the scanner guide](TRANSACTION_SCANNERS.md) for
standalone historical scans, durable evidence, pattern review and limitations.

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

Demand-side only means no allocator business/debt; it does not exclude its own
Pendle treasury investment. The reviewed cash perimeter includes SubProxy,
Foundation, DevCo and Demand Subsidies Multisig. Original transaction evidence
establishes genesis contributions; transfers inside this perimeter are internal.

GAR and DR belong to earning periods. Original settlement tables supply posted
entitlements and dated corrections; original referral payout records and actual
receipts supply the March catch-up. Pre-2026 earnings form an independently
calculated opening receivable/retained balance. Pendle LP/YT inventory must bridge
exactly; acquisitions and redemptions both require actual cash consideration.

DSM campaign payments in reviewed USDS/USDT/USDC, net of documented returns and
Sky reimbursement, are the disclosed receipt-basis incentive-expense exception.
Sky-funded teams and SFF-paid marketing remain outside this expense perimeter.
Receivables and expense payables use independent earned/paid roll-forwards, never
cash residuals. Unknown payments remain unresolved rather than becoming zero.

## Keel

Income and cash-flow reporting start March 2026; the independent opening balance
sheet is February 28. January/February income periods are N/A. Treasury agent-rate
runoff continues after wind-down, while DR eligibility follows its explicit
retirement date. Whole-USDS settlement rounding can remain after retirement;
new material DR must not be hidden as rounding.

Only SubProxy and ALM are controlled cash. Sky-funded Foundation/DevCo costs and
the open Pioneer/Solana scope are excluded under the reviewed business policy.
Original settlement posts and Reconciliations I/II are parsed into earning
months. Opening retained equity still requires primary historical evidence; a
reference's opening cash or balancing amount cannot supply it.

## Osero

Income/cash activity starts July 2026; June 30 is the opening balance sheet.
Earlier periods are N/A. Prelaunch operating costs are reconstructed from the
authored expense records (December 2025 and January–June 2026), not a closing
retained-earnings cell. Capital receipts require successful matching transfer
proofs. Unconfirmed fundraising and returnable XPL are not confirmed capital.

Stablewatch/SFF and confirmed Plasma funding are grants/capital, not services
revenue. Underlying cash and SparkLend/Gauntlet allocation shares are distinct.
O3/O4 activation dates apply; no earlier balances or yield are fabricated.
Opening payables, Sky claims and other incomplete stocks remain source gaps.

## Obex

The approved D-267 allocation-system perimeter includes only SubProxy and ALM;
Foundation Rubicon/DevCo Treadstone operating costs are explicitly outside it.
Its single Maple venue's income excludes principal. Direct deposit capital uses
actual underlying cash, matched to Deposit events and gross owned share mints;
its queue/refund/redemption cash keeps the verified async custody bridge.
A day-end share-price estimate must not replace a proved deposit amount.

Original settlement entitlements and dated corrections supply the agent rate;
no DR programme is invented from residual rounding. The independently proved
genesis transfer is capital. Opening earnings require their own historical
roll-forward. sUSDS/sUSDC holdings and transfers use pinned underlying valuation,
never share units at par. Unknown receipt purposes remain unknown.

## Grove extensions and remaining work

Native captures include reviewed operating wallets, Plume USDC and cash-equivalent
savings shares. E18's sUSDS yield remains income, while its stock is cash only.
E39 is a reporting-only extension for the Grove Robinhood ALM's own USDG vault
shares. Its owner, underlying and decimals are checked independently; it does
not change canonical MSC venues or book Spark's holdings as Grove assets.

The contributor GROVE service expense is calculated from explicit estimated
grant terms, not copied monthly amounts. The inferred four-year schedule is
unconfirmed and remains estimated. Its noncash cost is added back once; the
cash-flow expense reversal excludes that same amount. Token-award equity stays
partial while other award history is missing.

Grove still needs full inception equity, complete Sky claim corrections,
Chronicle earning-month accruals, treasury/pass-through classifications,
non-venue holdings and archive/issuer reward coverage. The offline comparison
must report these as differences or missing inputs. No generated reference
statement is an input for any month. Historical imported database selections
remain readable; new jobs always use native sources.
