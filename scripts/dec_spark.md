# Spark historical reconciliation

Starting from the parent publication with this branch's scripts and inputs, run
`PYTHONPATH=src python -m scripts.dec_spark HEAD`. This amends only Spark's
historical financials. It does not change MSC or calculate a new settlement.
The evidence includes accounting-reference 3f86bfc5 observations, ALM transfer
records and closing valuations. The script refuses a different Spark baseline.

- Separate principal transfers and reserve sweeps from lending and Maple
  income. Remove minted fees before adding back the self-fee portion.
- Recognize PYUSD and RLUSD conversion results separately. Price WETH
  interest at close. Include outside depositor accruals and separate
  provisional wstETH compensation from cash and SPK.
- Keep the Ethena share owed to Grove in January payables. Reverse 3F income
  only once. Keep the actual SKY staking receipt.
- D-196 provisionally nets the 133,500 USDC Anchorage funding against March
  receipts. The two April outflows to external recipients do not establish
  a final expense classification. Do not apply a second charge under #394.
- Count sUSDS shares in transit as allocations. For stablecoin cash, use
  authenticated bridge claims. Compare them to the cash-only all-chain ledger
  with `PYTHONPATH=src python -m scripts.dec_bridge_review reporting-publications /tmp/control.csv`.
  December 2025 opening of 388,386.65 is shared for comparison. The January
  movement differs by ten cents, February through September agree and
  October differs by one dollar. Five X Layer CCTP pairs cross November
  close for 281,212.938020. The aggregate method would add 10,046.083198
  to November cash movement. Do not book that adjustment without matching
  the remaining messages and fees. A low residual does not prove ownership.

Deploy reporting-dashboard #85 first. Do not also apply overlapping Spark
adjustments from older PRs without comparing the affected transactions.
