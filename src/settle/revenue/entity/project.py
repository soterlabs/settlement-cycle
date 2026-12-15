"""Frozen multi-statement projections. Unknowns propagate; no balancing plugs."""

import base64
import calendar
import json
from copy import deepcopy
from datetime import date
from decimal import Decimal

from ..cash_flow.model import amount, metric, total
from ..verification import digest
from .config import SUPPORTED


def known(
    value=None,
    *,
    recognition="accrual",
    reason="Source not supplied",
    refs=(),
    complete=True,
    quality="supported",
):
    return metric(
        value,
        recognition=recognition,
        reason=reason if value is None or not complete else None,
        refs=refs,
        complete=complete,
        quality=quality,
    )


def signed(cell, sign):
    result = deepcopy(cell)
    for field in ("value", "known_value"):
        if result.get(field) is not None:
            result[field] = str(Decimal(result[field]) * sign)
    return result


def combine(cells):
    return total([(str(i), 1, c) for i, c in enumerate(cells)])


def inactive(reason):
    return {**known(reason=reason), "applicability": "not_applicable"}


def validate_metric(cell):
    status = cell.get("status")
    if status not in {"available", "partial", "unavailable", "future"} or cell.get("unit") != "USD":
        raise ValueError("Invalid entity metric metadata")
    vals = [cell.get(k) for k in ("value", "known_value")]
    if any(v is not None and (not isinstance(v, str) or not Decimal(v).is_finite()) for v in vals):
        raise ValueError("Invalid entity decimal")
    if (
        (status == "available" and (vals[0] is None or vals[1] is not None))
        or (status == "partial" and (vals[0] is not None or vals[1] is None))
        or (status in {"future", "unavailable"} and vals != [None, None])
    ):
        raise ValueError("Entity amount/coverage mismatch")
    if cell.get("applicability") not in (None, "not_applicable") or (
        cell.get("applicability") == "not_applicable"
        and (status != "unavailable" or vals != [None, None])
    ):
        raise ValueError("Invalid inactive entity metric")
    if cell.get("quality") not in {"supported", "estimate"}:
        raise ValueError("Entity quality missing")


def validate_month(doc):
    if doc.get("schema_version") != "entity-month.v1" or doc.get("prime") not in SUPPORTED:
        raise ValueError("Entity month scope differs")
    if doc["prime"] in ("skybase", "keel") and doc.get("business_model") != "demand_only":
        raise ValueError("Demand-only business model differs")
    if doc.get("business_model") == "demand_only" and any(
        r["id"].startswith(("investment.", "funding.", "gains.")) for r in doc["income"]
    ):
        raise ValueError("Demand-only reporting contains allocation placeholders")
    cutoff = date.fromisoformat(doc["cutoff"])
    if cutoff.year != 2026 or doc["policy_version"] != doc["prime"] + "-entity.events.v1":
        raise ValueError("Entity policy/year differs")
    for family in ("income", "cash", "balance"):
        rows = doc[family]
        ids = {r["id"] for r in rows}
        if len(ids) != len(rows):
            raise ValueError("Duplicate entity row")
        for r in rows:
            validate_metric(r["metric"])
            if r.get("components"):
                terms = []
                for term in r["components"]:
                    other = next((x for x in rows if x["id"] == term["id"]), None)
                    if not other or term["sign"] not in (-1, 1):
                        raise ValueError("Invalid signed entity component")
                    terms.append(signed(other["metric"], term["sign"]))
                expected = combine(terms)
                if any(
                    expected[k] != r["metric"][k]
                    for k in ["value", "known_value", "status", "quality"]
                ):
                    raise ValueError("Entity subtotal does not match components")
    if digest(doc["events"]) != doc["event_digest"]:
        raise ValueError("Entity cash evidence differs")
    return doc


def encode(body):
    return (
        base64.urlsafe_b64encode(json.dumps(body, sort_keys=True, separators=(",", ":")).encode())
        .decode()
        .rstrip("=")
    )


def decode(token, prime, year, kind):
    try:
        if len(token) > 8192:
            raise ValueError
        v = json.loads(
            base64.b64decode(token + "=" * (-len(token) % 4), altchars=b"-_", validate=True)
        )
        if (
            set(v) != {"prime", "year", "as_of", "policy_version", "kind", "revisions"}
            or v["prime"] != prime
            or prime not in SUPPORTED
            or v["year"] != year
            or v["kind"] != kind
            or v["policy_version"] != prime + "-entity.events.v1"
            or not isinstance(v["revisions"], list)
            or len(v["revisions"]) != 12
            or any(
                r is not None
                and (
                    not isinstance(r, str)
                    or len(r) != 64
                    or any(c not in "0123456789abcdef" for c in r)
                )
                for r in v["revisions"]
            )
            or date.fromisoformat(v["as_of"]).year != year
        ):
            raise ValueError
        return v
    except (ValueError, KeyError, TypeError):
        raise ValueError("Invalid entity report selection") from None


def grove_reward_layout(lines, displayed):
    family_id = "statement.family.allocation_rewards"
    family = next((line for line in lines if line["id"] == family_id), None)
    if family is None:
        return []
    rewards = [
        line
        for line in lines
        if line["id"].startswith(("rewards.lending.", "rewards.issuer.", "rewards.allocations."))
    ]
    return [
        dict(
            id=line["id"],
            label=line["label"],
            parent="interest" if line is family else family_id,
            depth=2 if line is family else 3,
            kind=None,
            metric_id=line["id"],
        )
        for line in [family, *rewards]
        if line["id"] not in displayed
    ]


def subtree_order(definitions):
    """Place every row inside its parent's subtree.

    The layout follows first appearance, so a row that only later months
    publish (for example a native split of a reference row) would otherwise
    trail the statement. Rows without a known parent keep their order, and
    children keep their relative order under the parent.
    """
    children = {}
    for ident, spec in definitions.items():
        parent = spec.get("parent")
        children.setdefault(parent if parent in definitions else None, []).append(ident)
    ordered = {}
    stack = list(reversed(children.get(None, [])))
    while stack:
        ident = stack.pop()
        if ident in ordered:
            continue
        ordered[ident] = definitions[ident]
        stack.extend(reversed(children.get(ident, [])))
    # A parent cycle has no root; keep such rows rather than drop them.
    for ident, spec in definitions.items():
        ordered.setdefault(ident, spec)
    return ordered


def annual(prime, year, as_of, rows, kind, selection=None):
    if prime not in SUPPORTED or year != 2026 or kind not in {"income", "cash", "balance"}:
        raise ValueError("Unsupported entity report")
    periods, chosen, manifest = [], [], {}
    for m in range(1, 13):
        first = date(year, m, 1)
        last = first.replace(day=calendar.monthrange(year, m)[1])
        expected = min(last, as_of) if first <= as_of else None
        ref = selection["revisions"][m - 1] if selection else None
        candidates = [
            r
            for r in rows
            if r["prime"] == prime
            and r["policy_version"] == prime + "-entity.events.v1"
            and expected
            and r["cutoff"][:7] == str(first)[:7]
            and r["cutoff"] <= str(expected)
            and (last > as_of or r["cutoff"] == str(last))
            and (not selection or r["revision_id"] == ref)
        ]
        item = (
            max(candidates, key=lambda x: (x["cutoff"], x["publication_order"]), default=None)
            if not selection or ref
            else None
        )
        if ref and not item:
            raise LookupError("Retained entity month unavailable")
        if item and digest(item["document"]) != item.get("projection_hash", item["document_hash"]):
            raise ValueError("Stored entity document changed")
        observed = (
            item["document"].get("source_cutoffs", {}).get(kind, item["cutoff"]) if item else None
        )
        if observed and (
            date.fromisoformat(observed) > date.fromisoformat(item["cutoff"])
            or observed[:7] != item["cutoff"][:7]
        ):
            raise ValueError("Entity source cutoff differs")
        chosen.append(item)
        periods.append(
            dict(
                key=str(first)[:7],
                state="future" if not expected else "partial" if as_of < last else "complete",
                expected_cutoff=str(expected) if expected else None,
                actual_cutoff=observed,
                revision=item["revision_id"] if item else None,
                stale=bool(item and observed < str(expected)),
            )
        )
        if item:
            manifest[item["revision_id"]] = {
                k: item[k] for k in ["cutoff", "computed_at", "document_hash", "code_version"]
            }
            manifest[item["revision_id"]]["cutoff"] = observed
            manifest[item["revision_id"]].update(
                configuration_revision=item["document"]["configuration_revision"],
                evidence_hash=item["document"].get("capture_hash")
                or digest(item["document"]["cash_evidence"]),
            )
            if item["document"].get("accounting_reference"):
                manifest[item["revision_id"]]["accounting_reference"] = item["document"][
                    "accounting_reference"
                ]
    definitions = {}
    for item in chosen:
        if item:
            for row in item["document"][kind]:
                definitions[row["id"]] = {k: v for k, v in row.items() if k != "metric"}
    # One layout for the whole table, even when later event publications still
    # use older captions/depths. Values continue to come from their own month.
    for item in chosen:
        if item and item["document"].get("accounting_reference"):
            for row in item["document"][kind]:
                definitions[row["id"]] = {k: v for k, v in row.items() if k != "metric"}
    # Native Grove uses the financial rollup IDs; reference publications use
    # statement IDs. Keep one visible total and resolve its native counterpart.
    grove_aliases = (
        {
            "statement.investment_income": "statement.interest",
            "reference.income.L15d": "expenses.launch_penalty",
            "statement.cost_of_capital": "statement.funding",
            "statement.net_interest_income": "statement.net_interest",
            # Reference Robinhood rows; native capture reports them as venues.
            "assets.venue.groveUSDG (Robinhood)": "assets.venue.E39",
            "assets.venue.USDG held (Robinhood)": "assets.venue.E45",
        }
        if prime == "grove"
        else {}
    )
    for canonical_id, native_id in grove_aliases.items():
        if canonical_id in definitions:
            definitions.pop(native_id, None)
            if any(
                item
                and any(row["id"] == native_id for row in item["document"][kind])
                and not any(row["id"] == canonical_id for row in item["document"][kind])
                for item in chosen
            ):
                # A reference component list cannot describe a native aggregate.
                spec = definitions[canonical_id]
                if spec.pop("components", None):
                    spec["source_aggregation"] = "subtotal"
    # Reference retained earnings are inception-to-date. Later bundles keep an
    # opening/current-year split internally; present the same single closing
    # retained-earnings row across the year without changing stored snapshots.
    closing_retained = (
        kind == "balance" and definitions.get("equity.retained", {}).get("reference_id") == "re"
    )
    if closing_retained:
        definitions.pop("equity.current", None)
    if kind == "balance":
        definitions = subtree_order(definitions)
    # Even cold/empty stores have no invented numeric rows. The caller can
    # distinguish a missing publication (404) from a real all-zero month.
    if not definitions:
        raise LookupError("No entity " + kind + " publications for this selection")
    totals_through = None
    expense_source_present = any(
        item and item["document"].get("sources", {}).get("expense_revision") for item in chosen
    )
    if kind == "income" and expense_source_present:
        eligible = [
            p
            for p, item in zip(periods, chosen, strict=True)
            if item
            and p["state"] == "complete"
            and any(
                r["id"] == "expenses.total" and r["metric"]["status"] == "available"
                for r in item["document"]["income"]
            )
        ]
        totals_through = eligible[-1]["expected_cutoff"] if eligible else None
    lines = []

    def observed(item, ident, visiting=()):
        if not item:
            return known(reason="Entity month/row not published")
        row = next((r for r in item["document"][kind] if r["id"] == ident), None)
        if row:
            if closing_retained and ident == "equity.retained":
                current = next(
                    (r for r in item["document"][kind] if r["id"] == "equity.current"), None
                )
                if current:
                    cell = combine([row["metric"], current["metric"]])
                    cell["recognition"] = "closing_balance"
                    return cell
            return deepcopy(row["metric"])
        present = {r["id"] for r in item["document"][kind]}
        aliases = {
            **grove_aliases,
            "demand.total": "statement.demand",
            "statement.noninterest_expense": "expenses.total",
        }
        reference = item["document"].get("accounting_reference")
        if (
            ident in aliases
            and aliases[ident] in present
            and (not reference or ident in grove_aliases)
        ):
            return observed(item, aliases[ident], (*visiting, ident))
        spec = definitions[ident]
        components = spec.get("components") or []
        if (
            prime == "grove"
            and kind == "income"
            and ident.startswith("statement.family.")
            and ident not in visiting
            and components
            and all(term["id"] in definitions for term in components)
        ):
            terms = [
                signed(observed(item, term["id"], (*visiting, ident)), term["sign"])
                for term in components
            ]
            active = [cell for cell in terms if cell.get("applicability") != "not_applicable"]
            if active:
                return combine(active)
            return inactive("No applicable subtotal components")
        if reference:
            return inactive("Not part of this approved reference statement")
        if (
            kind == "income"
            and item["document"].get("business_model") == "demand_only"
            and ident
            in {
                "statement.investment_income",
                "statement.cost_of_capital",
                "statement.net_interest_income",
            }
        ):
            return known("0", refs=["configuration:demand_only"])
        if (
            kind == "income"
            and ident == "statement.cost_of_capital"
            and "funding.sky.net" in present
        ):
            terms = [observed(item, "funding.sky.net", (*visiting, ident))]
            if "funding.savings" in present:
                terms.append(observed(item, "funding.savings", (*visiting, ident)))
            return combine(terms)
        spec = definitions[ident]
        if ".fam." in spec.get("reference_id", "") and ident not in visiting:
            children = [r["id"] for r in definitions.values() if r.get("parent") == ident]
            if children:
                cell = combine([observed(item, child, (*visiting, ident)) for child in children])
                if kind == "balance":
                    cell["recognition"] = "closing_balance"
                return cell
        return known(reason="Entity month/row not published")

    for spec in definitions.values():
        values = {}
        for p, item in zip(periods, chosen, strict=True):
            cell = observed(item, spec["id"])
            if p["state"] == "future":
                cell = {**known(reason="future_period"), "status": "future"}
            elif p["stale"] and amount(cell) is not None:
                cell = {
                    **cell,
                    "value": None,
                    "known_value": str(amount(cell)),
                    "status": "partial",
                    "reason": "Delayed entity source",
                }
            if item:
                cell["source_ref"] = item["revision_id"]
            values[p["key"]] = cell
        elapsed = [p for p in periods if p["state"] != "future"]
        if kind == "income" and expense_source_present:
            elapsed = [
                p for p in elapsed if totals_through and p["expected_cutoff"] <= totals_through
            ]
        selected = (
            elapsed[-1:]
            if spec.get("aggregation") == "last"
            else elapsed[:1]
            if spec.get("aggregation") == "first"
            else elapsed
        )
        cells = [
            values[p["key"]]
            for p in selected
            if values[p["key"]].get("applicability") != "not_applicable"
        ]
        result = combine(cells) if cells else inactive("No applicable elapsed period")
        line = {**spec, "values": values, "total": result}
        if kind == "income":
            line["annual_aggregation"] = line["aggregation"]
            line["aggregation"] = line.get("source_aggregation") or (
                "subtotal" if line.get("components") else "leaf"
            )
        lines.append(line)
    token = selection or dict(
        prime=prime,
        year=year,
        as_of=str(as_of),
        policy_version=prime + "-entity.events.v1",
        kind=kind,
        revisions=[x["revision_id"] if x else None for x in chosen],
    )
    result = dict(
        schema_version={"income": "3.0", "cash": "cash-flow.v1", "balance": "balance-sheet.v1"}[
            kind
        ],
        policy_version=token["policy_version"],
        prime=prime,
        year=year,
        scope="individual",
        as_of=str(as_of),
        selection=encode(token),
        periods=periods,
        lines=lines,
        source_manifest=manifest,
        entity_reporting=True,
        total_label="Latest"
        if kind == "balance"
        else "FY"
        if as_of == date(year, 12, 31)
        else "YTD",
        source_lag_periods=[],
        methodology={
            "basis": "Frozen per-prime management reporting; see monthly source manifests",
            "scope": "Configured operational wallets and supported reporting positions; missing components are explicit",
        },
        monthly_coverage={
            p["key"]: x["document"]["coverage"] if x else None
            for p, x in zip(periods, chosen, strict=True)
        },
        source_note="Cash uses actual transfer dates. Revenue and expenses retain their disclosed accrual/receipt/estimate basis.",
    )
    if kind == "income":
        layouts = [
            item["document"]["statement_rows"]
            for item in chosen
            if item and item["document"].get("statement_rows")
        ]
        if layouts:
            layout = deepcopy(layouts[-1])
            displayed = {r["metric_id"] for r in layout}
            additions = [
                dict(
                    id=r["id"],
                    label=r["label"],
                    parent="interest",
                    depth=2,
                    kind=None,
                    metric_id=r["id"],
                )
                for r in lines
                if r["id"].startswith("investment.") and r["id"] not in displayed
            ]
            if prime == "grove":
                additions.extend(grove_reward_layout(lines, displayed))
            position = next((i for i, r in enumerate(layout) if r["id"] == "funding"), len(layout))
            layout[position:position] = additions
            result["statement_rows"] = layout
        if expense_source_present:
            result["totals_through"] = totals_through
        for p in periods:
            p["financial_revision"] = p["revision"]
    models = {item["document"].get("business_model") for item in chosen if item}
    if models == {"demand_only"}:
        result["business_model"] = "demand_only"
    result["report_hash"] = digest(result)
    return result
