"""Smart Burn Engine history — the dashboard dataset.

Aggregates the full per-kick history (``domain.tmf.SbeKick``) and the SKY burn
stream (``domain.tmf.SkyBurn``) into the three USDS series the dashboard shows —

    usds_buyback      USDS the Splitter sent to the Flapper (bought SKY)
    usds_to_stakers   USDS the Splitter sent to the USDS staker farm
    usds_total        their sum (= USDS pulled from the surplus)

— by month, quarter and year, plus SKY bought, the volume-weighted price, and
SKY burned (protocol vs other). The output is a versioned JSON (aggregates,
totals, latest kick, parameter timeline) and two per-event CSVs, written to
``settlements/tmf/data/`` and mirrored into settlement-reports by the publish
workflow. Consumers read the JSON — never the markdown reports.

Pure: no I/O besides ``write_history_dataset``.
"""

from __future__ import annotations

import csv
import json
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal, localcontext
from pathlib import Path
from typing import Any

from ..domain.tmf import SbeKick, SbeParamChange, SkyBurn

__all__ = [
    "BURN_KINDS",
    "SCHEMA_VERSION",
    "HistoryDataset",
    "PeriodRow",
    "aggregate",
    "build_history_dataset",
    "burn_kind",
    "dec_str",
    "iso_ts",
    "period_key",
    "write_history_dataset",
]

SCHEMA_VERSION = "1.4.0"   # 1.4: accumulation subset; schema-1.3 totals unchanged
                           # 1.2: burns carry `kind`; engine vs supply correction
                           # 1.1: parameter_changes rows carry `address`; values are `_dec`-formatted
ZERO = Decimal(0)
_Q2 = Decimal("0.01")
_Q6 = Decimal("0.000001")


def iso_ts(ts: int) -> str:
    """Unix seconds → the ISO-8601 ``Z`` form used everywhere in the payloads."""
    return datetime.fromtimestamp(int(ts), UTC).isoformat().replace("+00:00", "Z")


_ts = iso_ts   # internal alias, kept so the module body reads unchanged


# Every SKY burn falls into exactly one of these.
#
#   engine             the Smart Burn Engine's own burn — the 10/55 share of a
#                      month's buys, retired by the following month's spell.
#   supply_correction  a protocol burn from BEFORE the TMF took effect. There
#                      is exactly one, the 2025-06-30 spell retiring
#                      426,292,860.23 SKY of supply created in the MKR -> SKY
#                      conversion. The category is CLOSED by construction: the
#                      boundary is a fixed past timestamp, so no later burn can
#                      ever join it.
#   third_party        anyone who is not the protocol sending SKY to 0x…dEaD.
#
# The distinction matters because the two protocol kinds are indistinguishable
# on-chain — both are Pause Proxy -> zero address — while being economically
# unrelated: one is buyback policy, the other a one-off supply rectification
# ~150x its size. Consumers previously had to hardcode a date to tell them
# apart, which is exactly the knowledge this module already holds.
BURN_KIND_ENGINE = "engine"
BURN_KIND_SUPPLY_CORRECTION = "supply_correction"
BURN_KIND_THIRD_PARTY = "third_party"
BURN_KINDS = (BURN_KIND_ENGINE, BURN_KIND_SUPPLY_CORRECTION, BURN_KIND_THIRD_PARTY)


def burn_kind(burn: SkyBurn, tmf_effective_from: int) -> str:
    """Classify one burn against the TMF's first cast (``policy.tmf_effective_from``).

    A non-positive boundary is refused rather than treated as 1970: it would
    make EVERY protocol burn look like an engine burn, publishing the 426M
    supply correction as buyback policy while ``source.tmf_effective_from``
    read ``null`` — wrong by ~150x and self-consistent enough to go unnoticed.
    """
    if tmf_effective_from <= 0:
        raise ValueError(
            "burn_kind: tmf_effective_from must be a real timestamp; got "
            f"{tmf_effective_from!r}. It comes from config/tmf.yaml "
            "policy.tmf_effective_from — a missing key must fail, not default."
        )
    if not burn.protocol:
        return BURN_KIND_THIRD_PARTY
    return BURN_KIND_ENGINE if burn.ts >= tmf_effective_from else BURN_KIND_SUPPLY_CORRECTION


def period_key(ts: int, granularity: str) -> str:
    """``monthly`` → ``2026-08``, ``quarterly`` → ``2026-Q3``, ``annual`` → ``2026``."""
    d = datetime.fromtimestamp(int(ts), UTC)
    if granularity == "monthly":
        return f"{d.year:04d}-{d.month:02d}"
    if granularity == "quarterly":
        return f"{d.year:04d}-Q{(d.month - 1) // 3 + 1}"
    if granularity == "annual":
        return f"{d.year:04d}"
    raise ValueError(f"unknown granularity {granularity!r}")


# Historical rule from activation of the TMF rewards/burn split: 10% of engine USDS is for burning.
# Splitter.burn records each kick's combined buying share, not the burn-only share.
# If governance changes the 10% policy, add a dated rule here; do not rewrite history.
TMF_BURN_SHARE = Decimal("0.10")
ATTRIBUTION_FIELDS = (
    "usds_for_sky_rewards", "usds_for_burn", "usds_buyback_unattributed",
    "sky_for_rewards", "sky_for_burn", "sky_unattributed",
    "usds_for_accumulation", "sky_for_accumulation",
)


def _split_purchase(amount: Decimal, buy_share: Decimal) -> tuple[Decimal, Decimal]:
    # Same attribution as monthly TMF: burn share / that kick's buying share.
    # Multiply first to avoid intermediate rounding; preserve sealed monthly code.
    to_burn = amount * TMF_BURN_SHARE / buy_share
    return amount - to_burn, to_burn


def kick_attribution(kick: SbeKick, tmf_effective_from: int) -> dict[str, Decimal]:
    """Intended use of purchases, never evidence of a reward payout or burn."""
    if tmf_effective_from <= 0:
        raise ValueError("TMF attribution requires a positive effective timestamp")
    result = dict.fromkeys(ATTRIBUTION_FIELDS, ZERO)
    legacy = kick.ts < tmf_effective_from or (kick.ts == tmf_effective_from and kick.burn >= 1)
    if legacy or not TMF_BURN_SHARE <= kick.burn <= 1:
        # Preserve the schema-1.3 totals; accumulation is a named subset, not extra spending.
        if legacy:
            result.update(usds_for_accumulation=kick.lot, sky_for_accumulation=kick.bought)
        # Unsupported later regimes remain unknown, not historical accumulation.
        result.update(usds_buyback_unattributed=kick.lot, sky_unattributed=kick.bought)
        return result
    with localcontext() as ctx:
        ctx.prec = 60
        result["usds_for_sky_rewards"], result["usds_for_burn"] = _split_purchase(kick.lot, kick.burn)
        result["sky_for_rewards"], result["sky_for_burn"] = _split_purchase(kick.bought, kick.burn)
    return result


@dataclass
class PeriodRow:
    period: str
    kicks: int = 0
    usds_buyback: Decimal = ZERO
    usds_to_stakers: Decimal = ZERO
    usds_total: Decimal = ZERO
    sky_bought: Decimal = ZERO
    usds_for_sky_rewards: Decimal = ZERO
    usds_for_burn: Decimal = ZERO
    usds_buyback_unattributed: Decimal = ZERO
    sky_for_rewards: Decimal = ZERO
    sky_for_burn: Decimal = ZERO
    sky_unattributed: Decimal = ZERO
    usds_for_accumulation: Decimal = ZERO
    sky_for_accumulation: Decimal = ZERO
    sky_burn_engine: Decimal = ZERO
    sky_burn_supply_correction: Decimal = ZERO
    sky_burn_other: Decimal = ZERO
    burn_events: int = 0
    first_ts: int | None = None
    last_ts: int | None = None

    @property
    def sky_burn_protocol(self) -> Decimal:
        """Every protocol burn, engine and correction together. Kept because it
        predates the split; it is dominated by the one-off correction, so it is
        the wrong number for anything about buyback policy."""
        return self.sky_burn_engine + self.sky_burn_supply_correction

    @property
    def sky_avg_price(self) -> Decimal | None:
        return (self.usds_buyback / self.sky_bought) if self.sky_bought > 0 else None

    def as_json(self) -> dict[str, Any]:
        return {
            **{name: _num(getattr(self, name)) for name in ATTRIBUTION_FIELDS},
            "period": self.period,
            "kicks": self.kicks,
            "usds_buyback": _num(self.usds_buyback),
            "usds_to_stakers": _num(self.usds_to_stakers),
            "usds_total": _num(self.usds_total),
            "sky_bought": _num(self.sky_bought),
            "sky_avg_price": _num(self.sky_avg_price, _Q6),
            "sky_burn_engine": _num(self.sky_burn_engine),
            "sky_burn_supply_correction": _num(self.sky_burn_supply_correction),
            "sky_burn_protocol": _num(self.sky_burn_protocol),
            "sky_burn_other": _num(self.sky_burn_other),
            "burn_events": self.burn_events,
            "first_ts": _ts(self.first_ts) if self.first_ts is not None else None,
            "last_ts": _ts(self.last_ts) if self.last_ts is not None else None,
        }


def _num(x: Decimal | None, q: Decimal = _Q2) -> float | None:
    """JSON number, quantized — the dataset is for display and charting; the
    CSVs carry the full-precision per-event values."""
    if x is None:
        return None
    return float(x.quantize(q, rounding=ROUND_HALF_UP))


def aggregate(
    kicks: list[SbeKick], burns: list[SkyBurn], granularity: str,
    *, tmf_effective_from: int,
) -> list[PeriodRow]:
    """Bucket kicks and burns into ``granularity`` periods, in chronological
    order. A period with burns but no kicks (or vice versa) still appears.

    ``tmf_effective_from`` is required rather than defaulted: every default
    would silently misclassify every protocol burn one way or the other."""
    rows: OrderedDict[str, PeriodRow] = OrderedDict()

    def row(ts: int) -> PeriodRow:
        k = period_key(ts, granularity)
        if k not in rows:
            rows[k] = PeriodRow(period=k)
        return rows[k]

    for k in sorted(kicks, key=lambda k: (k.block, k.log_index)):
        r = row(k.ts)
        r.kicks += 1
        r.usds_buyback += k.lot
        r.usds_to_stakers += k.pay
        r.usds_total += k.tot
        r.sky_bought += k.bought
        for name, value in kick_attribution(k, tmf_effective_from).items():
            setattr(r, name, getattr(r, name) + value)
        r.first_ts = k.ts if r.first_ts is None else min(r.first_ts, k.ts)
        r.last_ts = k.ts if r.last_ts is None else max(r.last_ts, k.ts)
    for b in sorted(burns, key=lambda b: (b.block, b.log_index)):
        r = row(b.ts)
        r.burn_events += 1
        kind = burn_kind(b, tmf_effective_from)
        if kind == BURN_KIND_ENGINE:
            r.sky_burn_engine += b.amount
        elif kind == BURN_KIND_SUPPLY_CORRECTION:
            r.sky_burn_supply_correction += b.amount
        else:
            r.sky_burn_other += b.amount
    return [rows[k] for k in sorted(rows)]


@dataclass
class HistoryDataset:
    from_block: int
    to_block: int
    to_ts: int
    kicks: list[SbeKick]
    burns: list[SkyBurn]
    # policy.tmf_effective_from, unix seconds — the boundary every burn is
    # classified against. Required: a default would silently misclassify.
    tmf_effective_from: int
    param_changes: list[SbeParamChange] = field(default_factory=list)
    contracts: dict[str, str] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    @property
    def totals(self) -> PeriodRow:
        agg = PeriodRow(period="all")
        for r in aggregate(self.kicks, self.burns, "annual",
                           tmf_effective_from=self.tmf_effective_from):
            for name in ATTRIBUTION_FIELDS:
                setattr(agg, name, getattr(agg, name) + getattr(r, name))
            agg.kicks += r.kicks
            agg.usds_buyback += r.usds_buyback
            agg.usds_to_stakers += r.usds_to_stakers
            agg.usds_total += r.usds_total
            agg.sky_bought += r.sky_bought
            agg.sky_burn_engine += r.sky_burn_engine
            agg.sky_burn_supply_correction += r.sky_burn_supply_correction
            agg.sky_burn_other += r.sky_burn_other
            agg.burn_events += r.burn_events
            if r.first_ts is not None:
                agg.first_ts = r.first_ts if agg.first_ts is None else min(agg.first_ts, r.first_ts)
            if r.last_ts is not None:
                agg.last_ts = r.last_ts if agg.last_ts is None else max(agg.last_ts, r.last_ts)
        return agg


def dec_str(x: Decimal) -> str:
    """Exact Decimal as plain digits: trailing zeros stripped (``25000.000…`` →
    ``25000``) and never exponent notation (``1E-18`` → ``0.000000000000000001``).

    Distinct from ``_num``, which rounds to a JSON float for charting.
    """
    return format(x.normalize(), "f")


_dec = dec_str   # internal alias


def build_history_dataset(
    ds: HistoryDataset, *, generated_at: str | None = None
) -> dict[str, Any]:
    """The JSON document. Field names are the contract with msc-dashboard —
    bump ``SCHEMA_VERSION`` (semver) when they change.

    ``generated_at`` defaults to now, which is right for a file write. Callers
    that serve the document (the API) MUST pass the producing run's timestamp
    instead: a per-request ``now`` changes the bytes every second, so every
    conditional GET misses its ETag and the whole document is rebuilt."""
    kicks = sorted(ds.kicks, key=lambda k: (k.block, k.log_index))
    last = kicks[-1] if kicks else None
    params = sorted(ds.param_changes, key=lambda c: (c.block, c.log_index))
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": generated_at or iso_ts(int(datetime.now(UTC).timestamp())),
        "source": {
            "chain": "ethereum",
            "from_block": ds.from_block,
            "to_block": ds.to_block,
            "to_ts": _ts(ds.to_ts),
            # The boundary the `kind` on every burn is decided against. Echoed
            # from config/tmf.yaml policy.tmf_effective_from.
            "tmf_effective_from": _ts(ds.tmf_effective_from),
            "contracts": ds.contracts,
            "events": {
                "kick": "Splitter.Kick(tot, lot, pay) joined to Flapper.Exec(lot, bought) per tx",
                "burn": "SKY.Transfer(from, to=sink, amount); protocol = sender is the Pause Proxy. "
                    "`kind` splits protocol burns into engine vs supply_correction at "
                    "source.tmf_effective_from — both are Pause Proxy -> zero address on-chain",
            },
        },
        "definitions": {
            "usds_for_accumulation": "USDS spent accumulating SKY before the rewards/burn split was activated; included in usds_buyback_unattributed, not additional spending",
            "sky_for_accumulation": "SKY purchased for accumulation before the rewards/burn split was activated; included in sky_unattributed, not proof of a later transfer or burn",
            "usds_for_sky_rewards": "USDS spent buying SKY allocated to staking rewards; not an additional spend or proof of distribution",
            "usds_for_burn": "USDS spent buying SKY allocated for burning; distinct from executed burns",
            "usds_buyback_unattributed": "Compatibility total: historical accumulation plus unsupported buyback attribution; subtract usds_for_accumulation to obtain unknown spending",
            "sky_for_rewards": "Purchased SKY attributed to staking rewards using the kick's Splitter share and the historical 10% burn-budget rule; not actual rewards paid",
            "sky_for_burn": "Purchased SKY attributed for burning; not SKY already burned",
            "sky_unattributed": "Compatibility total: historical accumulation plus unsupported attribution; subtract sky_for_accumulation to obtain unknown SKY",
            "usds_buyback": "USDS the Splitter sent to the Flapper to buy SKY (Kick.lot)",
            "usds_to_stakers": "USDS the Splitter sent to the USDS staker farm (Kick.pay)",
            "usds_total": "usds_buyback + usds_to_stakers (= USDS pulled from the surplus, Kick.tot)",
            "sky_bought": "SKY the Flapper received for usds_buyback (Exec.bought)",
            "sky_avg_price": "usds_buyback / sky_bought (USDS per SKY, volume-weighted)",
            "sky_burn_engine": "SKY burned by the Smart Burn Engine — the 10/55 share of a "
                               "month's buys, retired by the following month's spell. This is "
                               "the buyback-policy number",
            "sky_burn_supply_correction": "SKY burned by the protocol before the TMF took "
                                          "effect. Exactly one event: the 2025-06-30 spell "
                                          "retiring 426,292,860.23 SKY of supply created in the "
                                          "MKR -> SKY conversion. A closed category — the "
                                          "boundary is a fixed past timestamp",
            "sky_burn_protocol": "sky_burn_engine + sky_burn_supply_correction. Predates the "
                                 "split and is dominated by the correction; prefer "
                                 "sky_burn_engine for anything about buyback policy",
            "sky_burn_other": "SKY sent to 0x…dEaD by a third party (kind = third_party)",
        },
        "notes": ds.notes,
        "totals": ds.totals.as_json(),
        "latest_kick": None if last is None else {
            **{name: _num(value) for name, value in kick_attribution(last, ds.tmf_effective_from).items()},
            "ts": _ts(last.ts), "block": last.block, "tx": last.tx,
            "usds_buyback": _num(last.lot), "usds_to_stakers": _num(last.pay),
            "usds_total": _num(last.tot), "sky_bought": _num(last.bought),
            "splitter_burn": _num(last.burn, Decimal("0.0001")), "splitter_hop": last.hop,
        },
        "periods": {
            g: [r.as_json() for r in aggregate(ds.kicks, ds.burns, g,
                                               tmf_effective_from=ds.tmf_effective_from)]
            for g in ("monthly", "quarterly", "annual")
        },
        "parameter_changes": [
            {
                "ts": _ts(c.ts), "block": c.block, "tx": c.tx,
                "contract": c.contract, "address": c.address, "what": c.what,
                "value": _dec(c.value) if isinstance(c.value, Decimal) else c.value,
            }
            for c in params
        ],
    }


_KICK_COLUMNS = [
    "ts", "block", "log_index", "tx", "usds_total", "usds_buyback", "usds_to_stakers",
    "sky_bought", "splitter_burn", "splitter_hop", "farm", "flapper",
]
_BURN_COLUMNS = ["ts", "block", "log_index", "tx", "sender", "sink", "sky_amount", "protocol",
                 "kind"]


def write_history_dataset(ds: HistoryDataset, out_dir: Path) -> dict[str, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    doc = build_history_dataset(ds)
    (out_dir / "sbe_history.json").write_text(json.dumps(doc, indent=2) + "\n")

    with (out_dir / "sbe_kicks.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(_KICK_COLUMNS)
        for k in sorted(ds.kicks, key=lambda k: (k.block, k.log_index)):
            w.writerow([
                _ts(k.ts), k.block, k.log_index, k.tx, _dec(k.tot), _dec(k.lot), _dec(k.pay),
                _dec(k.bought), _dec(k.burn), k.hop, k.farm or "", k.flapper or "",
            ])
    with (out_dir / "sky_burns.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(_BURN_COLUMNS)
        for b in sorted(ds.burns, key=lambda b: (b.block, b.log_index)):
            w.writerow([_ts(b.ts), b.block, b.log_index, b.tx, b.sender, b.sink, _dec(b.amount),
                        "true" if b.protocol else "false",
                        burn_kind(b, ds.tmf_effective_from)])
    return {
        "json": out_dir / "sbe_history.json",
        "kicks": out_dir / "sbe_kicks.csv",
        "burns": out_dir / "sky_burns.csv",
    }
