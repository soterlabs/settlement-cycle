"""Reporting-only receipt-period accrual (D-091/093/095), never MSC inputs.

A payment covers UTC days [previous payment, payment). Same-day transfers
form one payment. A later receipt can finalize an earlier reporting month;
an unobserved next payment is missing data, never an assumed zero/prepayment.
"""

from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, localcontext

from .verification import digest

FIRST_HELD = {"pyusd": date(2025, 8, 11), "rlusd": date(2026, 8, 27)}
BASIS = "issuer_observed_payment_period_daily_accrual.v1"


def allocate(program, start, end, payments, *, observed_through):
    first = FIRST_HELD[program]
    grouped = defaultdict(Decimal)
    for p in payments:
        day = date.fromisoformat(p["date"])
        value = Decimal(p["amount"])
        if not value.is_finite() or value < 0 or day < first or day > observed_through:
            raise ValueError("Invalid issuer payment")
        grouped[day] += value
    end_exclusive = end + timedelta(days=1)
    earned = received = opening_due = closing_due = Decimal(0)
    previous = first
    periods = []
    with localcontext() as ctx:
        ctx.prec = 100
        for day, value in sorted(grouped.items()):
            if day <= previous:
                raise ValueError("Issuer payment has no earning days")
            days = (day - previous).days
            overlap = max(0, (min(day, end_exclusive) - max(previous, start)).days)
            part = value * overlap / days
            earned += part
            if start <= day <= end:
                received += value
            if day >= start and previous < start:
                opening_due += value * (min(day, start) - previous).days / days
            if day > end and previous < end_exclusive:
                closing_due += value * (min(day, end_exclusive) - previous).days / days
            if overlap:
                periods.append(dict(start=str(previous), end_exclusive=str(day), amount=str(value), period_income=str(part)))
            previous = day
        complete = end_exclusive <= first or previous >= end_exclusive
    return dict(status="available" if complete else "partial", value=str(earned),
                recognition="accrual", quality="estimate", basis=BASIS, program=program,
                period_start=str(start), period_end=str(end), observed_through=str(observed_through),
                finalized_through=str(previous - timedelta(days=1)),
                period_receipts_usd=str(received), receivable_inferred=True,
                opening_receivable_usd=str(opening_due) if complete else None,
                closing_receivable_usd=str(closing_due) if complete else None,
                periods=periods, payment_digest=digest(payments),
                reason=None if complete else "Next issuer payment has not arrived; remaining earning days are unavailable")


def collect(source, venue):
    """Fetch only authenticated issuer transfers; formula accrual is an audit control."""
    from ..extract.hypersync import _DEFAULT_LOG_FIELDS
    from ..extract.hypersync_store import _reorg_margin
    from ..extract.transfer_logs import TRANSFER_TOPIC0
    from .spark_onchain import certified_boundary, fetch_logs, topic
    from .spark_reconciliation import unique

    program = venue.incentive["program"]
    first = FIRST_HELD[program]
    observed = datetime.now(UTC).date() - timedelta(days=1)
    if source.period.end > observed:
        raise ValueError("Issuer observation requires completed UTC days")
    if source.period.end < first:
        return allocate(program, source.period.start, source.period.end, [], observed_through=observed)
    lo = certified_boundary("ethereum", first - timedelta(days=1), _reorg_margin()) + 1
    hi = certified_boundary("ethereum", observed, _reorg_margin())
    selections = [dict(address=[r["token"]], topics=[[TRANSFER_TOPIC0], [topic(r["payer"])], [topic(r["recipient"])]])
                  for r in venue.incentive["receipt_sources"]]
    logs = unique(fetch_logs("ethereum", selections, lo, hi,
                             log_fields=[*_DEFAULT_LOG_FIELDS, "transaction_hash"], max_num_logs=100000))
    payments = [dict(date=str(datetime.fromtimestamp(r.block_time, UTC).date()),
                     amount=str(Decimal(int(r.data, 16)) / 10**venue.token.decimals),
                     tx=r.transaction_hash, log_index=r.log_index, block=r.block_number) for r in logs]
    result = allocate(program, source.period.start, source.period.end, payments, observed_through=observed)
    result["payments"] = payments
    result["observation_block"] = hi
    return result
