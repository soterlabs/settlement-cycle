# Spark income checks, January–September 2026

Finding 20 compares the Spark release on 51b33fc against accounting-reference afd038b. The reference is used only for comparison. Amounts are USD, reporting minus reference. See comparison.csv for the monthly results. Round after summing unrounded values.

| Income line | Before | After |
| --- | ---: | ---: |
| Savings cost | +35,903.21 | 0.00 |
| Non-stable gains | −51,130.71 | +607.73 |
| Other rewards | +12,856.76 | −0.01 |
| SparkLend fees | −2,904.75 | +0.03 |

### Scope and remaining differences

The original diagnostic CSVs below record the investigation before the changes. The two JSON inputs under src/settle/revenue contain observed chain quantities and prices. The projection preserves historical source values for audit. The January–September comparison uses the reviewed month ends only.

The replay prices 94 nonzero sweeps at their Ethereum blocks and ten MORPHO and AVAX receipts at Binance receipt-minute prices. It uses the final UTC minute close for MORPHO on both chains and AVAX. The change to receipt basis offsets the same amount in gains. For Ops, gains equal closing reserve and underlying inventory less opening inventory, plus USDS proceeds from 13 sales, less newly received reserves. Each sale records both transfer log indices. Savings ETH and its WETH deployment are excluded from price gains under D-121 and D-191.

Gains remain within 252 USD of the reference in each month. February has the largest absolute difference at +251.03. The remaining variance is unresolved. The October opening carries the revised September stock, increasing October gains by 7,557.56 without changing its closing marks. Cash flow reverses noncash income changes. Neither measured cash nor net cash movement changes.

### Savings

1. Re-summed daily ETH interest units times daily USD marks from the selected Spark component revisions. All nine months reproduce the pinned expense. Revaluing those same units at the reference's month-end Chainlink prices reproduces all nine reference amounts to the cent. This accounts for +21,642.06. D-133 does not prescribe the price point. We use the same closing Chainlink price for ETH depositor interest and WETH supply interest. This reduces supply revenue by 23,612.90 across nine months. Daily source amounts remain available.
2. Ethereum spUSDC includes 15,802.73 of interest on Spark's own shares through June. D-209 considers only outside depositors. Eliminate the internal portion on both sides when consolidating.
3. The selected components omit 1,541.57 of reference interest across X Layer spUSDC and spUSDT and Arbitrum spUSDT. Include their external interest after replaying flows. Closing assets alone cannot establish earnings.

### Evidence

- checks20.csv compares the approved income statement with Build/raw/statements_by_month.json. Child rows are breakdowns. Do not sum them with parents. Where a cell is partial, the pinned column uses its known amount. Round after summing original amounts.
- bridge20.csv uses savings_vaults.json eth_usd_chainlink and sparklend_fees.json by_month. Stable fees equal total less non-stable. For ETH, multiply ETH_units by closing_ETH_USD to check the reference.
- stable20.csv compares selected vault interest units with savings_vaults.json by vault and chain. Blank pinned cells mean no selected vault component. The difference column uses zero contribution for omitted venues.
- rpc20.csv records archive reads at the indicated blocks. For Ethereum query balanceOf(0x2e1b01adabb8d4981863394bea23a1263cbaedfc), the Ops multisig, and compare with cluster shares. For Arbitrum and X Layer query totalAssets(). Divide by 10^6. All 16 reads agree with the reference.

## Transaction review

**SparkLend fees.** Matched the reference sweeps to the approved treasury receipts by transaction hash and log index. Checked token, sender, destination and raw units against 176 Ethereum transfer logs. All 94 nonzero transfers match. The other 82 are zero-unit logs omitted by the reporting ledger. Reference quantities are rounded to eight decimals. The aggregate difference in non-stable sweep values is −2,904.79 USD before stable receipt rounding. February’s largest difference is 148.771844832195173556 spWETH at block 24369645, valued at 345,141.56 versus 346,503.02. The reference uses the sweep-block Chainlink price. See fee-sweeps.csv.

**Rewards.** The ten incoming MORPHO and AVAX transactions in the reference roll-forward all match the approved receipt ledger by hash and quantity within reference precision. The reference uses its series A (block or minute). The largest difference comes from the August 1,000,000 MORPHO transfer, +12,075.06 USD. See reward-marks.csv.

**Gains.** Receipt marks are also the initial carrying values. Changing only fees or rewards would leave disposal gains and remaining inventory inconsistent. February also includes WBTC, LBTC, rETH and ezETH left after reserve redemptions in the Ops wallet (38,218.68 USD at the closing SparkLend oracle). The replay carries that balance into March and recognizes only inventory changes net of flows.

## Pinned stablecoin correction

The reporting component replays spark_stable_scope.json at each reviewed cutoff. For Ops, read balanceOf and convertToAssets at the opening and closing blocks. Add the April and June Withdraw amounts back to the change in claim before eliminating interest. For Arbitrum and X Layer, read totalAssets and subtract net customer cash (deposits less full withdrawals, keyed by chain, transaction and log). The first observed months start at zero. Share rounding makes this an estimate. Coverage ends in September.

External stablecoin interest changes by −14,261.15 USD. The stablecoin scope adjustment and the ETH translation together account for the savings cost difference.
