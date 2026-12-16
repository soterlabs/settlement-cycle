# Scope: Spark per-venue borrowing costs every month (proportional Sky/Savings)

Status: proposal, 2026-12-16. No code in this change.

## Why

`allocation_yields_job.py` now runs Spark end to end in dry-run mode. That
covers capture, idle, the Savings evidence/audit/patch steps (#383),
readiness, yields and the independent check. October and November both pass
the check, but they are not publishable:

| | Oct 2026 | Nov 2026 | Sep 2026 (published, #265) |
|---|---|---|---|
| Rows | 96 | 96 | 68 |
| Rows with a borrowing cost | 52 | 53 | 58 |
| Rows with a net APY | 15 | 14 | 43 |
| `savings_split_pending` | 35 | 34 | 0 |
| Cost not assigned to a row | $10.1M | $9.6M | — |

Readiness only *flags* whether a position depends on Savings; it does not
split its funding. The flag is the `savings_dependency` boolean
(`report_allocation_capital_readiness.py:168`), which becomes
`savings_split_pending` (`:327`). September's figures came from a separate
offline chain that the job never runs.

## What September did

1. A full replay of the patched capital history, run as
   `replay_history(..., funding_accounts=...)` (`src/settle/compute/allocation_capital.py:224`).
   It gives each account's daily `sky_principal` and its Savings-funded
   principal by source. The Savings side is the `ExternalFundingOperation`s
   that `patch_spark_savings_funding.py` attaches from the Savings principal
   audit, so **#383 already produces the input this step needs**.
2. Per venue, daily principal is summed over the venue's accounts and its
   custody accounts. Cost is `price_daily` on **Sky-funded principal only**,
   at the daily `daily_sky_rev / utilized` rate, net of idle/SDE deductions.
   Excess-deduction credits are kept as separate rows.
3. Global cost is reconciled against the control
   (`build_spark_cost_rows.py`, `audit_saved_funding_gap.decompose`). What
   cannot be attributed is reported, never spread across venues.
4. Export and publication: `export_spark_venue_borrowing_costs.py` →
   `prepare_spark_monthly_cost_publication.py`. These add
   `borrowing_cost_method = proportional_sky_savings`, the average
   Sky-funded and Savings-funded principal per row, and a `reconciliation`
   block.

Several September steps were one-off:
- The export, the RLUSD replay and the dates are hard-coded to September.
- The RLUSD routes, the PSM3 per-chain comparison and the bridge controls
  were reviewed by hand, and no committed script produces them.
- Some stage-0 files (`vat-accrual.json`, `global-comparison.json`) have no
  generic producer.

## Proposed design (inside the job, Spark only)

1. **`savings_funding` step, after `savings_patch`.**
   - Replay the patched history with `funding_accounts` set to every venue,
     custody, `psm:` and `financing:saver-interest:` account.
   - Reuse `prepare_history` and `selected_accounts` from
     `audit_spark_mixed_funding_yields.py`, promoted to `src/`.
   - Write `funding-snapshot.json.gz` (about 140 accounts × days).
   - Offline: it needs no network once the capture exists.
2. **Readiness prices `savings_split_pending` rows from the snapshot.**
   - New input `--funding-snapshot`.
   - Rows become `calculable_under_assumption`, with
     `borrowing_cost_method = proportional_sky_savings` and both
     average-principal fields.
   - Same `price_daily` and excess-credit rules as September.
3. **Reconciliation block, generic.**
   - Readiness and `build_documents` emit global cost, venue subtotal,
     excess credits, MSC financing (from the control), saver-interest
     financing and each unassigned account group.
   - The published document stays reproducible from the job's own
     artifacts, as `checked_document` requires. September's
     `prepare_spark_monthly_cost_publication.py` added these fields outside
     the reproducible path; the job cannot.
4. **Provenance.** Add the Savings evidence, audit, patched history and
   funding snapshot to `ARTIFACTS`.
5. **Gate.** Remove Spark from `SAVINGS_AUDIT_PENDING` only after:
   - the dry run reproduces **September's published per-venue costs**
     within tolerance (the acceptance test);
   - Oct/Nov dry runs show no `savings_split_pending` rows;
   - the unassigned remainder is explained by the groups below.
6. Not automated (kept as diagnostics): custody analysis, PSM3 per-chain
   comparison, bridge-control evidence, RLUSD route audit.

## Decisions needed (one-off)

- **D1.** Adopt proportional Sky/Savings as Spark's standing monthly method.
  The September acceptance was explicitly limited to September.
- **D2.** Decide whether rows whose funding is uncertain on every day still
  publish a cost. S1 was uncertain on all 30 days in September and was
  priced; the alternative is to show it as uncertain.
- **D3.** Decide how saver-interest financing (~$50k in September) and MSC
  financing are presented: reconciliation lines, not venue costs (proposed).
- **D4.** Choose the materiality threshold for new `unallocated:*` outflow
  accounts that should block publication for review. In September, RLUSD was
  $370k before its fix.

## What still won't be on a venue

These stay in the prime-level reconciliation each month, as in September:
- MSC financing and historical Vat-accrual financing;
- saver-interest financing;
- PSM custody cost net of the global USDS/USDC deductions;
- CCTP transit and native-bridge pending balances;
- unmatched outflows;
- excess-deduction credits (shown separately).

The gap the job shows today (~$10M a month) should mostly disappear. That is
expected but not yet measured: measuring it is part of step 5's acceptance.

## Size and runtime

- **About 2–3 PRs:**
  1. the funding-snapshot step and readiness pricing, plus the September
     acceptance test;
  2. the reconciliation block and document fields, plus artifacts;
  3. lifting the hold after the Railway dry runs.
- **Runtime:** one extra offline full replay per Spark month. Hours are
  likely, judging by September's overnight runs; the job's timeout should be
  checked. The capture checkpoints on the Railway volume are reused.

## Open items to confirm while building

- Which script produced September's stage-0 `conditional-costs.json.gz` and
  `funding-snapshot.json.gz`. Likely `audit_spark_mixed_funding_yields.py`.
- Whether `vat-accrual.json` is needed monthly or only as a historical
  reconciliation line.
