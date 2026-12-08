# Engine spending by purpose

This changes dashboard attribution, not monthly MSC or TMF settlement calculations.
All purchase amounts, total engine spending, SKY bought, and actual burns stay unchanged.

## Historical matching

For purchases before the 17 August 2026 split, match month M's bought SKY to
actual distributor-to-SKY-staking-farm transfers in M+1 from legacy vest IDs 8–15:

- matched SKY = min(monthly bought SKY, following month's eligible transfers)
- rewards purchase spending = monthly purchase spending × matched SKY / bought SKY
- remaining purchases are unallocated, not necessarily still held by the treasury

This is retrospective attribution by an agreed matching rule, not tracing fungible
SKY through treasury inventory. It excludes rewards to USDS holders and the new
August stream (ID 16). Transfers into the farm are funding, not user claims.

The retained Ethereum Transfer and distributor File logs are in
`src/settle/data/tmf_legacy_reward_logs.json`, blocks 20,770,191–25,878,704.
Token: `0x56072C95FAA701256059aa122697B133aDEd9279`.
Distributor: `0x675671A8756dDb69F7254AFB030865388Ef699Ee`.
Farm: `0xB44C2Fb4181D7Cb06bdFf34A46FdFe4a259B40Fc`.

Reproduce the check from the repository root:

```sh
PYTHONPATH=src python scripts/verify_tmf_legacy_rewards.py
# Optional fresh HyperSync fetch (requires ENVIO_API_TOKEN):
PYTHONPATH=src python scripts/verify_tmf_legacy_rewards.py --fetch
```

The check combines these logs with the retained full-history `sbe_kicks.csv`.
Actual next-month legacy farm funding exceeds purchases in every month from
October 2025 through July 2026. All those purchases therefore match (100%).
Other historical months match zero. The API applies these verified closed
intervals per kick, so daily, monthly, annual, filtered kicks and totals agree
without requiring a network query or a paginated subset to calculate weights.
A regression test rechecks the intervals against the evidence. A future evidence
correction must update that check and the interval policy together.

## November exceptional burn

[Core Council instruction and executed changes](https://forum.skyeco.com/t/28439):
additional purchases are for burning; ordinary rewards continue unchanged.

- Start: block 26,451,400, 19 Nov 2026 20:03:35 UTC; transaction
  `0xebb6efefb6baca843d29052ee9005b5424d68494aff84544f732196e12e5be1c`.
- Reset: block 26,505,656, 27 Nov 2026 09:30:35 UTC; transaction
  `0xe4ce56e300e434ba1de8a34e5de7c1eb93494ed4f07954f43b2d39e9718ccd2a`.
- RPC receipts confirm burn=90.81%, hop=550, then burn=55%, hop=2119.

For ordinary 55% kicks and the dated 90.81% exception:

- SKY rewards purchase spending = Kick.pay (the equal USDS rewards budget).
- Burn purchase spending = Kick.lot − Kick.pay.
- Split Exec.bought SKY by those proportions of Kick.lot.

The 1,112 exceptional kicks observed in the API give $613,156.80 SKY rewards
purchase spending and $5,445,686.40 burn purchase spending. The latter includes
$136,257.07 ordinary burn budget and approximately $5,309,429.33 extra purchases.
This uses realized per-kick proportions, not the $5.25M target; rounded settings,
execution cadence and the distinction from a wall-clock baseline matter.
The old display assigned $5,391,643.20 to rewards and $667,200 to burns in this
window. The correction moves $4,778,486.40 between categories without new spend.
This is an allocation for future burning, not proof of an executed burn.

Unknown future split policies remain explicitly unclassified.

## API contract

Schema 1.5 keeps the existing fields; `usds_for_accumulation` and
`sky_for_accumulation` now name **unallocated purchases** after historical matching.
They remain subsets of `usds_buyback_unattributed` / `sky_unattributed` for compatibility.
Unknown = unattributed − accumulation. Do not add both fields to spending.
The same function supplies `/v1/tmf/history`, `/v1/tmf/kicks`, latest kick and
file exports. Existing stored kicks suffice: no database migration or backfill.

Three display totals: engine = all spending; rewards = USDS rewards + SKY rewards
purchases; buybacks = SKY rewards purchases + burn purchases + unallocated + unknown.
The last two overlap. Chart percentages use the selected group's total; table
percentages use engine spending. Actual burns remain separate.
