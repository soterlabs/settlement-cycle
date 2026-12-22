"""D-291: what a settlement report re-run added after its settlement is left out.

The Base rate is what Sky charged. The June and July 2026 reports were re-run
on 1 and 2 September 2026 with the rate formula that starts in August 2026;
settled months stand, so the re-run's additions leave the earning month's
Base rate. Nothing is owed, so Payable to Sky is unchanged and the amount
shows in the cash-flow gap, as on the Sheet.
"""

from decimal import Decimal

SOURCE = "https://github.com/soterlabs/accounting-reference/blob/505f039/Decisions.md"
DECISION = "accounting-reference:D-291"
# Statements built from the Sheet of 22 December 2026 carry the exclusion;
# earlier retained selections reproduce as they were approved.
SINCE = "2026-12-22"
MONTHS = {
    "spark": {"2026-06": "-53607.89", "2026-07": "-43705.50"},
    "grove": {"2026-07": "-39939.59"},
}


def months(prime):
    return {month: Decimal(value) for month, value in MONTHS.get(prime, {}).items()}


def applies(as_of):
    return str(as_of) >= SINCE


def policy_hash():
    from .verification import digest

    return digest(dict(decision=DECISION, source=SOURCE, since=SINCE, months=MONTHS))
