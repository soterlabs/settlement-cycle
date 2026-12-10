# Complete the native prime financial statements

This PRD defines the work remaining after the [numbers review of #324](https://github.com/soterlabs/settlement-cycle/pull/324#issuecomment-7597295086) and the [opening-equity review](https://github.com/soterlabs/settlement-cycle/pull/324#issuecomment-7586779399). This PRD covers work that remains after #324. The deliverable is a Git-approved 2026 financial statement release for each prime, with independently reproduced figures and an explanation for every material difference from the approved release.

## Starting point and scope

The pre-#331 API snapshot and the baseline release `0432d8a1` contain the same 18 statement payloads. Use that comparison to isolate publication changes. Use the currently approved release on main as the deployment baseline for each subsequent PR. Compare against accounting-reference `0fa4450` for the January–September review. Its workbook and generated statements serve as comparison controls. Reporting jobs use chain evidence, original statements, governance records and approved accounting inputs.

The staged #324 release keeps Grove's income statement and balance sheet and the Obex and Osero balance sheets at their approved revisions. The jobs can continue generating native candidates separately.

Cover January 2026 through the latest finalized reporting date, with independently sourced opening balances at the date each prime enters the reporting perimeter. Preserve Osero's launch and Keel's wind-down treatment. Keep Keel and any unaffected scope pinned when a PR changes another prime. The rollout affects financial reporting and preserves the MSC calculation, settlement inputs and published settlement artifacts.

## Accounting and evidence requirements

- Identify each row's recognition basis, effective dates, source IDs, balance-sheet counterpart, and confidence. Preserve the underlying transaction or document references in the reporting evidence.
- Build balances and flows from the same entity perimeter. Separate cash settlement, accrued entitlement, funding principal, valuation changes and custody transfers. Recognize unsettled receivables and payables in their own rows. Show prepaid operating expenses as assets.
- Recognize token rewards at the approved earning or receipt date and valuation basis. Track later price changes and disposal gains separately. Cash proceeds belong in the cash flow statement. Split issuer and vault payments between principal, yield, rebates and fees where they differ.
- Use dated, approved provisional inputs for opening data and off-chain estimates where source records support them. Record the approval, scope, estimate status, and evidence needed to supersede the input. Preserve historic revisions when a replacement is approved.
- Keep an unresolved flow or balance visible with the applicable coverage metadata. Explain each material residual with transaction IDs or a specific missing source. Use independent evidence for postings. A difference between balances or a reconciliation residual cannot supply an expense, receivable, payable or equity figure.

## Workstreams and release order

### 1. Capture the review baseline

Make a machine-readable comparison by prime, view, month and semantic row ID. Record the latest approved value, the current native candidate, the reference control where available, and each cell's status and basis. Keep approvals and source cutoffs in the comparison. Map differences to the review IDs below and mark each as reproduced, explained policy difference, approved provisional input, or awaiting evidence. Compare monetary values before display rounding.

Use the [follow-up review](https://github.com/soterlabs/settlement-cycle/pull/324#issuecomment-7599553433) to confirm which outstanding differences still apply to the release under review. Check unchanged Keel totals and inactive periods in every release diff.

#### Material follow-up against the pre-#331 release

Compare staged #324 release `24f78b35` with pre-#331 release `0432d8a1`. Amounts below are signed USD, rounded for review. December is MTD through 9 December. Partial cells contribute their known amounts. Use these checkpoints to verify the remaining work even where the January–September reference review had narrower scope.

| Scope | Pre-#331 → staged #324 | Follow-up |
| --- | --- | --- |
| Grove cash reconciliation | May gap effectively $0 → −$1.23M, July −$13K → −$1.96M, September effectively $0 → −$806K. October +$283.65M → +$2.90M, November +$117.18M → +$465K, December −$198.52M → −$6.67M. | Trace the remaining gaps in the event ledger. Tie Jan–Sep expense and receipt classifications and the January Sky financing and September allocation differences to the items below. For October–December, keep the financing and allocation corrections and explain the remaining residuals against measured cash. |
| Spark balance sheet and cash reconciliation | August total equity −$5.75M → +$28.19M after the opening and award components became available. November cash gap −$50.95M → −$50.90M. | Replace the provisional opening inputs and verify the equity roll-forward. Investigate the remainder of the November cash gap separately. |
| Skybase December MTD | Cash gap −$610K → +$466K. Balance-sheet gap −$2.74M → −$543K. | Verify the wallet perimeter and December expense payments. Tie the receivable and payable cutoffs to the cash ledger and explain both residuals. |
| Osero December MTD | Cash gap −$2.24M → −$272K. | Preserve the sUSDS classification fix and identify the remaining difference against measured cash. |

Where a candidate loses coverage, retain the approved statement and cutoff until the dependent rows can advance together. Compare any proposed historical carry-forward against Ketcher's control as well as the approved release. Resolve existing differences through source evidence and sign off any temporary exception explicitly.

### 2. Complete Grove

| Review items | Deliverable and source of truth |
| --- | --- |
| A6, B1–B2, B5, B10 | Build a holdings and rewards ledger for AVAX, CFG, MON and PLUME. Identify reward entitlements, controlled wallet receipts, grant-date or receipt-date prices as applicable, disposals and retained lots. Verify the June PLUME treatment with the reviewer and split reward income, later gains and cash proceeds consistently. Measure non-stable closing positions, including any Diamond PAU AUSD balance, once and under the approved asset classification. |
| A7, B3 | Reproduce JAAA management-fee rebates from the issuer's eligible balances, period statements and cash receipts. Reconcile booked rebates to cash and receivables. Trace the April E14 difference to its position and capital flows. Settle the remaining venue differences using reproducible calculations and the approved revenue basis. |
| B8 | Complete the pre-2026 contribution schedule and tie opening retained earnings and existing token-award components to their approved inputs. Reconcile the schedule with the Q1 reimbursements and the gross Genesis Capital allocation already implemented in #324, counting each contribution once. |
| B4, B6–B7 | Build separate roll-forwards for Sky and other receivables, Sky payables, accrued operating expenses, and other assets and liabilities. Use finalized MSC entitlements and execution transfers, issuer statements, and the approved expense ledger. Capture the named opening items and documented advances and netting. |
| B9 | Reproduce the PAU's JTRSY Basin position from owned shares and the relevant pinned contract valuation. Reconcile deposit, withdrawal and settlement flows. Attribute shared escrow only to the owner's evidenced position. Confirm the June–September comparison and treatment after the period reviewed. |
| A8–A10 | Verify the two sides of the January Centrifuge transactions and the ownership of the capped JAAA flows before restating net Sky financing. Compare remaining allocation cash differences by venue. Establish operating expense payments from their source records and cash transfers, including review of Grove's December outflow cluster. |
| A12 (remaining portion) | Reconcile the remaining Grove external operating receipts to the reference rows and distinguish genuine receipts from treasury routing. Explain any remaining April and June differences after the PLUME receipts recorded in #324. |

Advance Grove's held views only after the rewards, asset inventory, accruals and openings have been reviewed together. Confirm the cash flow statement, cash reconciliation and balance sheet use the same measured-cash perimeter. Record any temporary presentation difference in the release notes.

### 3. Complete Obex and Osero

| Review items | Deliverable and source of truth |
| --- | --- |
| B11–B12 | Reproduce Obex's separate Sky receivable and payable balances from period entitlements, obligations, and dated settlement executions. Preserve the approved opening and tie each month's closing balances forward. Retain the approved Obex balance sheet until both sides are covered. |
| A4, B13–B15 | Rebuild Osero's opening from pre-launch expense records, verified external operating receipts and stablecoin conversion costs. Separate genesis capital, grants and external investment from operating receipts. Confirm the treatment of the reviewed opening earnings difference with Osero where the cash purpose is unclear. Reproduce monthly Sky receivables and payables and accrued expenses from the signed settlement record, expense sheet and exact cash payments. Verify July's expense payments and December's sUSDS cash classification survive the replay. |

Obex and Osero can advance independently after their respective reviews. Test periods before launch and any partial month explicitly. Each replacement balance sheet must tie to its own opening and to the corresponding cash flow and income revisions.

### 4. Resolve Spark's existing differences

| Review items | Deliverable and source of truth |
| --- | --- |
| A14 | Reconcile Anchorage by tranche and earned month, including August. Verify Maple vault yield and the separate January ALM receipt against the approved recognition policy. Trace SparkLend, USDG, RLUSD, Morpho, sUSDS/PSM3 and Curve differences by venue. Explain deliberate differences in coverage, such as a supported USDG line absent from the reference. |
| A15–A16 | Allocate Reconciliation IV funding corrections to the periods specified by the approved methodology. Tie charges and credits to the retained journals and published settlement records. Recheck Savings vault interest against share or index growth and the contemporaneous USD valuation. |
| A17–A19 | Reconcile non-stable gains and incentives from the holdings and reward lots. Verify SparkLend fee transfers in the partial months, their receipt valuations and later disposal gains. Confirm the scope of the Foundation, Ops Safe and ALM evidence. |
| B16–B17 | Verify the April and June stablecoin incentives against the approved expense source and check for double counting with existing expense lines. Trace the June–August launch liquidity returns, distinguish capital returned from expense credits, and review their income, cash and balance-sheet treatment together. |
| Cash reconciliation | Trace the pre-#331 November gap of about −$50.95M from the measured cash change to the event ledger. Reproduce the confirmed fixes and document any remaining uncovered transfers, bridge timing or perimeter differences. |

Preserve the versioned Spark opening-equity policy and validate #332's Spark incentive data when restacking. Publish Spark changes separately so pre-existing differences and new incentive data receive independent approval.

## Replay, validation and publication

1. Capture provider evidence at finalized block pins and pin the source documents and calculation versions. Replay all affected 2026 periods through the existing settlement-cycle reporting jobs in an isolated candidate store. Recompute the rest of the year when an opening balance or prior month correction rolls forward.
2. Verify each period's opening, movements and closing values. Validate cash and balance-sheet identities, signs, subtotal math, and agreements across views. Show the unexplained residual alongside measured cash or assets and separate it from known basis differences. Check for regressions in zero versus missing values, partial statuses, cutoff coverage, and figures previously available.
3. Attach a cell-level diff against the current approved release and a separate comparison against the review control. For every material change, include the month, row, signed difference, source or policy, and effect on totals. Ask reviewers to approve the evidence and any remaining exceptions before advancing the affected view.
4. Commit the exact approved statement JSONs and manifest with the applicable code change. Keep other views pinned using the release staging controls. Verify the approved API revision, live dashboard, reconciliation percentages and CSV values after deployment. Rollback uses the prior approved release pointer.

## Completion criteria

- Each open item listed in this PRD has a recorded disposition with backing evidence or an explicit approved accounting exception.
- Every held view has an approved replacement through the latest eligible cutoff. Approvals identify any remaining provisional amounts and the source that will supersede them.
- No material unexplained regression remains relative to the approved release. Reviewers agree on the materiality applied to each prime and statement. Exact transaction matches use exact token units, and any documented valuation or rounding tolerance applies only to its specific source.
- No release relies on a copied workbook output, a balancing entry, or a runtime DB publication bypassing Git review. Historical revisions and unaffected scopes remain reproducible.

Expected effort is roughly one to two engineering weeks once evidence is available. The critical dependencies are Grove's issuer and token-award records, authenticated month-end settlement and expense ledgers, and prime-team confirmation of the uncertain off-chain items. Review and source-response time can extend the rollout.
