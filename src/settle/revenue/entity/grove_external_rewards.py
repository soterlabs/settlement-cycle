"""Reporting-only Merkl reward split for Grove's frozen reference months.

The imported accounting-reference months folded off-pool Aave aToken reward
claims (Merkl ``Claimed`` events, delivered as aTokens to the Grove Ethereum
ALM) into allocation revenue. Policy ``grove-entity.events.v2`` moves those
amounts into their own allocation-linked reward rows using the retained MSC
settlement ``external_revenue`` figures; the matching investment cells shrink
by the same amounts so allocation revenue is conserved. Month documents, the
frozen reference and MSC outputs are never modified — the annual projection
applies the split deterministically, and v1 selections replay unchanged.
"""

import json
from copy import deepcopy
from decimal import Decimal
from importlib.resources import files

from ..cash_flow.model import metric, total
from ..verification import digest

INPUT = json.loads(files(__package__).joinpath("grove-external-rewards-2026.v1.json").read_text())
INPUT_HASH = digest(INPUT)
FAMILY_ROW = INPUT["family_row"]["id"]
VENUES = INPUT["venues"]
MONTHS = INPUT["months"]
REWARD_ROWS = {v["reward_row"]: venue for venue, v in VENUES.items()}
INVESTMENT_ROWS = {v["investment_row"]: venue for venue, v in VENUES.items()}
BASIS = "external_token_distributions_received"


def applies(prime, kind):
    return prime == INPUT["prime"] and kind == "income"


def amount(month, venue):
    row = MONTHS.get(month)
    if row is None or venue not in row:
        return None
    return Decimal(row[venue])


def _refs(month, venue):
    return [
        f"grove-external-rewards-2026.v1.json#months.{month}.{venue}",
        INPUT["settlement_sources"][month],
    ]


def reward_cell(month, venue):
    return {
        **metric(
            amount(month, venue),
            recognition="receipt",
            quality="supported",
            refs=_refs(month, venue),
        ),
        "basis": BASIS,
    }


def family_cell(month):
    return total([(v["reward_row"], 1, reward_cell(month, venue)) for venue, v in VENUES.items()])


def adjust(cell, ident, month):
    """Apply the reference-month split to one observed projection cell."""
    if month not in MONTHS:
        return cell
    if ident in REWARD_ROWS:
        return reward_cell(month, REWARD_ROWS[ident])
    if ident in INVESTMENT_ROWS:
        external = amount(month, INVESTMENT_ROWS[ident])
        if not external:
            return cell
        if cell.get("status") != "available" or cell.get("value") is None:
            raise ValueError(
                f"Grove reward split requires a published allocation cell for {ident} in {month}"
            )
        result = deepcopy(cell)
        result["value"] = str(Decimal(cell["value"]) - external)
        venue = INVESTMENT_ROWS[ident]
        result["source_paths"] = [
            *cell.get("source_paths", []),
            *_refs(month, venue),
        ]
        return result
    if ident == FAMILY_ROW:
        return family_cell(month)
    return cell


def row_definitions():
    """Row definitions for the split when no month document supplies them.

    Reward leaves exist only in native month documents; investment leaves
    normally come from the reference months themselves. Seeding both keeps the
    split fail-closed: a reference month that lacks its investment row raises
    instead of silently booking the reward without the matching reduction.
    """
    rows = [
        dict(
            id=v["reward_row"],
            label=v["label"],
            parent=None,
            depth=0,
            kind=None,
            check=False,
            aggregation="sum",
            family="Received lending rewards",
            source_aggregation="leaf",
        )
        for v in VENUES.values()
    ]
    rows += [
        dict(
            id=v["investment_row"],
            label=v["investment_label"],
            parent=None,
            depth=0,
            kind=None,
            check=False,
            aggregation="sum",
            source_aggregation="leaf",
        )
        for v in VENUES.values()
    ]
    rows.append(
        dict(
            id=FAMILY_ROW,
            label=INPUT["family_row"]["label"],
            parent=None,
            depth=0,
            kind=None,
            check=False,
            aggregation="sum",
            components=[dict(id=v["reward_row"], sign=1) for v in VENUES.values()],
        )
    )
    return rows


def layout_rows(displayed):
    """Display rows spliced under Allocation revenue for the split leaves."""
    leaves = [
        dict(
            id=v["reward_row"],
            label=v["label"],
            parent=FAMILY_ROW,
            depth=3,
            kind=None,
            metric_id=v["reward_row"],
        )
        for v in VENUES.values()
        if v["reward_row"] not in displayed
    ]
    if FAMILY_ROW in displayed:
        return leaves
    return [
        dict(
            id=FAMILY_ROW,
            label=INPUT["family_row"]["label"],
            parent="interest",
            depth=2,
            kind=None,
            metric_id=FAMILY_ROW,
        ),
        *leaves,
    ]
