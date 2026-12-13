# Finding 10 · closing inventory

The accompanying CSV compares nonstable plus savings_idle against accounting-reference afd038b balance sheet row 45. The added column includes staked and free SKY, both wstETH holdings and the four Ops underlyings. The reference_sky column covers staked SKY alone.

For each month in src/settle/revenue/spark_staked_sky.json, use the Ethereum block recorded there. The staking evidence contains the exact eth_call requests and results. The monthly price is the Binance SKYUSDT one-minute close at open_ms (23:59 UTC). Assume USDT at par.

| Evidence | Ethereum read |
| --- | --- |
| dev_sky | SKY 0x56072c95faa701256059aa122697b133aded9279 balanceOf DevCo 0x19891541842162ad4311f14055e7221406213d67 |
| safe_wst | wstETH 0x7f39c581f595b53c5cb19bd0b3f8da6c935e2ca0 balanceOf DevCo Contractor Safe 0x8a3c66b30e2bbe5c2b1cff1054d869171fb87766 |
| reward_wst | Same token, SparkLend Rewards 0x8076807464dac94ac8aa1f7af31b58f73bd88a27 |
| rate | wstETH stEthPerToken(), 18 decimals |
| eth, updated | Chainlink 0x5f4ec3df9cbd43714fe2740f5e3616155c5b8419 latestRoundData() answer (8 decimals) and updatedAt |

The reference includes the SparkLend multisig's wstETH in inventory (D-007, D-203). This is separate from OP and AVAX held for distribution under D-249. No income or cash-flow adjustment is inferred from closing balances. Values remain estimated. Historical coverage ends in November.

For Ops 0x2e1b01adabb8d4981863394bea23a1263cbaedfc, also include direct holdings left after withdrawing from SparkLend. Each ops.assets pair gives balanceOf in raw units and the SparkLend oracle's getAssetPrice in 8 decimals (zero when no balance). Resolve the oracle via ADDRESSES_PROVIDER() on 0xc13e21b648a5ee794902342038ff3adab66be987 then getPriceOracle(). Exclude spTokens and WETH already covered by the reserve bridge.

| Token | Contract | Decimals |
| --- | --- | ---: |
| WBTC | 0x2260fac5e5542a773aa44fbcfedf7c193bc2c599 | 8 |
| LBTC | 0x8236a87084f8b84306f72007f36f2618a5634494 | 8 |
| rETH | 0xae78736cd615f374d3085123a210448e74fc6393 | 18 |
| ezETH | 0xbf5495efe5db9ce00f80364c8b423567e58d2110 | 18 |

### August and September comparison

The August idle ETH holding is 2,500 WETH at 2,466.06838126 USD on block 25878704. This agrees with the reference. The broader savings idle subtotal also includes 1,273.394215 USDT on Arbitrum and 10,113.183183 USDT on X Layer. Keep both until an overlap with measured cash is established.

The August and September Ethereum MORPHO inventory includes 71.352787 more tokens than the reference Foundation-only position. Binance MORPHOUSDT 23:59 UTC closes of 2.516 and 2.495 differ from the reporting marks. The resulting position differences are +11,121.73 and +7,735.58. Keep the gain and asset valuation policy consistent pending a joint review. No balancing adjustment.

The August stablecoin breakdown is available in the pinned balance sheet under idle.arb_usdt and idle.xlayer_usdt. Compare idle.S58 alone when checking the ETH balance.
