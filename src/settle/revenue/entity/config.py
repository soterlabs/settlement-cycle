"""Explicit supported scopes; configuration is part of every publication hash."""

import json
import re
from decimal import Decimal, InvalidOperation
from importlib.resources import files
from pathlib import Path

import yaml

from ..verification import digest

SUPPORTED = ("grove", "skybase", "keel", "osero", "obex")


def load(prime):
    if prime not in SUPPORTED:
        raise ValueError("Entity reporting scope is not configured")
    raw = json.loads(files(__package__).joinpath(prime + ".json").read_text())
    venue_config = yaml.safe_load(
        (Path(__file__).resolve().parents[4] / "config" / (prime + ".yaml")).read_text()
    )
    raw["venue_configuration_hash"] = digest(venue_config)
    # A typed reporting extension replaces the canonical venue with its ID
    # (reporting_prime admits that only for reporting-only venues).
    extended = {spec["id"] for spec in raw.get("extra_reporting_venues", [])}
    raw["venues"] = [
        v for v in venue_config.get("venues", []) if v["id"] not in extended
    ] + raw.get("extra_reporting_venues", [])
    if prime == "grove":
        from .chronicle import SOURCE_PATH
        from .funding_corrections import grove as grove_funding
        from .grove_demand import sources as grove_demand_sources
        from .grove_penalty import sources as grove_penalty_sources

        original = json.loads(SOURCE_PATH.read_text())
        raw["chronicle_source_hash"] = digest(original)
        raw["chronicle_paid"] = original["cp"]["subproxy"]
        raw["posted_demand"] = grove_demand_sources()
        raw["funding_corrections"] = grove_funding()
        raw["launch_penalties"] = grove_penalty_sources()
    if raw.get("business_model") == "demand_only":
        if raw["venues"] or venue_config.get("ilk_bytes32") or venue_config.get("extra_ilks"):
            raise ValueError("Demand-only reporting cannot suppress allocator venues/debt")
        raw["gar_rules"] = venue_config.get("gar", {})
        if prime == "skybase":
            from .gar import historical_sources

            raw["historical_gar"] = historical_sources()
    if raw.get("monthly_income_snapshot"):
        source = json.loads(files(__package__).joinpath(raw["monthly_income_snapshot"]).read_text())
        parsed = monthly_source(source, prime)
        raw["monthly_income"] = {r["month"]: r for r in parsed}
        raw["monthly_income_revision"] = digest(source)
    if prime == "skybase":
        from .posted_demand import skybase as posted_skybase

        raw["posted_income"] = posted_skybase(raw.get("monthly_income", {}), raw["historical_gar"])
    if prime in {"keel", "obex"}:
        from .posted_demand import corrected_demand

        raw["posted_demand"] = corrected_demand(prime)
    if raw.get("direct_gar"):
        from .gar import sources

        if prime != "skybase" or raw["direct_gar"]["from"] != raw["gar_rules"].get("until"):
            raise ValueError("Direct GAR must begin where Skybase MSC GAR ends")
        raw["gar_sources"] = sources(raw)
    if raw.get("services_income_snapshot"):
        from .osero import services_source

        raw["services_income"] = services_source(
            json.loads(files(__package__).joinpath(raw["services_income_snapshot"]).read_text()),
            raw,
        )
    raw["income_payers"] = [
        dict(payer=p["payer"].lower(), token=p["token"].lower(), chain=p["chain"], venue=v["id"])
        for v in raw["venues"]
        for p in v.get("cash_distributions", [])
    ]
    raw["capture_revision"] = digest(
        dict(
            schema="entity-capture.v1",
            prime=prime,
            venue_configuration_hash=raw["venue_configuration_hash"],
            wallets=raw["wallets"],
            tokens=raw["tokens"],
            savings=raw["savings"],
        )
    )
    # Wallets and token roles are explicitly reviewed, not guessed from labels.
    raw["revision"] = digest(raw)
    return raw


def reporting_prime(prime, config):
    """Typed reporting extensions, without changing canonical MSC configuration."""
    from dataclasses import replace

    from ...domain.pricing import PricingCategory
    from ...domain.primes import Address, CashDistributionSource, Chain, Token, Venue
    from ...domain.venue_views import VenueView

    extra = []
    canonical = {v.id: v for v in prime.venues}
    # A canonical venue may also be listed here only when MSC itself tracks it
    # as reporting-only on the same chain and token: the typed reporting
    # extension then replaces it, so reporting sees one venue, unchanged.
    upgraded = set()
    for spec in config.get("extra_reporting_venues", []):
        base = canonical.get(spec["id"])
        if base is not None and (
            base.settles
            or not base.reporting_view.enabled
            or base.chain.value != spec["chain"]
            or base.token.address.hex.lower() != spec["token"]["address"].lower()
        ):
            raise ValueError("Unreviewed reporting-only vault extension")
        if base is not None:
            upgraded.add(spec["id"])
    seen = {v.id for v in prime.venues} - upgraded
    for spec in config.get("extra_reporting_venues", []):
        chain = spec["chain"]
        if (
            spec["id"] in seen
            or spec.get("settlement") != {"enabled": False, "method": "existing"}
            or spec.get("reporting") != {"enabled": True, "method": "existing"}
            or spec.get("holder_override") not in config["wallets"].get(chain, {})
            or spec.get("event_source") != "hypersync"
        ):
            raise ValueError("Unreviewed reporting-only vault extension")
        category = spec["pricing_category"]
        if category == "B":
            if spec.get("erc4626_cash_flows") is not True or not spec.get("underlying"):
                raise ValueError("Unreviewed reporting-only vault extension")
        elif category == "A":
            metadata = config["tokens"].get(chain, {}).get(spec["token"]["address"], {})
            if (
                spec.get("direct_currency_holding") is not True
                or spec.get("erc4626_cash_flows")
                or spec.get("underlying")
                or metadata.get("symbol") != "USDG"
                or metadata.get("cash") is not False
                or metadata.get("decimals") != spec["token"]["decimals"]
                or spec["token"]["symbol"] != metadata["symbol"]
                or spec["id"] not in config.get("distribution_income_venues", [])
                or not spec.get("cash_distributions")
            ):
                raise ValueError("Unreviewed reporting-only currency holding")
        else:
            raise ValueError("Unreviewed reporting-only pricing method")
        seen.add(spec["id"])
        extra.append(
            Venue(
                id=spec["id"],
                chain=Chain(chain),
                label=spec["label"],
                token=Token.from_dict(Chain(chain), spec["token"]),
                underlying=Token.from_dict(Chain(chain), spec["underlying"])
                if category == "B"
                else None,
                pricing_category=PricingCategory(spec["pricing_category"]),
                event_source="hypersync",
                erc4626_cash_flows=category == "B",
                cash_distributions=[
                    CashDistributionSource(
                        payer=Address.from_str(d["payer"]),
                        token=Address.from_str(d["token"]),
                        chain=Chain(d["chain"]),
                    )
                    for d in spec.get("cash_distributions", [])
                ],
                holder_override=Address.from_str(spec["holder_override"]),
                settlement_enabled=False,
                settlement_view=VenueView(enabled=False),
            )
        )
    venues = [*(v for v in prime.venues if v.id not in upgraded), *extra]
    exact = config.get("exact_cash_capital_venues", [])
    if len(set(exact)) != len(exact) or not set(exact) <= {v.id for v in venues}:
        raise ValueError("Reporting cash-capital opt-ins must identify unique configured vaults")
    for v in venues:
        if v.id in exact and (
            str(v.pricing_category) != "B"
            or v.async_allocation is not None
            or v.share_burn_destinations
            or v.sky_savings_token
            or v.centrifuge_vault is not None
            or v.underlying is None
            or v.event_source != "hypersync"
        ):
            raise ValueError("Reporting cash-capital opt-in requires a synchronous ERC4626 vault")
    venues = [replace(v, erc4626_cash_flows=True) if v.id in exact else v for v in venues]
    curve = config.get("exact_curve_capital_venues", [])
    if len(set(curve)) != len(curve) or not set(curve) <= {v.id for v in venues}:
        raise ValueError("Reporting Curve-capital opt-ins must identify unique configured pools")
    for v in venues:
        if v.id in curve and (
            str(v.chain) != "ethereum"
            or str(v.pricing_category) != "F"
            or v.lp_kind != "curve_stableswap"
            or v.event_source != "hypersync"
        ):
            raise ValueError("Reporting Curve-capital opt-in requires an Ethereum stable pool")
    return replace(prime, venues=venues) if extra or exact else prime


def capture_config(config):
    """Classification/expense changes must not invalidate raw chain captures."""
    return {**config, "revision": config.get("capture_revision", config["revision"])}


def expenses(prime, *, original=False, sky_paid=True):
    config = load(prime)
    name = config.get("expense_snapshot")
    if not name:
        return None
    result = json.loads(files(__package__).joinpath(name).read_text())
    validate_expenses(result, prime)
    if not original and prime in {"grove", "osero"}:
        from ..november_expenses import supplement
        from .sky_paid_costs import apply as sky_paid_costs

        result = supplement(result)
        return validate_expenses(sky_paid_costs(result) if sky_paid else result, prime)
    if prime == "skybase":
        # Sky Frontier-funded marketing is outside the entity's expense scope.
        lookup = {r["id"]: r for r in result["lines"]}
        for month in sorted(lookup["expenses.marketing"]["values"]):
            if month <= "2026-09":
                lookup["expenses.marketing"]["values"][month] = "0"
            for key in ("expenses.operating", "expenses.total"):
                children = (
                    [
                        "expenses.operating",
                        "expenses.incentives",
                        "expenses.distribution",
                        "expenses.other",
                    ]
                    if key == "expenses.total"
                    else [r["id"] for r in result["lines"] if r["parent"] == key]
                )
                values = [lookup[k]["values"][month] for k in children]
                lookup[key]["values"][month] = (
                    str(sum((Decimal(v) for v in values), Decimal(0)))
                    if all(v is not None for v in values)
                    else None
                )
        result["accounting_policy"] = "skybase-sky-funded-marketing-excluded-through-2026-09.v1"
    return result


def monthly_source(source, prime):
    from ..monthly_reports import parse

    if (
        source.get("prime") != prime
        or source.get("year") != 2026
        or source.get("schema_version") != "published-settlement-summaries.v1"
        or source.get("repository") != "soterlabs/settlement-reports"
        or not re.fullmatch(r"[0-9a-f]{40}", source.get("commit", ""))
    ):
        raise ValueError("Monthly income source scope/repository differs")
    parsed = [parse(source, r) for r in source["reports"]]
    if any(r["prime"] != prime or not r["month"].startswith("2026-") for r in parsed) or len(
        {r["month"] for r in parsed}
    ) != len(parsed):
        raise ValueError("Duplicate/foreign monthly income source")
    return parsed


def validate_expenses(data, prime):
    if (
        data.get("schema_version") != 1
        or data.get("prime") != prime
        or data.get("year") != 2026
        or data.get("currency") != "USD"
        or data.get("quality") != "estimate"
        or data.get("status") != "provisional_unverified"
        or data.get("source", {}).get("sheet") != prime.capitalize()
        or not re.fullmatch(r"[0-9a-f]{64}", data.get("source", {}).get("sha256", ""))
    ):
        raise ValueError("Expense source identity/quality differs")
    lines = data["lines"]
    lookup = {r["id"]: r for r in lines}
    roots = ["expenses.operating", "expenses.incentives", "expenses.distribution", "expenses.other"]
    months = {f"2026-{m:02}" for m in range(1, 13)}
    if (
        len(lookup) != len(lines)
        or len(lines) != 22
        or set(r["source_row"] for r in lines) != set(range(6, 28))
        or not set([*roots, "expenses.total"]) <= lookup.keys()
    ):
        raise ValueError("Expense hierarchy/worksheet rows differ")
    for r in lines:
        if set(r["values"]) != months:
            raise ValueError("Expense months differ")
        parent = r["parent"]
        seen = {r["id"]}
        while parent:
            if parent not in lookup or parent in seen:
                raise ValueError("Expense hierarchy is cyclic or has a missing parent")
            seen.add(parent)
            parent = lookup[parent]["parent"]
        for value in r["values"].values():
            try:
                valid = value is None or (isinstance(value, str) and Decimal(value).is_finite())
            except InvalidOperation:
                valid = False
            if not valid:
                raise ValueError("Expense amount is not a finite decimal")
    # Validate all leaf amounts before arithmetic on any parent.
    for r in lines:
        children = (
            roots
            if r["id"] == "expenses.total"
            else [x["id"] for x in lines if x["parent"] == r["id"]]
        )
        if children:
            for m in months:
                values = [lookup[k]["values"][m] for k in children]
                if all(v is not None for v in values):
                    if r["values"][m] is None or abs(
                        sum(Decimal(v) for v in values) - Decimal(r["values"][m])
                    ) > Decimal(".01"):
                        raise ValueError("Expense subtotal control differs")
    return data
