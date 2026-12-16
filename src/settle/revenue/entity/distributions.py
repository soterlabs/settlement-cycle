"""Actual configured stablecoin distributions, distinct from principal relays."""

from datetime import date, timedelta
from decimal import Decimal, localcontext

from ...compute._helpers import cum_at_or_before
from ..verification import canonical, digest
from .project import known


def collect(prime, venue, period, pins, balance_source, config):
    if not venue.cash_distributions:
        raise ValueError("Distribution venue has no reviewed payer")
    total, evidence = Decimal(0), []
    seen = set()
    with localcontext() as context:
        context.prec = 100
        for spec in venue.cash_distributions:
            chain = spec.chain or venue.chain
            identity = str(chain), spec.payer.hex, spec.token.hex
            token = config["tokens"].get(str(chain), {}).get(spec.token.hex, {})
            if identity in seen or token.get("symbol") not in {
                "USDC",
                "USDS",
                "USDT",
                "DAI",
                "USDG",
            }:
                raise ValueError("Duplicate or unpriced distribution source")
            seen.add(identity)
            if chain not in prime.alm or str(chain) not in pins:
                raise ValueError("Distribution chain holder/boundary missing")
            frame = balance_source.directed_inflow_timeseries(
                chain=str(chain),
                token=spec.token.value,
                from_addr=spec.payer.value,
                to_addr=prime.alm[chain].value,
                start=prime.start_date,
                pin_block=pins[str(chain)]["closing"],
            )
            if not frame.empty and (
                frame["cum_inflow"].min() < 0 or not frame["cum_inflow"].is_monotonic_increasing
            ):
                raise ValueError("Invalid cumulative distribution history")
            value = cum_at_or_before(frame, "cum_inflow", period.end) - cum_at_or_before(
                frame, "cum_inflow", period.start - timedelta(days=1)
            )
            if value < 0:
                raise ValueError("Negative distribution receipt")
            total += value
            evidence.append(
                dict(
                    chain=str(chain),
                    payer=spec.payer.hex,
                    token=spec.token.hex,
                    owner=prime.alm[chain].hex,
                    block=pins[str(chain)]["closing"],
                    normalized_transfers=canonical(frame.to_dict("records")),
                )
            )
    result = known(total, recognition="receipt", refs=[config["revision"], digest(evidence)])
    result["basis"] = "actual_configured_distribution_payer_receipts_excluding_principal_relay"
    result["evidence"] = evidence
    return result


def principal(venue, day, facility=None):
    schedule = venue.notional_principal_usd
    if not schedule or sorted(schedule, key=lambda x: x.start_date) != list(schedule):
        raise ValueError("Distribution-only facility requires a dated principal schedule")
    if len({s.start_date for s in schedule}) != len(schedule) or any(
        s.amount < 0 for s in schedule
    ):
        raise ValueError("Invalid facility principal schedule")
    amounts = {s.start_date: s.amount for s in schedule}
    funding = {}
    for movement in (facility or {}).get("movements", {}).values():
        if movement["kind"] == "funding":
            effective = date.fromisoformat(movement["date"])
            funding[effective] = funding.get(effective, Decimal(0)) + Decimal(movement["amount"])
    for effective, increase in sorted(funding.items()):
        previous = max((d for d in amounts if d < effective), default=None)
        funded = amounts.get(previous, Decimal(0)) + increase
        # The same funding may already be included in the shared MSC schedule.
        if effective in amounts and amounts[effective] != funded:
            raise ValueError("Reviewed funding disagrees with the facility principal schedule")
        amounts[effective] = funded
    latest = max((d for d in amounts if d <= day), default=None)
    return amounts.get(latest, Decimal(0))


def classify_cash(event, facility):
    movement = facility["movements"].get(event["source_event_id"])
    if movement is None:
        return
    if (
        event["date"] != movement["date"]
        or event["token"] != facility["token"]
        or event["from"] != facility["sender"]
        or event["to"] != facility["relay"]
        or Decimal(event["amount_usd"]) != -Decimal(movement["amount"])
    ):
        raise ValueError("Reviewed facility movement differs from the captured transfer")
    line, reason = {
        "funding": ("allocation-changes", "Reviewed Warehouse principal funding"),
        "expense": ("expenses-paid", "Reviewed non-principal payment to Galaxy"),
        "deposit": ("investments", "Reviewed refundable deposit with Galaxy, outstanding until refund"),
    }[movement["kind"]]
    event.update(
        line_id=line, quality="supported", reason=reason, classification_source=facility["source"]
    )
