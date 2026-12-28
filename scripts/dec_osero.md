# Osero

Use the September unpaid expense balance, accrue operating costs and
subtract outside payments. D-168 includes the inferred Stablewatch
DevCo perimeter. The ledger proves transfers, not the underlying invoices.
November's 478,771.66 paid leaves 60,976.91 prepaid under D-215, shown in
Other assets > Prepaid expenses as on the Sheet (``oa.pre``), not in "Other".
D-277 records 348.799234 of swap costs. Deduct net venue inflows only
once and price O3 and O4 by convertToAssets on all shares (D-122).
Roll retained earnings from September with the adjusted monthly income.
Reclassify the reviewed 217,500 of pre-July funding from retained earnings
to capital under D-221, shown in Contributed capital > Other contributions
from July, as on the Sheet (``cc.oth``, D-048). The classification is provisional and total equity
is unchanged by that reclassification. The August 2.157144 in unidentified
small transfers is left unresolved. Verify the DevCo perimeter before use.

Run PYTHONPATH=src python -m scripts.dec_osero from the repository root.
Add a git ref (PYTHONPATH=src python -m scripts.dec_osero HEAD) to stage the
statements, replayed from the baseline release.
This is a historical calculation on the pinned December baseline and
accounting-reference 3f86bfc5. CSV changes are relative to the published
known amounts. Missing source data stays provisional. Only the local
check CSV is written. No updates to production jobs or approved releases.
