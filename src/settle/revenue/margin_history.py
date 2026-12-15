"""Reporting-only EOD allocation and funding stocks. Never infer balances from P&L."""

from datetime import date
from decimal import Decimal as D
from decimal import localcontext
from functools import lru_cache

from ..domain.config import load_prime_by_id
from ..domain.sde import load_sde_table
from ..normalize.positions import _uniswap_v3_value
from ..normalize.sources.uniswap_v3 import RPCUniswapV3PositionSource
from . import anchorage_principal, balance_sheet_accounting
from . import balance_sheet_sources as stocks
from . import margin_balances as model
from .entity import config, distributions
from .entity.required_source import RequiredSource
from .margin_balance_job import daily_row, supplement, universe
from .spark_onchain import certified_boundary
from .verification import digest

POLICY = "prime-margin-balances.daily-eod.v2"
PRIMES = ("spark", "grove", "obex", "osero")
SATELLITES = {r[0] for r in stocks.EXTRA_SAVINGS}


HISTORY_END = date(2026, 11, 30)


@lru_cache
def entity(prime):
    cfg = config.load(prime)
    book = config.reporting_prime(load_prime_by_id(prime), cfg)
    excluded = set(
        cfg["cash_venue_ids"] + cfg["noncash_venues"] + cfg.get("cash_equivalent_venue_ids", [])
    )
    # History covers 2026-09..2026-11 (see build); a venue launched after that
    # window is outside every supported document, so published rows stay fixed.
    venues = {
        v.id: v for v in book.venues
        if v.reporting_view.enabled and v.id not in excluded
        and not (v.start_date and v.start_date > HISTORY_END)
    }
    return cfg, book, venues


def perimeter(prime):
    if prime == "spark":
        base = universe()
        return dict(
            assets=sorted(base["assets"] + ["anchorage"]),
            funding=base["funding"],
            satellite=sorted(SATELLITES),
        )
    return dict(assets=sorted(entity(prime)[2]), funding=["sky_debt"], satellite=[])


def positions(source):
    """September's legacy publications predate explicit reporting views."""
    if source["views"] is not None:
        if any(r["enabled"] and r.get("status") != "available" for r in source["views"]):
            raise ValueError("Incomplete daily reporting view")
        rows = [(r["venue_id"], r["position_value_usd"]) for r in source["views"] if r["enabled"]]
    else:
        rows = [(r["venue_id"], r["value_eom"]) for r in source["legacy"]]
    if len(dict(rows)) != len(rows):
        raise ValueError("Duplicate daily stock")
    return dict(rows)


def entity_evidence(source):
    prime = source["prime"]
    _, book, venues = entity(prime)
    day = date.fromisoformat(source["date"])
    pins = {ch: dict(block=b) for ch, b in source["pins"].items()}
    reader = stocks.Reader(pins)
    observed = positions(source)
    extra = {}
    for key, v in venues.items():
        if key == "E42" or (v.start_date and day < v.start_date):
            continue
        if key in observed and key not in {"E39", "E45", "O4"}:
            continue
        ch = str(v.chain)
        if ch not in pins:
            pins[ch] = dict(block=certified_boundary(ch, day, 64))
        holder = (v.holder_override or book.alm[v.chain]).hex
        if key == "E44":
            adapter = RequiredSource(RPCUniswapV3PositionSource({v.chain: v.nft_position_manager}))
            value = _uniswap_v3_value(book, v, pins[ch]["block"], source=adapter)
            adapter.require_success()
        elif key in {"O3", "O4", "E39", "E43"}:
            asset = v.underlying
            value = reader.vault(
                ch, v.token.address.hex, holder, asset.address.hex, asset.decimals, asset.symbol
            )
        elif key == "E45":
            value = D(reader.balance(ch, v.token.address.hex, holder)) / 10**v.token.decimals
        else:
            raise ValueError("Missing daily venue: " + key)
        extra[key] = str(value)
    if prime == "grove":
        # AUSD in the Diamond PAU wallet is separate from the legacy ALM.
        extra["pau_ausd"] = str(
            D(
                reader.balance(
                    "ethereum", venues["E14"].token.address.hex, venues["E44"].holder_override.hex
                )
            )
            / 10 ** venues["E14"].token.decimals
        )
    vat = [
        reader.call("ethereum", stocks.VAT, "ilks(bytes32)", int.from_bytes(ilk, "big"))
        for ilk in (book.ilk_bytes32, *book.extra_ilks)
    ]
    return dict(source=source, pins=pins, extra=extra, vat=vat, reads=reader.reads)


def entity_row(raw):
    source = raw["source"]
    prime = source["prime"]
    cfg, book, venues = entity(prime)
    day = date.fromisoformat(source["date"])
    gross = positions(source)
    gross.update(raw["extra"])
    assets = {}
    sky = D(0)
    table = load_sde_table()
    for key, v in venues.items():
        if v.start_date and day < v.start_date:
            if gross.get(key) is not None and model.number(gross[key]):
                raise ValueError("Position before configured launch")
            value = D(0)
        elif key == "E42":
            value = distributions.principal(v, day, cfg["distribution_facility_cash"][key])
        else:
            value = model.number(gross[key])
        if key == "E14":
            value += model.number(raw["extra"]["pau_ausd"])
        entry = table.overlaps_venue(prime, key, day, day)
        if entry:
            if entry.kind != "fixed" or v.lp_kind:
                raise ValueError("Unsupported Sky ownership rule")
            sky += value
            value = D(0)
        assets[key] = str(value)
    debt = D(0)
    if len(raw["vat"]) != 1 + len(book.extra_ilks):
        raise ValueError("Missing borrowing account")
    for result in raw["vat"]:
        if len(result) != 322 or int(result[66:130], 16) == 0:
            raise ValueError("Invalid Vat rate")
        debt += D(int(result[2:66], 16) * int(result[66:130], 16)) / 10**45
    return assets, {"sky_debt": str(debt)}, {}, sky


def spark_evidence(source, retained, facility):
    day = date.fromisoformat(source["date"])
    if retained is None:
        retained = stocks.collect(day, candidates=source["pins"])
        # Attach S62 fee ownership and PSM3 offsets without collecting equity,
        # settlement ledgers or full entity cash controls.
        reader = stocks.Reader(retained["pins"])
        retained["accounting"] = balance_sheet_accounting.collect(
            reader, load_prime_by_id("spark"), retained, day
        )
        retained["reads"].extend(reader.reads)
        retained["proof_hash"] = digest({k: v for k, v in retained.items() if k != "proof_hash"})
    block = retained["pins"]["ethereum"]["block"]
    if block > facility["block"]:
        raise ValueError("Missing facility coverage")
    proof = anchorage_principal.reconstruct(
        [e for e in facility["events"] if e["block"] <= block], block
    )
    return dict(source=source, stocks=retained, supplement=supplement(retained), loan=proof)


def spark_row(raw):
    doc = raw["stocks"]
    row = daily_row(doc, raw["supplement"])
    if row["date"] != raw["source"]["date"]:
        raise ValueError("Spark stock date differs")
    proof = raw["loan"]
    if proof != anchorage_principal.reconstruct(proof["events"], doc["pins"]["ethereum"]["block"]):
        raise ValueError("Anchorage proof differs")
    assets = row["assets"]
    assets["anchorage"] = proof["value"]
    sky = D(0)
    for k, item in doc["accounting"]["sde"].items():
        if item["status"] != "available":
            raise ValueError("Missing Sky offset " + k)
        value = model.number(item["value"])
        sky += value
        if k.startswith("psm."):
            assets[k] = str(model.number(assets[k]) - value)
    satellite = {k: doc["liabilities"][k]["value"] for k in SATELLITES}
    return assets, row["funding"], satellite, sky


def derive(raw):
    source = raw["source"]
    with localcontext() as ctx:
        ctx.prec = 100
        assets, funding, satellite, sky = (spark_row if source["prime"] == "spark" else entity_row)(
            raw
        )
        return dict(
            date=source["date"],
            prime=source["prime"],
            assets=assets,
            funding=funding,
            satellite=satellite,
            sky_direct=str(sky),
            evidence_hash=digest(raw),
        )


def build(prime, month, daily, *, frozen_universe=None):
    if prime not in PRIMES or not "2026-09" <= month <= "2026-11":
        raise ValueError("Unsupported margin history")
    if [r["date"] for r in daily] != model.days(month):
        raise ValueError("Incomplete daily coverage")
    # Historical reads must not pick up a subsequently launched venue.
    required = perimeter(prime) if frozen_universe is None else frozen_universe
    with localcontext() as ctx:
        ctx.prec = 100
        sums = {f: {k: D(0) for k in keys} for f, keys in required.items()}
        sky = D(0)
        for row in daily:
            if row["prime"] != prime or len(row["evidence_hash"]) != 64:
                raise ValueError("Invalid daily identity")
            sky += model.number(row["sky_direct"])
            for family, values in sums.items():
                if row[family].keys() != values.keys():
                    raise ValueError("Incomplete " + family)
                for k in values:
                    values[k] += model.number(row[family][k])
        n = len(daily)
        avg = {f: {k: str(v / n) for k, v in items.items()} for f, items in sums.items()}
        return dict(
            schema_version=POLICY,
            prime=prime,
            month=month,
            daily=daily,
            period=dict(start=daily[0]["date"], end=daily[-1]["date"]),
            scope="operational allocation book excluding Sky-owned positions",
            basis="arithmetic mean of daily UTC closing stocks",
            universe=required,
            averages=avg,
            average_allocated_assets=str(sum(sums["assets"].values()) / n),
            average_funding=str(sum(sums["funding"].values()) / n),
            average_sky_direct=str(sky / n),
            average_all_funding=str(
                (sum(sums["funding"].values()) + sum(sums["satellite"].values())) / n
            ),
            limitations=[
                "Gross Vat debt before Sky-direct deductions. Subtract average_sky_direct for net debt.",
                "Spark funding matches six expense series. All-funding includes satellite vaults separately.",
                "Reviewed loan principal and reported daily valuations include estimates.",
            ],
        )


def validate_evidence(doc, evidence):
    if set(evidence) != set(model.days(doc["month"])):
        raise ValueError("Missing daily evidence")
    for r in doc["daily"]:
        if derive(evidence[r["date"]]) != r:
            raise ValueError("Daily evidence mismatch")
