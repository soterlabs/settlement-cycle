# Reporting transaction scanners

Keep the financial calculations in their verified adapters. Scanners discover
new evidence; they do not infer revenue from every external receipt or replace
an earning-period rule with a payment date.

## What runs

Each entity reporting job scans the current month through its completed UTC
cutoff. The standalone command can scan historical months, including Spark:

```sh
PYTHONPATH=src python -m settle.revenue.entity.scan_transactions \
  --prime grove --from 2026-01-01 --to 2026-12-09 \
  --env-file /path/to/private.env --output-dir /tmp/new-reporting-scan --record
```

Use a new empty directory for each run. Omit `--record` for local discovery
reports only; finalized primitive inputs still use the durable input cache.
`--record` stores append-only evidence in `reporting_transaction_scans`, not
financial statements. Ordinary entity jobs retain the full scan in the stored
month document. Lightweight API projections omit its raw event payload and
expose only the discovery coverage summary. Reading the dashboard runs no scan.
Spark is supported by the standalone command; its separate financial job has
not been changed to invoke this scanner automatically.

The scanner uses the existing finalized boundary and incremental log-store
pipeline. Each query covers all token contracts touching the reviewed wallets,
not only a list of known tokens. Same event found through both incoming and
outgoing queries is retained once. Missing chain reads remain missing, and a
fatal finalized-input cache failure aborts the operation. Provider error strings
and private RPC URLs are never stored in reports.

## Patterns and accounting use

| Evidence discovered | What can be calculated | What still requires an approved adapter or policy |
|---|---|---|
| Repeated funding-counterparty receipts | Exact raw transfer amounts; reviewed decimals where available | Grants/capital versus services, repayment or other purpose |
| Configured distribution-payer receipts | Actual token amounts and payment dates | Earning periods and unpaid accrual methodology |
| Cash/allocation exchanges in one transaction | Gross owned legs; a diagnostic difference at par only for two reviewed par-stable tokens with opposite directions | Swap versus liquidity operation; exact principal and fee attribution |
| Paxos funding and allocation-coin mints | Each independently observed leg and its date/chain | Cross-chain identity linkage and in-transit principal; never match by nearest date or similar amount |
| Other token receipts and payments | Complete captured event history in raw units | Partner programme, cost basis, receipt-date valuation and later gains |
| New token contracts and indexed token transfers | Unknown token addresses and original evidence | Decimals, NFT inventory and supported valuation; never assume unknown decimals or dollar value |

A diagnostic at-par difference is not posted revenue. Extra assets, NFTs, mixed
gross directions or yield-bearing cash-vault shares prevent that calculation.
Internal transfers remain evidence but do not create external-flow candidates.
All candidates have `review_required: true`, `posting_authorized: false`, source
event IDs and an evidence hash. A complete capture is not a declaration that all
transactions have been classified or that the accounts reconcile.

The current scan covers ERC20/ERC721 `Transfer` events. It does not claim native
ETH/value trace coverage or ERC1155 inventory. Existing financial adapters still
own their balance, protocol-event and principal reconciliation checks.

## Adding future calculation coverage

1. Review the entity, wallets, token and counterparty/contract roles. Discoveries
   outside that perimeter require an explicit scope update.
2. Implement a reusable protocol pattern, rather than a monthly amount or a
   hardcoded list of future transaction hashes. Verify contract identities,
   metadata, owned gross legs and opening/closing inventory.
3. Where transfers are separate, require a protocol message/request ID or an
   explicitly reviewed link. Preserve unsettled claims; do not infer a match
   from amount or timing alone.
4. Store any necessary service/earning period as source metadata. Read the
   payment amount from chain and calculate its allocation. An inferred period
   remains estimated.
5. Feed the verified result to the financial adapter exactly once, with its
   accounting basis and quality. Keep principal out of revenue and distinguish
   reward recognition from subsequent token-sale gains.
6. Test a future transaction with a different amount/hash, missing and extra
   legs, duplicates and partial cutoffs. Compare the resulting statements and
   cash reconciliation before publishing a historical restatement.

Osero's SFF/Stablewatch receipts are grants/capital in the reviewed entity
policy. The old services-income snapshot is disabled. Discovering similar
receipts must not reintroduce those amounts as services revenue.
