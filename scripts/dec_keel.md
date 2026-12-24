# Keel

Audit the actual send against the executed spell month, then compare the
cumulative unpaid accrual with the balance sheet. The reference uses
whole-USDS instructions. After the last true-ups, the difference between
the November send instruction and the rolling accrual is -0.97.
Both local checks already balance. Preserve precision and do not post a
rounding expense. The comparison covers March through November, the
income window used by the reference.

Run PYTHONPATH=src python -m scripts.dec_keel from the repository root.
This is a historical calculation on the pinned December baseline and
accounting-reference 3f86bfc5. CSV changes are relative to the published
known amounts. Missing source data stays provisional. Only the local
check CSV is written. No updates to production jobs or approved releases.
