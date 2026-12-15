"""D-251 Maple cash paid directly to the ALM, outside syrupUSDC's share return."""

from datetime import UTC, datetime

from .cash_flow.reviewed import reviewed_events

EVENT = "ethereum:0xe8e9fa97ba936198cb147decccb93e24852503d25240f82f4bfc3612800eebed:724"
METRIC = "investment.venue.maple_direct_usdc"


def monthly(cutoff):
    row = next(
        r for r in reviewed_events()["records"]
        if f"{r['chain']}:{r['tx_hash']}:{r['log_index']}" == EVENT
    )
    paid = datetime.fromtimestamp(row["timestamp"], UTC).date().isoformat()
    if paid[:7] == cutoff[:7] and paid <= cutoff:
        return dict(
            status="available", quality="supported", value=row["amount_usd"],
            basis="D-251: Maple cash outside vault share return recognized on receipt",
            source_paths=[EVENT],
        )
    return None
