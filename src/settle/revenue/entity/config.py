"""Explicit supported scopes; configuration is part of every publication hash."""

import json
from importlib.resources import files
from pathlib import Path

import yaml

from ..verification import digest

SUPPORTED = ("grove", "skybase")


def load(prime):
    if prime not in SUPPORTED:
        raise ValueError("Entity reporting scope is not configured")
    raw = json.loads(files(__package__).joinpath(prime + ".json").read_text())
    venue_config = yaml.safe_load(
        (Path(__file__).resolve().parents[4] / "config" / (prime + ".yaml")).read_text()
    )
    raw["venue_configuration_hash"] = digest(venue_config)
    raw["venues"] = venue_config.get("venues", [])
    if raw.get("business_model") == "demand_only":
        if raw["venues"] or venue_config.get("ilk_bytes32") or venue_config.get("extra_ilks"):
            raise ValueError("Demand-only reporting cannot suppress allocator venues/debt")
        raw["gar_rules"] = venue_config.get("gar", {})
    if raw.get("monthly_income_snapshot"):
        from ..monthly_reports import parse

        source = json.loads(files(__package__).joinpath(raw["monthly_income_snapshot"]).read_text())
        if (
            source.get("prime") != prime
            or source.get("year") != 2026
            or source.get("schema_version") != "published-settlement-summaries.v1"
        ):
            raise ValueError("Monthly income source scope differs")
        parsed = [parse(source, r) for r in source["reports"]]
        if any(r["prime"] != prime or not r["month"].startswith("2026-") for r in parsed) or len(
            {r["month"] for r in parsed}
        ) != len(parsed):
            raise ValueError("Duplicate/foreign monthly income source")
        raw["monthly_income"] = {r["month"]: r for r in parsed}
        raw["monthly_income_revision"] = digest(source)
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


def capture_config(config):
    """Classification/expense changes must not invalidate raw chain captures."""
    return {**config, "revision": config.get("capture_revision", config["revision"])}


def expenses(prime):
    config = load(prime)
    name = config.get("expense_snapshot")
    if not name:
        return None
    result = json.loads(files(__package__).joinpath(name).read_text())
    if result["prime"] != prime or result["year"] != 2026:
        raise ValueError("Expense source belongs to a different prime/year")
    return result
