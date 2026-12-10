# PRD — Approved financial statement publications

Financials should show a reviewed snapshot of each prime's statements. Reporting jobs continue to calculate candidates as inputs arrive. A data change reaches Financials after a teammate reviews the exact JSON changes in a settlement-cycle pull request and the approved release is deployed.

## First release

- Capture the existing live 2026 income, cash flow and balance sheet projections for Spark, Grove, Skybase, Osero, Obex and Keel. Keep the report cutoffs, provenance, coverage, estimates and Spark's exact expense input. Reconciliation derives from the pinned statements. The dashboard's current renderer and CSV contract continue to use the same bytes and composition rules.
- Keep this work on a branch from main ahead of PR #324. Record a frozen baseline before generating a candidate for #324. No reporting replay or production activation is needed for review of this PR.
- Commit a manifest for each release and a pointer to the active manifest. Store the JSON by its SHA-256 so revisions can reuse unchanged reports, historical exports can be reproduced and rollback can restore a previous manifest through a pull request.

## Review and delivery

1. A maintainer captures immutable candidates from the reporting worker's retained database. The tool writes JSON and a readable manifest. CI validates every scope, checks the hashes and identities, verifies release history is append-only, and lists changed cells with their period, amount and coverage. Spark expense source cells are included in the review.
2. Require approval on main before enabling approved mode in Railway. The activation checklist includes repository rules and a full review of this baseline. The running API serves the approved files from its image. The candidate worker keeps writing to its own publication tables. The API resolves release metadata at startup from the deployed Git commit, outside request handling, and fails startup if the approved files or revision cannot be verified.
3. The release revision is the settlement-cycle Git commit that added the immutable release manifest. A code-only deploy keeps the release revision. The API exposes it alongside the payload checksum used by existing clients, and accepts it as a statement selector. Historical approved releases stay addressable. Reverting the active pointer restores the earlier release and its ID.
4. Production dashboard latest reads and fallback paths must stay within the approved release. Existing pre-cutover pinned exports are supported by their immutable checksums within the historical cutoff. A dashboard deployment is unnecessary for a new data release. Rollout verification covers normal and pinned reads, reconciliation, CSV, a newer unapproved candidate and a pointer rollback.

## Boundaries

Keep MSC and settlement calculations untouched. Calculations, historical replay and candidate generation are independent of release approval. A dashboard renderer change that affects presentation of financial values needs its own review. The dashboard's experimental margins calculation is outside this statement release and is unavailable in approved mode until it has an approved payload.

## Maintainer workflow

Run `python scripts/approved_dashboard_release.py stage` from a branch made from current main with read-only access to the retained reporting database. It captures all 18 scopes in one repeatable-read transaction. Inspect the “Approved dashboard data” CI run. Its downloadable artifact contains a before/after cell diff and CSV checksums rendered with the dashboard code. Commit the candidate files on the PR branch and ask for review. A calculation PR without an active manifest change leaves Financials on the same release.

For rollback, run `python scripts/approved_dashboard_release.py rollback <manifest-checksum>` on a fresh branch and submit the pointer change for review. The previous Git release SHA will become active again. Use squash merges so a release has one first-parent commit. Keep a release to one new manifest per PR. Manifest and statement files are immutable after merge.

### Rollout checklist after teammate approval

1. Configure a main ruleset requiring pull requests, at least one reviewer, dismissal of stale approvals, resolution of conversations, and the Approved dashboard data `verify` check with the branch up to date. Restrict bypass and require squash merges. Confirm via GitHub before enabling approved mode. Railway should deploy only from main after checks pass.
2. Merge the reviewed baseline. Set `SETTLE_APPROVED_DASHBOARD=1` for `settle-api` and deploy that main commit. Startup verifies the deployed commit is on main and resolves the new manifest's origin SHA through GitHub. Previous release SHAs are carried forward in the index. The worker's in-process reader remains in candidate mode.
3. Restart the dashboard service once to clear any retained responses from before cutover. Verify all primes against the reviewed baseline and download a pinned CSV. Check the release SHA and an old artifact checksum. New data releases do not need this dashboard restart.
4. Only then rebase PR #324, stage its candidate release and inspect its cell changes.

The core statement fallback routes for 2026 serve only selections available in the approved release. The expense and margins fallback routes cannot publish mutable amounts in approved mode. The balance sheet residual and reconciliation percentages are verified using the dashboard's derived calculations. Historical legacy content-addressed dashboard URLs are limited to publications at or before each scope's baseline timestamp. A legacy raw statement URL without a dashboard checksum is outside this compatibility contract. The committed payloads are byte-for-byte copies of the existing public reporting API responses. The dashboard password continues to gate the UI.
