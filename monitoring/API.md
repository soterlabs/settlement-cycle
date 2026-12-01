# Monitoring API and evidence producers

`GET /v1/monitoring/{prime}/at/{YYYY-MM-DD}?section=transfers|cash|bookings|positions|funding`

All six configured Primes are accepted. Optional `revision` pins an immutable
publication; `offset` and `limit` paginate rows (maximum 1,000). `count`,
`next_offset`, whole-section `status`, coverage, pins, hashes and latest attempt
are returned with every page. HTTP 404 means no publication; 503 means storage
failure. Requests never call blockchain providers. No data backfill is implied
by installing the API.

The five sections implement transfer coverage, stablecoin cash roll-forward,
booking amount/identity controls, investment roll-forwards and funding-cost
reconciliation. Status is `pass`, `exception`, `unavailable` or `not_applicable`.
Exceptions can coexist with incomplete coverage; always inspect `complete`.
An empty configured ALM perimeter makes only checks 1–3 not applicable. It never
substitutes treasury wallets or implies no investments/funding.

## Daily collection and backfill

The existing daily revenue worker invokes monitoring for yesterday, including
when revenue publication fails. Monitoring errors do not modify settlement data.
A separate command runs the same job, with a per-Prime database lock:

```sh
python -m settle.monitoring.worker --from 2026-11-01 --to 2026-11-30
python -m settle.monitoring.worker --prime grove
```

Requires the same DATABASE_URL, indexer and archive RPC credentials as the
revenue worker. Complete raw captures are reused; `--refresh-capture` explicitly
recaptures them. New accounting evidence produces a new result revision.
Failed attempts remain visible. Review new exceptions and unavailable checks;
a successful data job does not mean every accounting check passed.

## Accounting evidence contract

The collector independently scans all ERC20/ERC721 Transfer logs touching ALMs
and checks configured non-rebasing stablecoin balances at pinned UTC boundaries.
Native gas transfers and ERC1155 movements are outside this first collector’s
scope. Discovery of those positions requires an additional collector. Cached
revenue views are exposed as source context, **not** as proof of reconciliation.

Existing revenue results do not contain a complete all-Prime booking ledger,
independent position roll-forwards or daily allocation financing. Producers must
supply those witnesses before the corresponding checks can pass. Until then,
unknown bookings are exceptions and missing financial witnesses are unavailable.
The API supports every Prime without fabricating these missing inputs.

Import an explicit producer packet, then re-evaluate the saved capture:

```sh
python -m settle.monitoring.worker --import-evidence packet.json
```

Common fields: `prime`, `cutoff`, `capture_hash`, `source_revision`,
`policy_version`. Bind `capture_hash` to the API observation set. Each packet is
a full replacement for that day's accounting evidence, not an incremental patch.
All amounts are decimal strings; raw-token amounts are nonnegative integers.

| Array | Required fields |
|---|---|
| `bookings` | `event_id`, `booking_id`, `amount_raw`, `category`, `is_income`, `reason`. Categories: income, principal, internal, debt, expense, excluded, unclassified. Event IDs include chain, transaction, log and wallet; internal transfers have a witness for each monitored side. |
| `idle_balances` | `identity` (`chain:wallet:token`), `amount_raw` used by accounting at this closing pin. |
| `positions` | `id`, `opening_usd`, `deposits_usd`, `withdrawals_usd`, `retained_income_usd`, `valuation_change_usd`, `closing_usd`, `tolerance_usd`, `independent_source`, `accounting_source`. Income paid out is excluded from retained income. |
| `funding` | `id`, `total_funding_cost_usd`, `allocations` (`venue_id`, `cost_usd`), signed `adjustments` (`reason`, `amount_usd`), `tolerance_usd`, `independent_source`, `accounting_source`. Total excludes investment income belonging to Sky. |

Use `bookings_complete`, `positions_complete`, `funding_complete` only when the
producer covers the entire declared scope. Independent and accounting sources
must differ; do not certify a position using income defined as the same residual.
No externally supplied token labels or counterparty matches create bookings.

This PR provides the collector, evidence ingestion and check engines. Automated
adapters from existing booking/financial producers remain required for complete
checks 1–5; backfilling observations alone cannot make them pass.

For complete financial scopes, supply `positions_expected_ids` and
`funding_expected_ids`; these must match the witness row IDs exactly. Completeness
is a producer attestation, not inferred from the number of rows received.

Incomplete captures remain readable but the backfill command exits nonzero. Captures are refreshed when the collector source changes; accounting packets must then bind the new capture hash.
