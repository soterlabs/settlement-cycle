"""Pure checks over observed state and separately supplied accounting witnesses.

A missing witness never becomes a zero or an inferred booking. Amounts are
integer raw units (transfers/cash) or Decimal USD (position/funding checks).
"""

from collections import Counter, defaultdict
from decimal import Decimal, localcontext

SECTIONS = ("transfers", "cash", "bookings", "positions", "funding")


def number(value):
    value = Decimal(str(value))
    if not value.is_finite():
        raise ValueError("Non-finite monitoring amount")
    return value


def section(rows, complete, reason=None, *, applicable=True):
    states = {r["status"] for r in rows}
    complete = (complete and "unavailable" not in states) if applicable else True
    status = (
        "not_applicable"
        if not applicable
        else "exception"
        if "exception" in states
        else "unavailable"
        if not complete or "unavailable" in states
        else "pass"
    )
    return {
        "status": status,
        "complete": complete,
        "reason": reason,
        "count": len(rows),
        "rows": rows,
    }


def evaluate(capture, accounting):
    with localcontext() as context:
        context.prec = 100
        return _evaluate(capture, accounting)


def _evaluate(capture, accounting):
    accounting = accounting or {}
    complete = capture["complete"]
    events = capture["events"]
    evidence = defaultdict(list)
    for row in accounting.get("bookings", []):
        evidence[row["event_id"]].append(row)
    trows, brows = [], []
    owners = {
        (chain, wallet) for chain, wallets in capture["wallets"].items() for wallet in wallets
    }
    duplicate_ids = Counter(r["booking_id"] for r in accounting.get("bookings", []))
    for event in events:
        claims = evidence.get(event["event_id"], [])
        reasons = []
        if not claims:
            reasons.append("No accounting witness for this event")
        elif any(r["category"] == "unclassified" for r in claims):
            reasons.append("Accounting explicitly marks this event unclassified")
        base = {**event, "booking_references": [r["booking_id"] for r in claims]}
        trows.append({**base, "status": "exception" if reasons else "pass", "reasons": reasons})
        problems = []
        if claims:
            if any(r["category"] == "unclassified" for r in claims):
                problems.append("Booking classification unresolved")
            if (
                (event.get("chain"), event.get("from")) in owners
                and (event.get("chain"), event.get("to")) in owners
                and any(r["is_income"] for r in claims)
            ):
                problems.append("Transfer between monitored wallets recorded as income")
            if sum(int(r["amount_raw"]) for r in claims) != int(event["amount_raw"]):
                problems.append("Booking allocations do not equal observed event amount")
            if any(duplicate_ids[r["booking_id"]] > 1 for r in claims):
                problems.append("Booking identity repeated")
            if any(
                r["category"] in ("internal", "principal", "debt") and r["is_income"]
                for r in claims
            ):
                problems.append("Capital/internal transfer recorded as income")
        brows.append(
            {
                **base,
                "status": "exception" if problems else "pass" if claims else "unavailable",
                "reasons": problems or ([] if claims else ["Missing accounting evidence"]),
            }
        )
    observed = {r["event_id"] for r in events}
    for identity in evidence:
        if identity not in observed:
            brows.append(
                {
                    "event_id": identity,
                    "status": "exception" if complete else "unavailable",
                    "reasons": ["Booking has no matching event in this daily ALM scope"],
                }
            )

    idle = {r["identity"]: r for r in accounting.get("idle_balances", [])}
    crows = []
    for row in capture["cash"]:
        result = dict(row)
        if row.get("opening_raw") is None or row.get("closing_raw") is None:
            result.update(status="unavailable", reason="Independent balance read unavailable")
        else:
            delta = (
                int(row["closing_raw"]) - int(row["opening_raw"]) - int(row["net_transfers_raw"])
            )
            witness = idle.get(row["identity"])
            result["balance_residual_raw"] = str(delta)
            result["balance_status"] = "pass" if delta == 0 else "exception"
            if witness is None:
                result.update(
                    status="exception" if delta else "unavailable",
                    reason="Accounting idle balance unavailable",
                )
            else:
                mismatch = int(row["closing_raw"]) - int(witness["amount_raw"])
                result.update(
                    accounting_residual_raw=str(mismatch),
                    status="exception" if delta or mismatch else "pass",
                )
        crows.append(result)

    observed_cash = {r["identity"] for r in capture["cash"]}
    for identity in sorted(idle.keys() - observed_cash):
        crows.append(
            {
                "identity": identity,
                "status": "exception" if complete else "unavailable",
                "reason": "Accounting idle balance has no independent observation",
            }
        )

    prows = []
    for row in accounting.get("positions", []):
        expected = (
            number(row["opening_usd"])
            + number(row["deposits_usd"])
            - number(row["withdrawals_usd"])
            + number(row["retained_income_usd"])
            + number(row["valuation_change_usd"])
        )
        residual = number(row["closing_usd"]) - expected
        prows.append(
            {
                **row,
                "residual_usd": str(residual),
                "status": "pass" if abs(residual) <= number(row["tolerance_usd"]) else "exception",
            }
        )
    frows = []
    for row in accounting.get("funding", []):
        subtotal = sum((number(v["cost_usd"]) for v in row["allocations"]), Decimal(0))
        adjustments = sum((number(v["amount_usd"]) for v in row["adjustments"]), Decimal(0))
        residual = number(row["total_funding_cost_usd"]) - subtotal - adjustments
        frows.append(
            {
                **row,
                "allocation_cost_usd": str(subtotal),
                "adjustments_usd": str(adjustments),
                "residual_usd": str(residual),
                "status": "pass" if abs(residual) <= number(row["tolerance_usd"]) else "exception",
            }
        )
    scope = bool(capture["wallets"])
    return {
        "transfers": section(trows, complete, applicable=scope),
        "cash": section(
            crows,
            complete and bool(crows),
            applicable=scope,
            reason="Non-rebasing configured stablecoins only; includes zero-activity balances",
        ),
        "bookings": section(
            brows, complete and accounting.get("bookings_complete", False), applicable=scope
        ),
        "positions": section(
            prows,
            accounting.get("positions_complete", False) and bool(prows),
            "Requires independent position roll-forward witnesses; residual-derived income is not independent",
        ),
        "funding": section(
            frows,
            accounting.get("funding_complete", False) and bool(frows),
            "Requires matched-scope funding totals, allocation costs and signed adjustments",
        ),
    }


def validate_evidence(doc, prime, cutoff, capture):
    """Private producer contract: tied to the exact observation set and policy."""
    from ..revenue.verification import digest

    if (
        doc.get("prime") != prime
        or doc.get("cutoff") != str(cutoff)
        or doc.get("capture_hash") != digest(capture)
        or not doc.get("source_revision")
        or not doc.get("policy_version")
    ):
        raise ValueError("Accounting evidence must bind prime, cutoff, capture and policy")
    allowed = {"income", "principal", "internal", "debt", "expense", "excluded", "unclassified"}
    for field in ("bookings_complete", "positions_complete", "funding_complete"):
        if field in doc and type(doc[field]) is not bool:
            raise ValueError("Completeness must be a boolean")
    for row in doc.get("bookings", []):
        if (
            row.get("category") not in allowed
            or not row.get("booking_id")
            or not row.get("event_id")
            or type(row.get("is_income")) is not bool
            or not row.get("reason")
            or not str(row.get("amount_raw", "")).isdigit()
        ):
            raise ValueError("Invalid booking witness")
    for row in doc.get("idle_balances", []):
        if not row.get("identity") or not str(row.get("amount_raw", "")).isdigit():
            raise ValueError("Invalid idle witness")
    if len({r["identity"] for r in doc.get("idle_balances", [])}) != len(
        doc.get("idle_balances", [])
    ):
        raise ValueError("Duplicate idle witness")
    for kind in ("positions", "funding"):
        rows = doc.get(kind, [])
        if doc.get(kind + "_complete") and not rows:
            raise ValueError("Empty financial scope cannot be certified complete")
        ids = [r["id"] for r in rows]
        if doc.get(kind + "_complete") and set(doc.get(kind + "_expected_ids", [])) != set(ids):
            raise ValueError("Financial witness rows must match declared complete scope")
        if len(set(ids)) != len(ids):
            raise ValueError("Duplicate financial scope")
        for row in rows:
            if not row.get("independent_source") or not row.get("accounting_source"):
                raise ValueError("Independent and accounting witnesses required")
            if row["independent_source"] == row["accounting_source"]:
                raise ValueError("Self-reconciliation is not independent")
            if number(row["tolerance_usd"]) < 0:
                raise ValueError("Negative tolerance")
            if kind == "funding":
                for members, key in (
                    (row["allocations"], "venue_id"),
                    (row["adjustments"], "reason"),
                ):
                    if len({m[key] for m in members}) != len(members):
                        raise ValueError("Duplicate funding member")
    evaluate(capture, doc)  # Reject missing/non-numeric arithmetic fields before storage.
