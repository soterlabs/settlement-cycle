# Spark · August 2026 investing and financing

Eleven USDC transfers to the RLUSD converter total 5,200,000. The transaction and log pairs in `src/settle/revenue/spark_rlusd_conversion_transfers.v1.json` also identify 5,196,848.021504370795374779 RLUSD received. Record the cash leg in allocations. The income statement already recognizes the conversion result.

The combined allocation, Sky-direct deployment and debt rows differ from accounting-reference afd038b rows 21 and 26 as follows (reporting less reference, USD).

| Classification | Difference |
| --- | ---: |
| ERC4626 yield in operating receipts | −156,404.324078 |
| Robinhood Savings movements | +64,476.447100 |
| Binance OTC capital | −2,000 |
| USDT/USDS swaps at par | −10,958.849338 |
| Total | −104,886.73 |

The reference omits the cash-for-cash swaps from row 21. Reporting retains both cash legs in allocation movements. The LP principal reclassification nets to zero across the combined rows. No further adjustment is needed to explain the difference. The separate wallet reconciliation still has an 8,718.83 USD residual.

`swaps.csv` lists the 373 matched Ethereum Uniswap v4 Swap logs for pool 0x3b1b1f2e775a6db1664f8e7d59ad568605ea2406312c11aef03146c0cf89d5b9. Match transaction hashes against ALM USDT transfers to or from PoolManager. Decode the two signed amounts at 6 and 18 decimals. The totals are −13,436,525.809102 USDT and +13,425,566.959764487566658697 USDS.
