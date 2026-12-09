# TMF — 2026-11

Treasury Management Function waterfall for the **November 2026** cycle (MSC#15): Sky Net Revenue → Step 1 security & maintenance → Step 2 backstop retention → Step 3 Smart Burn Engine budget → Step 4 staking rewards, plus the Smart Burn Engine's actual execution in November 2026 (kicks, USDS spent, SKY bought) and the on-chain parameter state at month-end. Method: Sky Atlas A.2.3 + TMF Configurations (forum t/28153); engine month = 365/12 days. Pinned inputs are cross-checked against the executive's published parameter block below.

**Spell:** November 2026 close — calculated TMF parameters for MSC #15 — calculated proposal; no December execution is assumed

## ① Inputs (Step 0)

| Input | Value | Source |
|---|---:|---|
| Sky Net Revenue | 20,276,625 USDS | settlements/sky_total/2026-11 (rounded to whole USDS) |
| SKY monthly TWAP | 0.054107541250611760 USDS/SKY | BA monthly SKY TWAP, 30 days: https://observatory.data.blockanalitica.com/sky/twap/monthly/?year=2026&month=11 (retrieved 2026-12-09) |
| Aggregate Backstop Capital (Sky Reserves) | 97,418,401.52 USDS | BA historical aggregate_backstop_capital, 2026-11-30: https://sky.data.blockanalitica.com/internal/risk/info/historic/?days_ago=15 (retrieved 2026-12-09) |
| USDS total supply | 3,105,391,004 USDS | USDS.totalSupply() at block 26531541 |
| kicker.kbump (held fixed) | 6,000 USDS/batch | config/tmf.yaml policy |

## Step 1 — Security & maintenance (20%)

| Line | USDS |
|---|---:|
| Total (20% of SNR) → Core Council Buffer, one transfer | 4,055,325.00 |
| &nbsp;&nbsp;Core Council half (10%) | 2,027,662.50 |
| &nbsp;&nbsp;Fortification Foundation half (10%) | 2,027,662.50 |
| **Remaining after Step 1** | **16,221,300.00** |

## Step 2 — Aggregate Backstop Capital

| Line | Value |
|---|---:|
| Turbo-Fill Floor | 150,000,000 USDS |
| Target Backstop Capital (1.50% x USDS supply) | 46,580,865 USDS |
| Retention rate this month | 50% (below Floor → full retention) |
| Retained (stays in the Surplus Buffer) | 8,110,650.00 USDS |
| **Step 3 remainder (engine budget)** | **8,110,650.00 USDS/month** |

## Step 3 — Smart Burn Engine

| Line | Value |
|---|---:|
| SKY-rewards leg (45%) — buys SKY for stakers | 3,649,792.50 USDS |
| USDS-rewards leg (45%) — paid to stakers as USDS | 3,649,792.50 USDS |
| Burn leg (10%) — buys SKY to burn | 811,065.00 USDS |
| Total buyback (55%) → Flapper | 4,460,857.50 USDS |
| Implied batches / month ÷ / day | 1,351.78 ÷ 44.44 |
| Implied hop (solved, kbump fixed) | 1,944.11 s → **1,944 s** |
| Annual run-rate through the engine | 97,327,800 USDS/yr |
| SBE BEAM bounds | kbump ≤ 12,000: ok · hop ≥ 550 s: ok · ≤ 350,000,000/yr: ok |
| Bought SKY (model estimate, 55% leg ÷ TWAP) | 82,444,284 SKY |

## Step 4 — Staking rewards

| Line | Value |
|---|---:|
| Monthly SKY rewards (actual burn-window buys allocated to stakers) → REWARDS_LSSKY_SKY | 48,771,039.77 SKY |
| Monthly USDS rewards → REWARDS_LSSKY_USDS (via Splitter, per batch) | 3,649,792.50 USDS |
| vestTot (3 months of SKY rewards, 90-day stream) | 146,313,119.31 → **146,313,119 SKY** |
| Stream rate (vestTot ÷ tau) | 18.8160 SKY/s |
| Distributor pull per farm period (7 d) ≈ | 11,379,909 SKY |
| vs MCD_VEST_SKY_TREASURY.cap 70.73 SKY/s | ok |

## Allocation modification — October 2026 TMF restated

Between blocks 26,451,400 and 26,505,656 the Smart Burn Engine ran above the TMF regime (`splitter.burn` 55%): 1112 kicks bought SKY on top of the TMF-dictated buyback while the USDS staker leg kept its rate. Core Council allocation modification (Sky Atlas A.2.3.1.5), agreed 2026-12-08. This is a reallocation of October 2026's Step 2 retention into Step 3, not a change to Sky Net Revenue: October 2026's Sky Net Revenue and this month's waterfall above are unchanged. The SKY the extra buyback bought is burned in full in this month's spell.

Window: 2026-11-19 20:03 UTC (tx `0xebb6efef…`: burn 55% → 90.81%, hop 2,693 s → 550 s) to 2026-11-27 09:30 UTC (tx `0xe4ce56e3…`: burn back to 55%, hop 2,119 s — October's TMF parameters). The extra spend ran before October's TMF parameters were cast; it is booked against October's waterfall by agreement.

| Line | Value |
|---|---:|
| USDS to the Flapper in the elevated kicks | 6,058,843.20 USDS |
| USDS to the staker farm in those kicks | 613,156.80 USDS |
| Planned buyback (farm USDS × 55%/45%) | 749,413.87 USDS |
| **Extra buyback** | **5,309,429.33 USDS** |
| **SKY bought by the extra buyback → burned in full** | **124,052,671.41 SKY** |

**October 2026 TMF, published vs restated**

| Step | Published | Restated | Change |
|---|---:|---:|---:|
| Step 2 retained (Surplus Buffer) | 7,440,164.80 | 2,130,735.47 | -5,309,429.33 |
| Step 3 capital (Smart Burn Engine) | 7,440,164.80 | 12,749,594.13 | +5,309,429.33 |
| &nbsp;&nbsp;of which the extra buyback (100% SKY burn) | — | 5,309,429.33 | +5,309,429.33 |

## ② Parameter block for the spell (computed vs published vs on-chain)

| Parameter | Computed | Published | On-chain @ cast | |
|---|---:|---:|---:|:-:|
| splitter.hop | 1,944 s | — | — |  |
| REWARDS_LSSKY_USDS.rewardsDuration | 1,944 s | — | — |  |
| splitter.burn | 55% | — | — |  |
| kicker.kbump | 6,000 USDS | unchanged | — | |
| vestTot | 146,313,119 SKY | — | — |  |
| vestTau (days) | 90 d | — | — |  |
| vestBgn | block.timestamp at cast | — | — | |
| dist (stream beneficiary) | REWARDS_DIST_LSSKY_SKY | — | — | |
| Core Council Buffer transfer (Step 1) | 4,055,325 USDS | — | — |  |
| SKY to burn (10/55 of window buys + extra buyback) | 134,890,680.24 SKY | — | — |  |

## ③ Smart Burn Engine execution in November 2026

Blocks 26,316,189-26,531,541 (2026-11-01 00:00:00 UTC → 2026-11-30 23:59:59 UTC), Splitter `Kick` joined to Flapper `Exec` by transaction.

| Regime (burn / hop) | From | To | Kicks | USDS in | → Flapper | → USDS farm | SKY bought | VWAP |
|---|---|---|---:|---:|---:|---:|---:|---:|
| 55% / 2,693 s | 2026-11-01 00:23:35 UTC | 2026-11-19 19:53:35 UTC | 578 | 3,468,000 | 1,907,400 | 1,560,600 | 32,137,035.78 | 0.059352 |
| 90.81% / 550 s | 2026-11-19 20:03:47 UTC | 2026-11-27 09:28:23 UTC | 1112 | 6,672,000 | 6,058,843 | 613,157 | 141,562,423.64 | 0.042800 |
| 55% / 2,119 s | 2026-11-27 10:03:47 UTC | 2026-11-30 23:38:11 UTC | 146 | 876,000 | 481,800 | 394,200 | 9,962,260.59 | 0.048363 |
| **month** | | | **1836** | **11,016,000** | **8,448,043** | **2,567,957** | **183,661,720.01** | **0.045998** |

**Burn attribution** — buys executed from the TMF's first cast (2026-08-17 14:02:23 UTC) are split per the regime they ran under: burn leg = 10% ÷ that regime's `splitter.burn` (10%/55% today), the rest to SKY stakers. Earlier buys (legacy 100% engine) went to the treasury un-attributed (BA Labs convention, t/28153). Exception: in the allocation-modification window the SKY bought by the extra buyback is burned in full and the rest of each kick's buy is split 10%/55% (see the restatement above).

| Line | Value |
|---|---:|
| Kicks since the TMF took effect | 1836 |
| USDS spent in the window | 8,448,043.20 USDS |
| SKY bought in the window | 183,661,720.01 SKY |
| &nbsp;&nbsp;bought by the extra buyback (allocation modification) | 124,052,671.41 SKY |
| &nbsp;&nbsp;bought under the TMF regime | 59,609,048.61 SKY |
| &nbsp;&nbsp;to SKY stakers (45%/55% of the TMF-regime buys) | 48,771,039.77 SKY |
| &nbsp;&nbsp;to burn (10%/55% of the TMF-regime buys) | 10,838,008.84 SKY |
| &nbsp;&nbsp;to burn (extra buyback, in full) | 124,052,671.41 SKY |
| &nbsp;&nbsp;**to burn — total** | **134,890,680.24 SKY** |
| *Alternative reading — 10/55 of every other buy in the month + extra buyback (TMF sheet)* | *134,890,680.24 SKY* |

**Parameter changes observed in the month**

| When | Block | Contract | Parameter | Value | Tx |
|---|---:|---|---|---:|---|
| 2026-11-19 20:03:35 UTC | 26,451,400 | MCD_KICK | kbump | 6000.000000000000000000 | `0xebb6efef…` |
| 2026-11-19 20:03:35 UTC | 26,451,400 | MCD_SPLIT | burn | 0.9081 | `0xebb6efef…` |
| 2026-11-19 20:03:35 UTC | 26,451,400 | MCD_SPLIT | hop | 550 | `0xebb6efef…` |
| 2026-11-19 20:03:35 UTC | 26,451,400 | REWARDS_LSSKY_USDS | rewardsDuration | 550 | `0xebb6efef…` |
| 2026-11-23 14:11:47 UTC | 26,478,347 | MCD_VEST_SKY_TREASURY | vest.yank (id) | 18 | `0x4babaf4b…` |
| 2026-11-23 14:11:47 UTC | 26,478,347 | MCD_VEST_SKY_TREASURY | vest.init (id) | 19 | `0x4babaf4b…` |
| 2026-11-23 14:11:47 UTC | 26,478,347 | REWARDS_DIST_LSSKY_SKY | vestId | 19 | `0x4babaf4b…` |
| 2026-11-27 09:30:35 UTC | 26,505,656 | MCD_KICK | kbump | 6000.000000000000000000 | `0xe4ce56e3…` |
| 2026-11-27 09:30:35 UTC | 26,505,656 | MCD_SPLIT | burn | 0.55 | `0xe4ce56e3…` |
| 2026-11-27 09:30:35 UTC | 26,505,656 | MCD_SPLIT | hop | 2119 | `0xe4ce56e3…` |
| 2026-11-27 09:30:35 UTC | 26,505,656 | REWARDS_LSSKY_USDS | rewardsDuration | 2119 | `0xe4ce56e3…` |

**SKY farm top-ups** — 7 distributor pulls, 39,172,946.91 SKY moved Pause Proxy → REWARDS_LSSKY_SKY.

| When | Block | SKY | Tx |
|---|---:|---:|---|
| 2026-11-02 11:07:11 UTC | 26,326,692 | 7,696,053.85 | `0x72c27c06…` |
| 2026-11-09 10:08:47 UTC | 26,376,638 | 7,696,053.85 | `0x72cf13d8…` |
| 2026-11-16 09:09:11 UTC | 26,426,597 | 7,695,132.31 | `0x5b18858a…` |
| 2026-11-23 08:11:47 UTC | 26,476,556 | 7,696,821.80 | `0xbb6109a0…` |
| 2026-11-23 14:11:47 UTC | 26,478,347 | 276,460.78 | `0x4babaf4b…` |
| 2026-11-23 14:12:23 UTC | 26,478,350 | 485.64 | `0x12f35880…` |
| 2026-11-30 13:14:35 UTC | 26,528,323 | 8,111,938.68 | `0x3eb60cc9…` |

## ④ On-chain state at month-end (block 26,531,541, 2026-11-30 23:59:59 UTC)

| Contract | Parameter | Value |
|---|---|---:|
| MCD_KICK | kbump | 6,000 USDS |
| MCD_KICK | khump (gate offset) | -200,000,000 USDS |
| MCD_SPLIT | hop | 2,119 s |
| MCD_SPLIT | burn | 55% |
| MCD_SPLIT | zzz (last kick) | 2026-11-30 23:38:11 UTC |
| REWARDS_LSSKY_USDS | rewardsDuration | 2,119 s |
| REWARDS_LSSKY_USDS | rewardRate | 1.274186 USDS/s |
| REWARDS_LSSKY_USDS | totalSupply (staked SKY) | 5,846,809,445 |
| REWARDS_LSSKY_SKY | rewardsDuration | 604,800 s |
| REWARDS_LSSKY_SKY | rewardRate | 13.485989 SKY/s |
| REWARDS_LSSKY_SKY | totalSupply (staked SKY) | 11,491,058,203 |
| REWARDS_DIST_LSSKY_SKY | vestId | 19 |
| REWARDS_DIST_LSSKY_SKY | lastDistributedAt | 2026-11-30 13:14:35 UTC |
| MCD_VEST_SKY_TREASURY | stream 19: bgn → fin | 2026-11-23 14:11:47 UTC → 2027-02-21 14:11:47 UTC |
| MCD_VEST_SKY_TREASURY | stream 19: tot / rxd | 104,897,852 / 8,112,424 SKY |
| MCD_VEST_SKY_TREASURY | cap | 70.7305 SKY/s |
| MCD_PAUSE_PROXY | SKY balance | 167,829,904 SKY |
| MCD_VAT / MCD_VOW | vat.dai(vow) - vat.sin(vow) | -43,581,598 USDS |
| MCD_VAT / MCD_VOW | vat.dai(vow) - (sin - Sin - Ash) | 185,474,965 USDS |
| USDS / DAI | totalSupply | 3,105,391,004 / 4,309,723,730 |

**APY snapshot** — this cycle's annualised rewards over the month-end staked balances, TWAP as the SKY price (projection, not a realised yield).

| Farm | Annual rewards | Staked | APY |
|---|---:|---:|---:|
| USDS farm | 43,797,510 USDS | 5,846,809,445 SKY (≈ 316,356,483 USDS) | 13.84% |
| SKY farm | 585,252,477 SKY | 11,491,058,203 SKY | 5.09% |

## Cross-checks

| Check | Computed | Published / reference | |
|---|---:|---:|:-:|
| extra buyback USDS vs published | 5309429.33 | 5309429 | ✓ |
| extra buyback SKY vs published | 124052671.41 | 124052671 | ✓ |
| Step 0 SNR vs settlements/sky_total | 20276625 | 20276625 | ✓ |

*Sources: TMF Configurations (forum.skyeco.com/t/28153) · Sky Atlas A.2.3 · dss-flappers (Kicker / Splitter / FlapperUniV2SwapOnly) · on-chain via HyperSync (events) and ETH_RPC (state). Open methodology questions in docs/tmf/README.md.*
