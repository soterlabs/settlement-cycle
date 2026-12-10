# SKY_TOTAL — 2026-11

Consolidated Sky Net Revenue, ACCRUAL basis (operator definition 2026-08-07): prime revenue EARNED in 2026-11 — paid the following month at the MSC settling this cycle — plus the month's non-MSC flows. The per-prime mint/send figures preview that settlement (incl. prior-cycle corrections riding it) and are pinned to the MSC post / settlement sheet where published; derived values from the monthly reports serve as a cross-check.

## MSC leg (accrual — next settlement preview)

| Prime | MSC debt (mint) | Send to prime |
|---|---:|---:|
| spark | 11,301,039.00 | -2,042,585.00 |
| grove | 6,611,941.00 | -2,024,753.00 |
| obex | 1,446,925.00 | -423,662.00 |
| osero | 50,689.00 | -35,295.00 |
| keel | 0.00 | -33,317.00 |
| skybase | 0.00 | -127,474.00 |
| **total** | **19,410,594.00** | **-4,687,086.00** |
| Demand-side Buffer replenishment (rides the settlement) | | 0.00 |
| **MSC net (accrual)** | | **14,723,508.00** |

## Demand Side Buffer (Step 0)

Net USDS paid out of the DSB, reimbursed at the MSC once the October 1, 2026 Opening Balance is exhausted (A.2.4.1.2.1.1.2 / A.2.4.1.2.1.5.5). Mints into the DSB (top-ups, replenishments) are excluded. Detail: settlements/dsb.

| Line | USDS |
|---|---:|
| Opening Balance remaining, start of month | 245,320.34 |
| DSB outflows | 149,115.00 |
| Returned to the DSB | -98,068.92 |
| **Net DSB outflows** | **51,046.08** |
| Opening Balance remaining, end of month | 194,274.26 |
| **DSB replenishment (Step 0 expense)** | **0.00** |

## Non-MSC leg

| Line | USDS |
|---|---:|
| non-MSC income | 18,281,277.25 |
| non-MSC expense | -12,728,160.61 |
| **non-MSC net** | **5,553,116.63** |

## Sky Net Revenue

| Field | USDS |
|---|---:|
| MSC net (accrual) | 14,723,508.00 |
| non-MSC net | 5,553,116.63 |
| **Sky Net Revenue** | **20,276,624.63** |

*Below the line (not deducted above): the Core Council Buffer transfer — Step 1 Capital (20% of this SNR) plus any genesis / expense repayments — buybacks, the Aligned Delegates Buffer, GAR allocations, and prime capital seedings. On the accrual basis those figures are only known once the settlement executes; the paid-basis months itemise them.*

> ⚠ msc_preview: no entry for 2026-11 in config/sky_total.yaml — every prime's mint/send is DERIVED from the monthly reports and cross-checks against nothing. Pin the MSC post's published figures (and any prior-cycle corrections riding the settlement) before treating this month as reconciled.
