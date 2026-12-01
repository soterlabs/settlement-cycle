# Daily reconciliation checks

These checks help detect missing transfers, stale cash balances and duplicate
income before monthly settlement. A Prime Agent is an investment operator;
its ALM proxies are the custody wallets we monitor.

## API contract

[Backend PR #297](https://github.com/soterlabs/settlement-cycle/pull/297) adds this
read-only route (not available until deployed):

```text
GET /v1/monitoring/{prime}/at/{date}?section={transfers|cash|bookings}
```

Use yesterday’s UTC date and one of `spark`, `grove`, `obex`, `osero`, `keel`,
`skybase`. Start each daily run without a revision, then reuse the returned
`revision` on every subsequent section and page (`&revision=...`). Follow
`next_offset` until it is null. Keep the coverage, evidence and block pins.

| Check | Section | What to check |
|---|---|---|
| Every transfer is explained | `transfers` | Each incoming/outgoing event has an accounting category and booking reference, or a documented exclusion. Flag unknown or unclassified events. A recognized address alone is insufficient. |
| Cash balances add up | `cash` | Opening token units + incoming − outgoing = independently observed closing units. Also compare closing units with the idle balance used by accounting. Start with non-rebasing stablecoins. |
| Nothing is counted twice | `bookings` | Each event’s allocated amounts agree with the receipt/payment. Principal repayments and internal transfers must not create income. A receipt split between principal and interest is legitimate; counting both the full receipt and its parts is not. |

The initial collector covers ERC20/ERC721 transfer logs and configured
non-rebasing stablecoin balances. Native gas and ERC1155 movements are outside
that scope. Accounting witnesses are separate inputs: an observation backfill
alone does not make the three checks complete.

## Monitor behavior

- Use the whole-section `status`, not just the current page’s rows. Alert on
  `exception`; retain the evidence IDs and explanatory reasons. Also inspect
  `complete`: a detected exception can coexist with missing data.
- Treat `unavailable` as incomplete coverage, never as a pass. Inspect the reason;
  missing source data needs a backfill or a producer update.
- `not_applicable` means an explicitly empty ALM perimeter, not a failed scan.
  Keel and Skybase currently have no configured ALM. Do not silently substitute
  their treasury wallets.
- A stale cutoff, failed/incomplete attempt, missing page or HTTP error is a data-availability
  issue. A previous successful publication must not hide a failed refresh.
- Use raw token units and the supplied tolerances. Retain acknowledged exceptions
  and alert again when they change or worsen.

The backend collects new finalized transfer ranges and stores independent
balance reads and accounting evidence. API requests do not scan the chain.
Use [the address inventory](README.md) to understand the perimeter; scan all
transferred tokens, including tokens absent from the inventory. Keep monthly
settlement review in place while daily monitoring catches issues earlier.
