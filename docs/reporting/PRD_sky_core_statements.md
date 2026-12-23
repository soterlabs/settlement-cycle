# PRD — Sky Core financial statements on the v3 reporting API

Status: slice 1 backend implemented and tested (2026-12-11): importer,
store, projection, job and the `/v3/reporting/sky-core/*` routes over the
committed snapshots (see §11 for measured findings); the dashboard section
is in progress. Owner: Soter Labs / MSC operator. Branch:
`feat/add-initial-sky-statements`.

## 1. Outcome and first delivery

Deliver a **Sky Core section in the reporting dashboard** with three tabs —
**Balance Sheet, Cash Flow, Income Statement** — exactly like the sections the
primes and entity primes already have, backed by v3-style reporting endpoints
for **Sky Core**, the Sky-side reporting entity.

**Phase 1 feeds the statements exactly from the operator's workbook**
(`src/settle/revenue/sky_core/inputs/sky-core-financial-reporting.v1.xlsx`,
already committed on this branch): no chain reads, no re-derivation, no
reinterpretation. The cash-flow sheet exists today only as a placeholder
("Layout not written yet… SC-001, SC-002"); its route and tab are reserved.
Phase 2 (anticipated, designed-for, not committed) migrates row families onto
on-chain collection — and the workbook's own notes show the operator already
has most of that machinery (§7).

The first release should deliver:

1. v3-style endpoints serving the Sky Core income statement and balance sheet
   with the same metric contract, revision/selection semantics, report hashes
   and ETag behaviour as the existing v3 entity and spark statements, plus the
   reserved cash-flow route for its later sheet.
2. The Sky Core section in `reporting-dashboard` with the Income Statement
   and Balance Sheet tabs live (reusing the existing statement components)
   and the Cash Flow tab arriving with its sheet.
3. Every number traceable to the exact workbook cell it came from (workbook
   SHA-256 + cell coordinates), and — via the notes captured in the snapshot —
   to the SC-decision that governs it.

Success is the full sheet history (Nov 2019 → Nov 2026) rendering in the
dashboard with unavailable cells visibly unavailable and pinned exports
reproducing their revision. MSC settlement calculations, `settlements/sky_total`
and the prime-agent statements are untouched; this PRD starts no monthly
settlement calculation.

## 2. Evidence and current inputs

Inspected: the committed workbook and the extracted snapshots
(`src/settle/revenue/sky_core/inputs/`, produced by
`scripts/extract_sky_core_workbook.py`). API baseline: settlement-cycle `main`
at `dcc5745`.

### 2.1 Inventory

One workbook, four sheets (extraction census: 27,313 cells, 5,791 formulas,
246 notes):

| Sheet | Snapshot | Content | Census |
| --- | --- | --- | --- |
| `Income Statement - Sky Core` | `sky-core-income-statement.v1.json` | 111 rows, 85 months `Nov 2019 … Nov 2026` (headers are real dates, month starts) | 9,464 cells; 8,708 float + 366 int values; 1,190 formulas; 108 notes; 7912 non-default font-coloured cells |
| `Balance Sheet - Sky Core` | `sky-core-balance-sheet.v1.json` | 208 rows (statement + memo/control sections), 85 month-ends (real dates) | 17,499 cells; 13,041 int/float values; 4,601 formulas; 136 notes; 262 red-font cells |
| `Cluster` | `sky-core-cluster.v1.json` | 38-row perimeter definition (reference-only, §2.4) | 348 cells; 2 notes |
| `Cash Flow Statement - Sky Core` | `sky-core-cash-flow.v1.json` | placeholder in the 11 Dec 2026 workbook; written from the 22 Dec 2026 workbook (see §11.15) | 2 cells then; see the sidecar for the current census |

Provenance: each snapshot is self-describing (`schema_version:
sky-core-workbook-snapshot.v1`, source file + SHA-256 — the header style of
the entity inputs' `official-settlement-post.v1` and expenses snapshots), and
carries per cell `v`, `f` (formula), `note`/`note_author`, `font_color`,
`fill_color`, `fmt`, `link`. Rows are one JSON line each so diffs are
reviewable; re-extraction is byte-deterministic (verified); the extraction
timestamp and workbook properties live in the sidecar
`sky-core-workbook.v1.source.json` (flat fields, the entity
`*.source.json` style). The workbook's own notes state it is
**machine-generated** — the operator's `Build/scripts/skycore_*.py` write it
from `Build/raw/skycore/*` inputs (§7).

**Input-format alignment** (checked against the repo's comparable data
sources, so later unification is mechanical): file naming
`sky-core-<statement>.v1.json` follows `prior-expenses.v1.json` /
`<prime>-expenses-2026.v1.json` (kebab-case, versioned, append-only — the
newest version is active, as in `monthly_reports.SNAPSHOTS`); the sidecar
follows `skybase-dr-reconciliation.source.json` (flat provenance fields +
checksums); the importer loads snapshots via `importlib.resources` from the
package like `entity/config.py`, so no packaging change is needed under the
editable install; and it validates on load (schema tag, source SHA-256,
census counts) the way `monthly_reports` validates its bundled snapshots.

### 2.2 Cell vocabulary and metric mapping

Measured vocabulary: numeric values (full precision — whole-dollar display is
number-format rounding), string `TBD`, the header dates, and the
control row's `good | okay | bad | n/a`. The number format
`$#,##0;($#,##0);"-"` **is** the dash-for-zero convention: a displayed `-`
is a numeric 0 rendered through the format (D2 confirmed by the data).

| Workbook cell | v3 metric state |
| --- | --- |
| number (int/float) | `status: available`, `value` as exact decimal string; `display_decimals: 0` |
| `0` (displayed `-`) | `status: available`, `value: "0"` — the sheet's own zero |
| `TBD` | `status: unavailable`, `reason: awaiting_settlement_post` — TBD survives only on the **last month** (Nov 2026) of 21 income rows and 7 balance rows, per SC-024 ("TBD while a settlement post is not published"); every earlier month of those rows is built |
| `good/okay/bad/n/a` (Check-1 status row) | control states, not metrics |
| `0.60%`-style (format `0.00%`) | control metric, `unit: ratio` |
| token counts / prices (`0.0000000` format) | memo snapshot values with `unit: tokens` / `usd_per_token` |

Formulas are first-class data: 4,601 + 1,190 of them, including the SC-024
propagation pattern `=IF(COUNT(range)=0,"TBD",SUM(range))`, plain references
from statement rows to memo rows (`=C183`), cross-**sheet** formulas (balance
sheet `Retained earnings = SUM('Income Statement - Sky Core'!$C$111:C111)` —
equity is cumulative net income), and guarded controls
(`=IF(OR(NOT(ISNUMBER(C141)),C131=0),"n/a",ABS(C141/C131))`).

### 2.3 Subtotal verification at full precision (measured)

Recomputed every formula cell with a cached value from the snapshot, mirroring
Google Sheets semantics (SUM ignores TBD strings; `IF(COUNT…)` propagates TBD):

- **Income statement: 1,187/1,190 formula cells verified, 0 mismatches.**
  The statement recomputes exactly from its leaves at full precision.
- **Balance sheet: 2,810 checked, 842 sub-dollar mismatches, max $1.30,
  only 2 cells above $1.** The typed 2-decimal on-chain reads sum to cent-level
  values that differ from the cached parents — a bounded rounding bridge, not
  errors. (Also 1,701 plain-reference cells — verified structurally, not
  numerically — and 85 non-numeric control results.)

Rule: **publish the workbook's cached value; recompute as a control and refuse
publication beyond a $2 bridge** (observed max $1.30, disclosed per cell).
The whole-dollar display would have masked this at ±$1; the full-precision
snapshot exposes the real bound.

### 2.4 Rows that are not statement lines, and the composition graph

The formulas give the parent/child composition directly — the importer parses
them rather than hardcoding row sets, so the operator adding a row cannot
desynchronise the taxonomy. Measured graph highlights: `Interest income ←
{Crypto vaults, SKY-backed borrowing, Legacy RWA, LitePSM, Lending to the
Prime Agents, Sky direct exposures, Direct deposit modules}`;
`Net income = Total net revenue − Total noninterest expense`;
`Total assets ← {Cash, LitePSM, Sky direct exposures, Loans, Accounts
receivable, Genesis capital, Other assets}`; statement rows `Spark`/`Grove`
pull from memo rows (`Lending to Spark (balance sheet)` = vault debt + sky
direct held through Spark).

- **Memo sections** ("not part of the balance sheet"): equity-against-surplus
  buffer, stablecoins in issue, lending detail, Prime Agent tokens held,
  stablecoin-supply measures vs BA Labs. Inputs and derivations for statement
  rows; served as a `memos` block, never in totals.
- **Controls**: Check 1 (absolute gap, gap %, status with the operator's
  tiers 1%/3%). Recomputed from imported values, served as `controls`; the
  workbook's own formula (`ABS(C141/C131)`) reproduces from its integers.
- **"Of which" rows**: alternative presentations of total equity, computed as
  `Total equity − Of which: Backstop capital`; never additive children.
- **Cluster sheet**: reference-only, ignored by the API (perimeter
  documentation and, in phase 2, the address inventory). Extracted for
  completeness; not a document kind, not an endpoint.

### 2.5 Estimates, colours and notes (measured)

- **`FFCC0000` red font = estimate**: 30 cells in the income statement (rows
  Lending to the Prime Agents / Sky direct exposures children), 262 in the
  balance sheet (receivable/payable rows, the SPK/GROVE token-and-price memo
  rows). Maps to `quality: estimate`; everything else carries the workbook's
  assertion `quality: supported, basis: operator_workbook` ("on-chain data or
  published figures").
- **Grey font shades** (`FF585858/FF595959/FF8C8C8C`, 7,882 cells) and all
  **fills** are row-role/section banding (banner, section headers, total
  rows) — captured in the snapshot, semantics cosmetic; no note found that
  gives the greys a data meaning (confirm with the operator if one exists).
- **Notes = the methodology layer**: 246 cell notes, typically one per row on
  the first/last data column, plus sheet-level notes on the first month
  header. They carry per-row source and rule with SC-decision references
  (SC-024 TBD propagation, SC-030 accrual-basis stability fees, SC-035 vault
  ordering, SC-041 lending income, SC-045 sky direct exposures, SC-067
  vault-debt accrual…), the generator-script provenance, and cross-checks
  ("Every month balances against the ledger — the row Difference from total
  equity is nil in all 85 months"). The importer keeps them verbatim; the API
  surfaces row-level methodology as documentation on the metric.
- Still not captured (does not survive xlsx): threaded margin comments —
  machine-relevant annotations must live in cell Notes.

## 3. Product scope

Sky Core is the reporting entity defined by the cluster sheet's perimeter
decisions (SC-001, SC-006, SC-007, SC-008; SC-009 open): the Vat/Vow/Pot/token
ledger, the allocator vaults, LitePSM, Sky's own wallets, genesis capital as
Sky Core assets, with Prime/Executor agents outside the perimeter and Sky Core
showing only its own side of each relationship.

| Scope | Initial promise | Later promise |
| --- | --- | --- |
| Sky Core / income statement | The workbook's full statement, Nov 2019 → Oct 2026 complete + Nov 2026 partially TBD, per-month cells with provenance | Nov 2026+ completes as the workbook updates; row families migrate on-chain with `quality: supported` |
| Sky Core / balance sheet | The workbook's full statement + memo and control blocks, `Latest` stock semantics | Receivable/payable rows complete; wallet and supply legs chain-derived |
| Sky Core / cash flow | The workbook's indirect cash flow, Nov 2019 → Nov 2026 (written 15 Dec 2026, SC-071 to SC-081), monthly totals with the recomputed Check 1 | No event drill-down in the sheet phase |

Sky Core is **not a prime** (never enters the `prime` vocabulary of the
existing v3 endpoints), **not a scope** (`group`/`combined` aggregation of
primes is a different problem), and **not an aggregate of prime statements**.
The Sky Core income statement's `Total net revenue` (calendar-month, accrual,
includes interest expense) and `settlements/sky_total`'s Sky Net Revenue
(execution-month bucketing, buffer basis) are different measures that are
never silently equated.

Not required for the first release: the cash-flow sheet (absent — route and
tab reserved), per-transaction event evidence, daily/MTD cadence,
consolidation of the primes, re-derivation of any workbook number, changes to
MSC settlement calculations or published settlements, any on-chain collection,
and any use of the cluster sheet as an API artifact.

## 4. Pipeline requirements (convergence with the existing v3 pipelines)

### 4.1 Conventions adopted from the entity and spark pipelines

| Convention | Source pattern |
| --- | --- |
| Authored inputs immutable + hash-pinned, versioned filenames, flat `.source.json` sidecars, `schema_version` headers, validation on load via `importlib.resources` | `src/settle/revenue/entity/` inputs + `monthly_reports.SNAPSHOTS`; done for Sky Core by `scripts/extract_sky_core_workbook.py` + the four snapshots + `sky-core-workbook.v1.source.json` |
| Append-only, content-addressed store: `revision_id = digest(document_hash, code_version)`, `publication_order` tie-break, idempotent publish, hash re-verified on read | `reporting_entity_months` ([entity/store.py:8-24](../../src/settle/revenue/entity/store.py)) |
| Frozen per-month document + policy version (`sky-core.statements.v1`); new accounting capability ⇒ new policy version; old selections replay the old policy | entity `entity-month.v1`; spark policy ladder (`revenue/financial.py:7-42`) |
| Pure projection layer builds the annual table; one row layout (`statement_rows`) so the frontend never hardcodes rows or computes subtotals | `entity/project.py`, `spark_statement_layout.json`, [api-spark-statement.md](../api-spark-statement.md) |
| Metric contract: `value`/`known_value`, `status`, `quality`, `unit`, `recognition`, `basis`, `reason`, `source_refs`; unknowns propagate, never zero-filled | `entity/project.validate_metric`, [financial-reporting-api.md](../pipeline/financial-reporting-api.md) |
| Selection token (urlsafe-base64, exactly 12 revision slots, bound to identity/kind), `cutoff` XOR `revision`, `report_hash`, ETag/304, 503-on-store-outage, 404-no-store | `entity/project.encode/decode`, `financial.py selection_token` |
| Reads never compute: no HyperSync/RPC/provider calls on HTTP, repeatable-read read-only transactions, DDL applied at startup (`ensure_schema`) | `api/app.py:142-157`, entity README |
| Writer is a CLI job with `--dry-run --output-dir`, advisory lock, attempts ledger, JSON progress lines | `python -m settle.revenue.entity.job` |
| Reviewed-snapshot release flow (PR reviews the exact bytes; manifest + pointer; append-only history) | [approved-dashboard-publications.md](approved-dashboard-publications.md) |

### 4.2 Differences from those pipelines, and their consequences

1. **Workbook-cadence publication.** No daily worker, no MTD, no `source_lag`.
   A month exists when the operator's generator scripts push it into the
   workbook; months are `state: complete` except the trailing TBD month
   (Nov 2026: `partial` on the SC-024 rows). The response discloses the
   snapshot import date as freshness.
2. **Full history from inception** (Nov 2019), not 2026-only. Years 2019–2026
   served; pre-inception months `not_applicable`; 2019 shows two periods.
3. **Two statements now, three by design.** Income (flows) and balance sheet
   (stocks) phase 1; cash flow joins as a third kind when its sheet exists.
   Stock lines use `Latest`, never summed; flow lines get YTD/FY.
4. **Cross-statement dependency**: balance-sheet `Retained earnings` =
   cumulative income-statement `Net income` (measured formula). The month
   documents and the selection token must pin both statements' revisions.
5. **No event evidence.** The entity cash-flow view carries event drill-down;
   Sky Core's sheet-based cash flow, when it lands, is monthly totals only.
6. **Full-precision decimal values**, `display_decimals: 0`; percent/token
   memo values carry their own units.
7. **Composition is formula-derived, not hand-mapped** (§2.4) — the importer
   parses the workbook formulas; the ±$1.30 rounding bridge applies only to
   the balance sheet (§2.3).
8. **A distinct perimeter with its own routes** (§5.3), not a new prime in
   the existing endpoints.
9. **Estimate mask is real now**: red font → `quality: estimate` (§2.5); no
   blanket defaulting needed.

## 5. Accounting and aggregation rules

### 5.1 Signs, subtotals and controls

Income lines, expense lines and stock values positive when positive in the
workbook; subtotals subtract expense lines — matches the v3 sign rules in
[PRD_reporting_dashboard_financial_api.md §5.4](../PRD_reporting_dashboard_financial_api.md).
Parent and child are alternative presentations, never both in a total; "of
which" rows are presentations. Publish the workbook's cached subtotal;
recompute from leaves as the control; refuse beyond the $2 bridge
(observed max $1.30, §2.3). Equity is never the balancing residual — Check 1
stays a visible control with the operator's tiers, and the memo
`Difference from total assets less total liabilities` (nil in all 85 months)
is served as the ledger-balance control.

### 5.2 Missing data

Missing is not zero: TBD cells stay `unavailable` with
`reason: awaiting_settlement_post` (SC-024); zero cells are visible zeroes
(number format `"-"`, D2 confirmed); `n/a` is explicit non-applicability.
Unknowns propagate to dependent subtotals (the workbook's own
`IF(COUNT(...)=0,"TBD",...)` pattern mirrors the rule), never to unrelated
lines.

### 5.3 Perimeter — resolving the "no Sky income statement" rule

[PRD_reporting_dashboard_financial_api.md §2](../PRD_reporting_dashboard_financial_api.md)
states: *"…there are no Sky-wide income screens… Do not introduce a Sky
income statement or use Sky's income as prime income."* That rule protects
the prime-agent scope model. Sky Core satisfies it by construction:

- Served under its own route namespace (`/v3/reporting/sky-core/*`), never as
  `prime=<x>&scope=individual` — the scope guard in `api/financial.py:29`
  stays as is; no Sky Core route accepts `prime`.
- Never a member of any `group`/`combined` aggregate; never summed with prime
  statements; the dashboard renders it as its own section, not a seventh prime.
- Payload carries `perimeter: sky-core`, `basis: operator_workbook`; the
  entity definition stays documentation (the cluster sheet is not served).

### 5.4 Rules inherited from the v3 docs

Binding; each reflected in §2–§7: missing is not zero; known zeroes visible
([ACCOUNTING_RULES.md](../../src/settle/revenue/ACCOUNTING_RULES.md),
[financial-reporting-api.md](../pipeline/financial-reporting-api.md));
published subtotals retained with a disclosed bridge (statement_rollups
`published_override`); stocks use `Latest`, never summed
([BALANCE_SHEET_GUIDE.md](../../src/settle/revenue/BALANCE_SHEET_GUIDE.md));
immutable revisions, corrections append, selections pin all slots including
absent months; no provider calls or calculation on HTTP reads; stable
semantic line IDs, versioned taxonomy, API owns the layout via
`statement_rows`, consumers never compute subtotals
([api-spark-statement.md](../api-spark-statement.md)); full-precision decimal
strings, display rounding at the edge; aggregate ≠ consolidated, distinct
perimeter IDs; reporting never rewrites MSC/settlement results; reference
materials (the workbook, once superseded) are comparison controls, never
publisher inputs ([NATIVE_ACCOUNTING_PORT.md](../../src/settle/revenue/NATIVE_ACCOUNTING_PORT.md));
backend deploys before the dashboard consumer; one consistent perimeter
across all statement kinds.

## 6. Proposed pipeline and read contract (phase 1)

### 6.1 Input capture (done for v1)

- The operator's workbook export is committed at
  `src/settle/revenue/sky_core/inputs/sky-core-financial-reporting.v1.xlsx`
  (SHA-256 `a8c5a83a…`, 193,886 B — scrubbed of personal identifiers, §11.14); `scripts/extract_sky_core_workbook.py`
  converts it into the four self-describing snapshots + sidecar (§2.1).
  Re-extraction is byte-deterministic; a workbook update is a new versioned
  file (`v2.xlsx`) whose PR shows the snapshot cell-diff — the review record.
  The sidecar's `source_workbook_url`/`exported_by` fields are filled by the
  operator at commit time.
- Corrections never edit published bytes in place; old selections remain
  replayable.

### 6.2 Import and taxonomy

New package `src/settle/revenue/sky_core/` (exists; `__init__.py` only):

- `parse.py` — reads the snapshots (not the xlsx — repo precedent: no xlsx at
  runtime), loaded via `importlib.resources` and validated on load
  (schema tag, source SHA-256, census counts — the `monthly_reports` pattern)
  → typed rows: label, depth (from indent), month columns (header dates),
  cell values/formulas/notes/colours. Fail-loud on unexpected vocabulary,
  ragged rows, duplicate labels, non-month headers.
- `taxonomy.py` — stable semantic line IDs
  (`income.interest.crypto_vaults.eth_a`,
  `balance.assets.loans.prime_agents.spark`, `cashflow.*` later). **The
  parent/child graph is parsed from the formulas** (§2.4), so row additions
  cannot desynchronise it; IDs freeze at first publish; layout changes bump
  the taxonomy + policy versions.
- `importer.py` — cells → metrics per §2.2/§2.5 (value, status, quality from
  the red mask, note text, `source_refs: ["sky-core:<snap-rev>!<sheet>!<coord>"]`);
  recomputes every formula cell per Google Sheets semantics (SUM ignores TBD
  strings; `IF(COUNT…)` propagates) and enforces the $2 bridge; emits the
  cell-diff report; cross-pins the income months referenced by balance-sheet
  retained earnings.

### 6.3 Store, policy and revision model

- Tables `reporting_sky_core_months` (+ `reporting_sky_core_attempts`), DDL
  mirroring `reporting_entity_months`: per `(kind, month)` document, `kind ∈
  {income, balance}` (+ `cash_flow` when its sheet exists), `revision_id =
  digest(document_hash, code_version)`, append-only, idempotent; DDL at
  startup in `PostgresReader.ensure_schema`.
- Policy `sky-core.statements.v1` (workbook basis); source switches (§7) bump
  it; old selections replay the workbook.
- Writer: `python -m settle.revenue.sky_core.job` — hash-verifies snapshots,
  imports, publishes changed months only (hash-diffed), `--dry-run
  --output-dir`, attempts bookkeeping, advisory lock. Run by hand when the
  workbook updates (D8); no schedule in phase 1.

### 6.4 Projection and read contract

- `project.py` — pure `annual(kind, year, rows)`: 12 `periods`
  (pre-inception `not_applicable`; trailing TBD month `partial`), `lines`
  with per-month cells + `total` (flows YTD over applicable months; stocks
  `Latest`), `statement_rows` layout, `selection` (pins both statements'
  revisions where cross-referenced), `report_hash`, `source_manifest`
  (snapshot revisions + workbook SHA-256 + provenance), `memos`, `controls`,
  row-level methodology notes.

```text
GET /v3/reporting/sky-core/statements?year=&revision=      # income statement (phase 1)
GET /v3/reporting/sky-core/balance-sheet?year=&revision=   # balance sheet + memos + controls (phase 1)
GET /v3/reporting/sky-core/cash-flow?year=&revision=       # reserved; 404 until the sheet exists
```

  Same conventions as v3: selection round-trip, ETag/304, bounded `max_age`
  (workbook cadence ⇒ hours), 404-no-store vs 503, registered via a
  `SkyCoreReaderMixin` + `register_sky_core` following the entity pattern. No
  `prime` parameter. The approved-mode fallback guard
  (`api/dashboard_publications.py:24`) must have the Sky Core paths
  consciously added or excluded (D9).

### 6.5 Frontend (`reporting-dashboard`)

- New fetcher + validator (`skyCoreReport()` in `src/lib/api.ts`,
  `sky-core-api.ts` mirroring `balance-sheet-api.ts`: schema version,
  perimeter/year identity, hash verification, period-calendar checks).
- A Sky Core section: sidebar entry alongside the primes (`PRIMES` +
  `report-access`) with three view tabs — Income Statement, Cash Flow,
  Balance Sheet — the same tab set and `?view=` plumbing the primes and
  entities use. Phase 1 ships Income Statement + Balance Sheet reusing
  `IncomeStatement` / `BalanceSheetStatement` fed by `statement_rows`; the
  Cash Flow tab lands with its sheet.
- Add the views to the revision-refresh whitelist
  (`src/app/api/reporting-revision/route.ts`) and CSV export if wanted.
- TBD cells render unavailable, never 0; zeroes render as 0; `quality:
  estimate` cells render marked (the workbook's red).

## 7. Phase 2 — on-chain migration (design now, build later)

The workbook's notes show the operator already generates most of it from the
chain (measured provenance, IS C2 + BS C2 notes):

- **Generators**: `Build/scripts/skycore_income_simple.py`,
  `skycore_balance_sheet_history.py`, `skycore_balance_sheet_tab.py`,
  `skycore_cluster_check.py`; inputs in `Build/raw/skycore/*.json/tsv`
  (e.g. `income/prime agents by month.json`, `sky direct by month.json`); the
  notes describe exactly what changed on each push ("a later decision changes
  a mapping and the rows are pushed again").
- **Sources already in use**: Vat, Jug, Pot, sUSDS, stUSDS, Dog, auction and
  jar contract events (Etherscan logs API; **October 2026 Vat events and the
  vault type list from Envio HyperSync**) and state at each month-end block
  (archive RPC); month end = last block at or before 23:59:59 UTC (SC-022) —
  the same month-boundary convention as our SBE extractor.
- **Method and checks**: `Evidence/2026-12-02 - Sky Core - income statement
  first run, method and checks.md`, "Sky Core methodology 1".

Phase 2 is therefore **adopting/porting the operator's generator scripts into
this repo**, not inventing extraction: HyperSync-direct for events
([MIGRATION_GUIDE](../envio/MIGRATION_GUIDE.md); the operator already hit the
same Etherscan-log limits that motivated HyperSync), cached `eth_call` state
at month-end pins, the `month_block_range` resolver, and a parity harness
(`scripts/compare_sky_core_sources.py`) that must reproduce each migrated
cell exactly (tol 0) before its row family's source flips. Per family:
provider added to the row family's source registry (`workbook` →
`hypersync`/`rpc`), parity green, new policy version, PR with an
expected-zero cell diff; the workbook becomes the control
(NATIVE_ACCOUNTING_PORT). Family availability, measured from the notes:
wallet balances / supply legs / Vat vault debts / LitePSM — **high** (already
read on-chain by the generators); SKY buybacks and burns — **already
collected in this repo** (`sbe_kicks`, `sky_burns`, `tmf_history`); stability
fee accrual — **medium** (rate/chi history integral); team payments,
demand-side rewards, expenses — **low/off-chain**; token prices and BA
comparisons — **manual**.

What phase 1 must already get right (done in §6): per-cell provenance,
row-family identity, `quality`/`basis` fields, formula-derived composition,
and a frontend that only knows the API.

## 8. Delivery sequence

| Slice | Work | Exit condition |
| --- | --- | --- |
| 0 — contract | ~~extract snapshots~~ done; freeze taxonomy IDs + metric mapping; golden import fixture; resolve D1–D5 | reviewed fixture; importer dry-run emits zero unmapped cells; bridge ≤ $2 everywhere |
| 1 — pipeline + tabs | Store/job/routes + frontend Sky Core section (income + balance-sheet tabs) | §9 acceptance 1–6 |
| 2 — cash flow | Import the cash-flow sheet when the operator writes it (SC-001, SC-002 resolved); serve `/v3/reporting/sky-core/cash-flow`; enable the tab | cash-flow months render; acceptance holds for the third kind |
| 3 — polish | CSV export, memo/controls surfacing in the UI, approved-mode story | pinned export reproduces revision; D9 implemented |
| 4 — phase 2 pilots | Port the first generator family (wallet balances or supply legs) + parity harness | one family `quality: supported` with zero cell diff vs workbook |

## 9. Acceptance checks

1. **Snapshot fidelity**: re-running the extractor on the committed workbook
   reproduces byte-identical snapshots (already verified for v1); import
   consumes snapshots only, never the xlsx.
2. **Byte-faithful import**: every recorded snapshot cell maps 1:1 to a
   metric, memo, control or layout row (census: IS 9,464 cells / 1,190
   formulas / 108 notes; BS 17,499 / 4,601 / 136; 30 + 262 red); any unmapped
   cell fails the run.
3. **Subtotal control**: income statement recomputes exactly (measured: 0
   mismatches); balance sheet within the $2 bridge (measured max $1.30);
   anything beyond refuses publication. TBD propagation follows the
   workbook's own `IF(COUNT…)` semantics.
4. **API parity**: responses equal a reviewed golden fixture; selection
   round-trips (including the cross-statement retained-earnings pin); ETag/
   304; serving requires no `ENVIO_API_TOKEN`/RPC; the cash-flow route 404s
   cleanly until its sheet exists.
5. **Regression**: existing v3 prime responses byte-identical.
6. **Dashboard**: the Sky Core section's income + balance sheet tabs render
   real values; TBD cells show unavailable; estimate-marked cells show as
   such; a pinned CSV export reproduces the revision.
7. **Immutability**: re-importing unchanged snapshots publishes nothing new;
   changed cells append new month revisions only.

## 10. Decisions needed

1. **Colour rule (D1)**: red font `FFCC0000` → `quality: estimate` is
   measured; confirm the grey shades carry no data meaning (§2.5) and that no
   threaded comments exist outside cell Notes.
2. **Zero display (D2)**: resolved by the number format
   (`$#,##0;($#,##0);"-"` displays numeric 0 as `-`) — confirm `-`-displayed
   cells are always confirmed zeroes.
3. **Operator provenance**: fill `source_workbook_url`/`exported_by` in the
   sidecar at commit time; agree the workbook-update → new-version-file →
   PR-with-snapshot-diff flow (D8: cadence/owner).
4. **Route shape (D4)**: dedicated `/v3/reporting/sky-core/*` (recommended,
   §5.3) vs extending the prime-scoped endpoints; also whether the Sky Core
   section gets its own dashboard access password.
5. **Cash-flow sheet timing (D5)**: SC-001/SC-002 are the blocker per the
   placeholder; decide the target.
6. **Year range served**: all years 2019–2026 from day one, or 2026 first?
7. **TBD build-out order**: the trailing month (Nov 2026) completes when the
   settlement posts publish (SC-024) — anything else for the operator to
   build next?
8. **Approved mode (D9)**: are Sky Core routes inside the approved-release
   perimeter from the start (recommended, workbook PRs are reviewed anyway)
   or excluded until phase 2?

## 11. Implementation findings (slice 1, measured)

Backend modules: `src/settle/revenue/sky_core/` (`parse.py`, `taxonomy.py`,
`importer.py`, `store.py`, `project.py`, `job.py`), the API mixin/routes in
`src/settle/api/sky_core.py`, wired into `PostgresReader`,
`create_app` and `ensure_schema`. Tests:
`tests/unit/test_sky_core_reporting.py` (6 passing; the existing API
regression suite passes — the one pre-existing failure in
`tests/unit/test_approved_dashboard.py` reproduces on `main` without this
branch and is unrelated).

1. **Bridges, measured again at import**: 513 recomputations differ from the
   cached values, all ≤ $1.30, enforced at $2 (import refuses beyond). The
   income statement is exact — 0 bridges. Google-Sheets semantics implemented:
   SUM ignores TBD strings; `IF(COUNT(range)=0,"TBD",SUM(range))` propagates
   unavailability; plain refs, N-term `+/−` and cross-sheet ranges
   (`'Income Statement - Sky Core'!$C$111:C111`) all resolve.
2. **Estimate mask, measured**: 40 cells import as `quality: estimate` with
   available values (30 income — the lending/sky-direct rows; 10 balance —
   receivable and token-price rows). The other red-font cells are TBD or
   memo-only; no unavailable cell is marked estimate, so the mask never
   mislabels unknowns. D1 is settled by the data: red font `FFCC0000`
   ⇒ estimate, everything else the workbook's "on-chain or published"
   assertion.
3. **TBD, measured**: exactly 27 unavailable metric cells + 1 control, all
   in 2026-11 (SC-024). Every month 2019-11 … 2026-10 is fully available —
   the retired CSVs' "TBD everywhere" picture was stale.
4. **Controls recompute further than the workbook**: the Nov 2026 gap
   recomputes to $1,135,571 (0.73% of equity ⇒ `good` on the operator's
   tiers) while the workbook's own gap cell is TBD and its status cell reads
   `n/a`. Both are served: the recomputation is primary, the cached values
   ride along as `workbook` for comparison.
5. **YTD follows SC-024**: 2026-11 totals are available (the workbook's
   formulas exclude TBD lines), so YTD 2026 net income = $73,199,888.65
   (Jan–Nov) and the period is `partial` because of the TBD rows.
6. **Naming deviation**: the importer module is `importer.py`, not the
   `import.py` named in §6.2 — `import` is a keyword and cannot be imported
   by name.
7. **Census convention**: the sidecar counts every recorded cell (labels
   included), exactly as the extractor does; the loader mirrors that or it
   false-fails. The cash-flow placeholder sheet keeps its title in column A
   (no label column) — handled.
8. **Store/attempt path is not yet exercised against a live Postgres** (no
   local database): `job --dry-run` covers import + documents; publishing,
   advisory locking, `ensure_schema` DDL and `year_rows` need one Railway
   verification run before the routes go live. The read path is covered by
   the injected-reader API tests.
9. **Approved-mode note (D9)**: the new `/v3/reporting/sky-core/*` paths are
   not in `guard_dashboard_fallbacks`'s whitelist, so they pass through
   unaffected either way — the decision only matters once they must respect
   the approved-release perimeter.
11. **YTD totals now carry provenance** (found from the frontend validator
    during local preview): flow totals were emitted with empty
    `source_refs` while every available metric must be traceable to workbook
    cells. Stock totals were already fine — ``Latest`` copies the latest
    cell's refs. Fixed by propagating the union of the summed months' cell
    refs onto the YTD total ("a YTD sum is as provenanced as its summands");
    asserted in the projection tests.

12. **Layout follows the primes toggle convention** (found from the
    dashboard rendering during local preview): section headers and
    depth-0 rollup rows are never parents — their would-be children
    (every d1 statement row, and the of-which rows under total equity)
    render parentless at their own depth, so sections show as banners,
    grand totals as plain rows, and only detail subtotals group their
    leaves. Memo and control regions keep their own layout. Enforced in
    the taxonomy tests; the frontend validator was relaxed to the primes
    rule (parentless rows allowed at any depth) in the dashboard repo.

13. **Workbook control cells are raw text, never null** (found from the
    frontend validator): the `workbook` dict in each recomputed control
    carries exactly the cells that hold text — a blank workbook cell is
    omitted, and months without a document carry no `workbook` key at all
    (like gap/gap_pct/status). Both pinned in the projection tests. Note the
    intended disclosure on the TBD month: the recomputed Check 1 reads
    ``good`` (gap $1,135,571, 0.73% of equity) next to workbook cells that
    still read TBD/n/a — recomputed control vs the operator's not-yet-filled
    cells, not a bug.

14. **Personal identifiers redacted before publication**: the workbook's
    comments and cluster text attributed decisions to a named contributor
    and carried casual asides. The committed workbook was scrubbed in place
    (comments and shared-strings XML) before anything was published: the
    name became "the workbook maintainer", "his label" became "their
    label", the aside "at least I think" became "unconfirmed". Dated
    decision quotes are kept — they are the substance, now attributed to a
    role. A pre-existing reference to the same person exists in
    docs/PRD_financial_statement_reconciliation.md (already on main,
    outside this change).

10. **Cross-statement pinning limitation**: a pinned balance-sheet selection
    pins balance revisions only; each balance document records the income
    months it was validated against (`depends_on` + source manifest). Since
    both stores are append-only, replays stay honest, but a full
    cross-statement pin would need a combined selection token — revisit if
    the dashboard ever pins both tabs together.

15. **Slice 2: cash flow, from the 22 Dec 2026 workbook** (accounting-reference
    505f039; its cash-flow tab matches `Build/raw/skycore/cash flow tab
    grid.json` on every label and value cell, within $0.04). The census
    tables above describe the 11 Dec v1 workbook; the sidecar carries the
    current one. Findings:
    - **Estimate marking moved from red font to a light-red fill**
      (`FFF4CCCC`, the fill on the tab's own "Red cells = estimates"
      legend). Both now mark `quality: estimate`; red font survives on the
      SPK/GROVE "at that price" memos, whose notes say "Estimate".
      Measured 89 income, 40 balance and 22 cash-flow estimate cells in the workbook.
      The December 2025 Curve USDT cell BX16 adds one income estimate from
      accounting-reference 505f039, income/tab grid.json (90 in total).
    - The importer validates all three statements together before a single
      transaction publishes the release. A filtered repair cannot leave a
      different workbook in the other published months. Cross-sheet cash flow
      formulas, net income and cash movement use the same $2 tolerance.
    - **Leading minus**: SC-083's adjusted block has `=-BZ124`; the
      evaluator dropped a leading `-` and refused the import. Fixed.
    - **Check 1 sub-headings** ("From balances", "From the cash flow
      statement") stay in the control region; only a memo heading leaves it.
    - **Text tables are not lines**: rows whose month columns hold only
      words, and headings after the last figure (the cash flow's "What
      counts as cash" table), are skipped.
    - **A formula that reads another sheet is a derived leaf**, even when it
      also references rows of its own sheet ("Non-stable assets received
      (spent)" = minus the balance sheet change, less rows 7 and 28).
    - **Cash flow Check 1 is recomputed** in the projection: the change in
      the four balances (on-chain at month end, carried in the control rows)
      less the statement's net increase; tiers over the end-of-period
      balance as the workbook's. Nov 2026: $99.09, good.
    - No TBD cell is left: November's settlement posts are in (SC-024).
    - Line ids stay path-derived (§5): the income statement relayout (Net
      interest income first, Other income, the SC-083 block) renames many
      ids, so year selections mix id sets only across revisions, never
      within one.

Related contracts: [v3 financial reporting
API](../pipeline/financial-reporting-api.md), [financial reporting
PRD](../PRD_reporting_dashboard_financial_api.md), [approved dashboard
publications](approved-dashboard-publications.md), [entity
README](../../src/settle/revenue/entity/README.md), [Envio migration
playbook](../envio/MIGRATION_GUIDE.md).
