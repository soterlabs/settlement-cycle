# DSB — 2026-11

Demand Side Buffer replenishment (Atlas A.2.4.1.2.1.1.2): the month's net USDS paid out of the DSB is reimbursed at the MSC and recognized as a Step 0 expense in the month covered. Transition (A.2.4.1.2.1.5.5): the October 1, 2026 Opening Balance is drawn down first. Mints into the DSB (MSC replenishments, one-time top-ups) are transfers between Sky accounts and are excluded.

DSB `0x5e2fec3a3c4e63a422e45c1bb83edb3a5ad0543b`, blocks 26,316,189–26,531,541.

## Replenishment

| Line | USDS |
|---|---:|
| Opening Balance remaining, start of month | 245,320.34 |
| DSB outflows | 149,115.00 |
| Returned to the DSB | -98,068.92 |
| **Net DSB outflows** | **51,046.08** |
| Opening Balance remaining, end of month | 194,274.26 |
| **DSB replenishment (Step 0 expense)** | **0.00** |

## Balance reconciliation

| Line | USDS |
|---|---:|
| On-chain balance, start of month | 245,320.34 |
| Funding from Sky (mints, excluded) | 1,000,000.00 |
| Returns | 98,068.92 |
| Outflows | -149,115.00 |
| **On-chain balance, end of month** | **1,194,274.26** |

## Transfers

| Date (UTC) | Type | Counterparty | USDS | Tx |
|---|---|---|---:|---|
| 2026-11-02 11:48 | payout | `0x66ac7223048037826e12cef9a848199e31aefabe` | 3,370.00 | `0xa9ea0d76…` |
| 2026-11-02 11:54 | payout | `0xa7843f843d29ca33ba48d9d1335b774eecc328dc` | 71.00 | `0x47ddb32f…` |
| 2026-11-02 11:54 | payout | `0xa7843f843d29ca33ba48d9d1335b774eecc328dc` | 871.00 | `0x47ddb32f…` |
| 2026-11-02 12:15 | payout | `0xeac6a75e19beb1283352d24c0311de865a867dab` | 306.00 | `0x4cbe218c…` |
| 2026-11-02 12:15 | payout | `0x3ef3d8ba38ebe18db133cec108f4d14ce00dd9ae` | 29,694.00 | `0x4cbe218c…` |
| 2026-11-09 18:03 | payout | `0x66ac7223048037826e12cef9a848199e31aefabe` | 3,180.00 | `0x931d0b2b…` |
| 2026-11-09 18:07 | payout | `0xa7843f843d29ca33ba48d9d1335b774eecc328dc` | 72.00 | `0x4833197a…` |
| 2026-11-09 18:07 | payout | `0xa7843f843d29ca33ba48d9d1335b774eecc328dc` | 768.00 | `0x4833197a…` |
| 2026-11-09 18:14 | payout | `0xeac6a75e19beb1283352d24c0311de865a867dab` | 306.00 | `0x4ed91bc7…` |
| 2026-11-09 18:14 | payout | `0x3ef3d8ba38ebe18db133cec108f4d14ce00dd9ae` | 29,694.00 | `0x4ed91bc7…` |
| 2026-11-16 12:09 | payout | `0x66ac7223048037826e12cef9a848199e31aefabe` | 3,470.00 | `0xa3a12b52…` |
| 2026-11-16 12:13 | payout | `0xa7843f843d29ca33ba48d9d1335b774eecc328dc` | 65.00 | `0xe6a9fece…` |
| 2026-11-16 12:13 | payout | `0xa7843f843d29ca33ba48d9d1335b774eecc328dc` | 573.00 | `0xe6a9fece…` |
| 2026-11-16 12:21 | payout | `0xeac6a75e19beb1283352d24c0311de865a867dab` | 306.00 | `0x3d4ab888…` |
| 2026-11-16 12:21 | payout | `0x3ef3d8ba38ebe18db133cec108f4d14ce00dd9ae` | 29,694.00 | `0x3d4ab888…` |
| 2026-11-23 14:11 | funding | `0x0000000000000000000000000000000000000000` | 1,000,000.00 | `0x4babaf4b…` |
| 2026-11-23 19:04 | payout | `0x66ac7223048037826e12cef9a848199e31aefabe` | 3,402.00 | `0x015b5142…` |
| 2026-11-23 19:14 | payout | `0xa7843f843d29ca33ba48d9d1335b774eecc328dc` | 28.00 | `0x67b82672…` |
| 2026-11-23 19:14 | payout | `0xa7843f843d29ca33ba48d9d1335b774eecc328dc` | 160.00 | `0x67b82672…` |
| 2026-11-23 20:36 | return | `0x3ef3d8ba38ebe18db133cec108f4d14ce00dd9ae` | 98,068.92 | `0x4dea46cd…` |
| 2026-11-23 20:47 | payout | `0xeac6a75e19beb1283352d24c0311de865a867dab` | 255.00 | `0xb2491392…` |
| 2026-11-23 20:47 | payout | `0x3ef3d8ba38ebe18db133cec108f4d14ce00dd9ae` | 24,745.00 | `0xb2491392…` |
| 2026-11-30 17:16 | payout | `0x66ac7223048037826e12cef9a848199e31aefabe` | 2,978.00 | `0x6a281f18…` |
| 2026-11-30 17:20 | payout | `0xa7843f843d29ca33ba48d9d1335b774eecc328dc` | 27.00 | `0xfc212806…` |
| 2026-11-30 17:20 | payout | `0xa7843f843d29ca33ba48d9d1335b774eecc328dc` | 80.00 | `0xfc212806…` |
| 2026-11-30 17:28 | payout | `0xeac6a75e19beb1283352d24c0311de865a867dab` | 153.00 | `0xce0a035f…` |
| 2026-11-30 17:28 | payout | `0x3ef3d8ba38ebe18db133cec108f4d14ce00dd9ae` | 14,847.00 | `0xce0a035f…` |
