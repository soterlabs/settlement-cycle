"""Closing Sky ownership is separate from the month's income-sharing rule."""

from copy import deepcopy
from decimal import Decimal

from ...domain.sde import load_sde_table
from ..verification import canonical, digest
from .project import combine, known, signed


def validate_table(config, table):
    present = {e.venue_id for e in table.entries if e.prime_id == config["prime"]}
    if not set(config.get("expected_sde_venues", [])) <= present:
        raise ValueError("Required historical Sky ownership rules are missing")


def closing(config, native, cutoff):
    from .subscription_cash import attach

    table = load_sde_table()
    validate_table(config, table)
    revision = digest(canonical(table))
    if native.get("ownership_configuration_revision") != revision:
        raise ValueError("Closing ownership configuration differs from native sources")
    stocks, sky = {}, []
    specs = {v["id"]: v for v in config["venues"]}
    for vid, fact in native.get("positions", {}).items():
        gross = deepcopy(fact["closing"])
        entry = table.overlaps_venue(config["prime"], vid, cutoff, cutoff)
        if entry is None:
            stocks[vid] = attach(gross, fact, specs[vid])
            continue
        rule = canonical(entry)
        if specs[vid].get("lp_kind"):
            owned = known(reason="LP closing ownership requires a reviewed leg attribution")
            deduction = known(reason="LP Sky asset slice not reconstructed")
        elif entry.kind == "fixed":
            owned = known("0", recognition="closing_balance", refs=[revision])
            deduction = gross
        elif entry.kind == "capped" and gross["status"] == "available":
            value = Decimal(gross["value"])
            deduction = known(
                min(value, entry.cap_usd),
                recognition="closing_balance",
                refs=[revision, *gross["source_paths"]],
            )
            owned = combine([gross, signed(deduction, -1)])
        else:
            owned = known(reason="Capped closing ownership requires an observed gross stock")
            deduction = known(reason="Sky capped asset value unavailable")
        owned["recognition"] = deduction["recognition"] = "closing_balance"
        owned["closing_evidence"] = dict(gross=gross, sde_rule=rule, ownership_revision=revision)
        stocks[vid] = attach(owned, fact, specs[vid])
        sky.append(deduction)
    for entry in table.entries:
        if (
            entry.prime_id == config["prime"]
            and entry.venue_id in config.get("expected_sde_venues", [])
            and entry.is_active_on(cutoff)
            and entry.venue_id not in native.get("positions", {})
        ):
            sky.append(
                known(
                    reason="Active Sky-owned stock was not captured: " + entry.venue_id,
                    recognition="closing_balance",
                    refs=[revision],
                )
            )
    deduction = combine(sky) if sky else known("0", recognition="closing_balance", refs=[revision])
    deduction["recognition"] = "closing_balance"
    return stocks, deduction
