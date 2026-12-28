# Spark historical reconciliation

Starting from the parent publication with this branch's scripts and inputs, run
`PYTHONPATH=src python -m scripts.dec_spark HEAD`. This amends only Spark's
historical financials. It does not change MSC or calculate a new settlement.
The evidence includes accounting-reference 3f86bfc5 observations, ALM transfer
records and closing valuations. The script always starts again from Spark's
statements in its baseline release, so re-running it replaces its earlier
output rather than adding to it.

- Separate principal transfers and reserve sweeps from lending and Maple
  income. Remove minted fees before adding back the self-fee portion.
- Recognize PYUSD and RLUSD conversion results separately. Price WETH
  interest at close. Include outside depositor accruals and separate
  provisional wstETH compensation from cash and SPK.
- Keep the Ethena share owed to Grove in January's Other payables, on its
  own row (D-255, D-212), as the Sheet does. Reverse 3F income
  only once. Keep the actual SKY staking receipt.
- D-196 provisionally nets the 133,500 USDC Anchorage funding against March
  receipts. The two April outflows to external recipients do not establish
  a final expense classification. Do not apply a second charge under #394.
- Count sUSDS shares in transit as allocations. Under D-252, carry the
  December 2025 cash transit opening of 388,386.65 forward by cash sent
  less cash received across the ALMs. Preserve the reference ledger's
  archived movements through September, including the eleven-cent negative
  April rounding residual. From October, use the unrounded USDC, USDS and
  USDT legs and round each close to cents. November closes at 311,257.91.
  Aggregate flows can include unmatched messages, so keep the estimate flag.
  Compare against matched claims with
  `PYTHONPATH=src python -m scripts.dec_bridge_review reporting-publications /tmp/control.csv`.
  The method adds 10,046.09 to November measured cash movement and 10,044.97
  to closing assets. No income or MSC adjustment is made for bridge transfers.
- Net Spark's own deposits into and withdrawals from the Sky-direct legs in
  Net change in USDS drawn, as the Sheet does (D-043, D-172): the reference's
  designated venue lines, mostly PSM3 USDC outside Ethereum, less the USDT
  swapped for sUSDS through the Curve pool, which stays an allocation. Cash
  deployed on behalf of Sky falls to nil. Investing falls and financing rises
  by the same amount (Sep 82,601,722.09); net cash does not move.

Deploy reporting-dashboard #85 first. Do not also apply overlapping Spark
adjustments from older PRs without comparing the affected transactions.
