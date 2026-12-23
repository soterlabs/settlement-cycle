"""The Sheet layout of the prime dashboard statements (accounting-reference 505f039, 22 Dec 2026).

A display pass over a finished dashboard payload, the way the Sheet's own builds apply
``Build/scripts/is_layout.py`` over their rows: it orders, labels and groups rows and adds the
subtotals the layout needs. It changes no figure. Every line the payload already carries keeps its
cells; a new subtotal is a signed sum of lines already in the payload, with the payload's own
coverage rules; and the totals (Total net revenue, Net income) are the lines they were.

Sources: ``is_layout.py`` (order, parents, labels), ``line_labels.py`` (shared labels),
``is_token_rows.py`` (token rows: the five largest, then "Other tokens"), ``equity_layout.py`` and
the Sheet's Spark balance sheet tab (``Build/raw/tabs/balance_sheet_grid.json``).

Rows the Sheet shows on every Prime Agent are added nil where a payload lacks them and carry
``always``, except where the owner hides them (23 Dec 2026): GAR outside Skybase, Skybase's income
rows, and the nil face lines of Keel's and Skybase's balance sheets. Rows the engine does not measure
yet are added unavailable, outside every subtotal. Two
Grove rows split a payload line into the parts it was built from, read from the pinned ``grove.json``
the build used and checked against the line's own sources.

Applying the pass twice gives the same payload: a payload already in this layout is returned as it is.
"""

from copy import deepcopy
from decimal import Decimal, localcontext

from .cash_flow.model import CHILDREN, amount, total
from .verification import digest

# is_layout.LABELS and line_labels.py, by the Sheet's row keys.
LABELS = {
    "L1": "Demand-side revenue",
    "L1a": "Distribution Rewards (DR)",
    "L1b": "Agent rate (AR)",
    "L1c": "Governance Accessibility Rewards (GAR)",
    "L2": "SparkLend fees",
    "L3": "Curator fees",
    "L4": "Incentives and rewards",
    "L5": "Gains (losses) on non-stable assets",
    "L5b": "Gains (losses) on stablecoin swaps",
    "L5c": "Other income",
    "L5c.1": "Other interest income",
    "L5c.2": "Unidentified receipts",
    "L6": "Noninterest revenue",
    "L7": "Allocation revenue",
    "L8": "Cost of capital",
    "L8a": "Base rate",
    "L8b": "User deposit rate",
    "L9": "Net interest income",
    "L10a": "Net operating revenue",
    "L10": "Total net revenue",
    "L12": "Operating expenses",
    "L13": "Incentives expense",
    "L13a": "Prime token incentives",
    "L13b": "Stablecoin incentives",
    "L14": "Distribution Rewards (DR) paid to partners",
    "L15": "Other expenses",
    "L15c": "Token liquidity and listing costs",
    "L15b": "Custody and venue fees",
    "L15a": "Protocol licence and revenue share",
    "L15d": "Token launch penalty",
    "L16": "Total expenses",
    "L17": "Net income",
    "L12a.1": "Cash",
    "L12a.2": "Prime tokens",
    "L18": "Adjusted: excludes Prime token expenses",
    "L18a": "Total expenses",
    "L18b": "Less: Prime token expenses",
    "L18b.1": "Compensation and benefits",
    "L18b.2": "Prime token incentives",
    "L18b.3": "Token liquidity and listing costs",
    "L18c": "Adjusted expenses",
    "L18d": "Adjusted net income",
}
TOP_TOKENS = 5  # is_token_rows.TOP
OTHER_TOKENS = "Other tokens"

# The payload metric each Sheet row reads, by prime family. A row whose metric is absent is not shown.
DEMAND = {"demand.distribution_rewards": "L1a", "demand.agent_rate": "L1b", "demand.gar": "L1c"}
SLOTS = {
    "L1": ("statement.demand",),
    "L2": ("fees.sparklend",),
    "L3": ("fees.curator", "revenue.curator_fees"),
    "L4": ("statement.rewards", "revenue.other_rewards"),
    "L5": ("statement.gains",),
    "L6": ("statement.noninterest_income",),
    "L7": ("statement.interest", "statement.investment_income"),
    "L8": ("statement.funding", "statement.cost_of_capital"),
    "L9": ("statement.net_interest", "statement.net_interest_income"),
    "L10": ("statement.net_revenue",),
    "L17": ("statement.net_income",),
}
# Lines the layout adds: Noninterest revenue keeps only L1-L3 (the old line also held L4 and L5).
NONINTEREST = "statement.noninterest_revenue"
NET_OPERATING = "statement.net_operating_revenue"
OTHER_INCOME = "statement.other_income"
INCENTIVES = "statement.incentives_expense"
# Entity expenses (prime_expenses.xlsx rows), in the Sheet's groups.
EXPENSE_GROUPS = {
    "expenses.operating": "L12",
    "expenses.prime_token": "L13a",
    "expenses.stablecoin": "L13b",
    "expenses.distribution": "L14",
    "expenses.other": "L15",
    "expenses.liquidity": "L15c",
    "expenses.custody": "L15b",
    "expenses.licence": "L15a",
    "reference.income.L15d": "L15d",
    "expenses.launch_penalty": "L15d",
    "expenses.total": "L16",
}
OTHER_EXPENSE_ORDER = ("L15c", "L15b", "L15a", "L15d")


def _row(id_, label, metric_id, kind=None):
    return {
        "id": id_,
        "label": label,
        "parent": None,
        "depth": 0,
        "kind": kind,
        "metric_id": metric_id,
    }


class _Income:
    def __init__(self, prime, report):
        self.prime = prime
        self.report = report
        self.entity = bool(report.get("entity_reporting"))
        self.lines = {line["id"]: line for line in report["lines"]}
        self.periods = report["periods"]

    # ---- cells, in the payload's own coverage rules

    def _elapsed(self):
        periods = [p for p in self.periods if p["state"] != "future"]
        if self.entity and "totals_through" in self.report:
            through = self.report["totals_through"]
            periods = [p for p in periods if through and p["expected_cutoff"] <= through]
        return periods

    def add(self, key, label, terms):
        """A subtotal line: the signed sum of payload lines, month by month."""
        if key in self.lines:
            raise ValueError(f"{self.prime}: {key} is already a payload line")
        values = {}
        for period in self.periods:
            month = period["key"]
            cells = [(t, sign, self.lines[t]["values"][month]) for t, sign in terms]
            if period["state"] == "future":
                values[month] = deepcopy(self.lines[terms[0][0]]["values"][month])
                values[month].pop("components", None)
                for field in ("component_ids", "missing_components", "source_ref", "source_refs"):
                    values[month].pop(field, None)
                continue
            values[month] = self._cell(cells, period)
        line = {
            "id": key,
            "label": label,
            "aggregation": "subtotal",
            "components": [{"id": t, "sign": sign} for t, sign in terms],
            "values": values,
        }
        if self.entity:
            line.update(
                kind="subtotal",
                check=False,
                depth=0,
                parent=None,
                source_aggregation="subtotal",
                annual_aggregation="sum",
            )
            cells = [
                values[p["key"]]
                for p in self._elapsed()
                if values[p["key"]].get("applicability") != "not_applicable"
            ]
            line["total"] = self._entity_total(cells)
        else:
            from .statement_rollups import combine

            line["total"] = combine(
                [(p["key"], 1, values[p["key"]]) for p in self.periods if p["state"] != "future"]
            )
        self.report["lines"].append(line)
        self.lines[key] = line
        return line

    def _cell(self, cells, period):
        if not self.entity:
            from .statement_rollups import combine

            cell = combine(cells)
            cell["component_ids"] = [t for t, _, _ in cells]
            return cell
        live = [(t, s, c) for t, s, c in cells if c.get("applicability") != "not_applicable"]
        if not live:
            cell = deepcopy(cells[0][2])
            cell.pop("components", None)
            return cell
        cell = total(live, reason="Missing statement components")
        cell.pop("components", None)
        if period.get("stale") and amount(cell) is not None and cell["status"] == "available":
            cell.update(
                value=None,
                known_value=str(amount(cell)),
                status="partial",
                reason="Delayed entity source",
            )
        if period.get("revision"):
            cell["source_ref"] = period["revision"]
        return cell

    @staticmethod
    def _entity_total(cells):
        from .entity.project import combine, inactive

        result = combine(cells) if cells else inactive("No applicable elapsed period")
        return result

    # ---- rows

    def metric(self, slot, shown=()):
        found = [m for m in SLOTS[slot] if m in self.lines]
        if (
            len(found) > 1
        ):  # a payload that carries both reads the one its own layout shows (Grove: L4)
            found = [m for m in found if m in shown]
        if len(found) > 1:
            raise ValueError(f"{self.prime}: {slot} reads more than one payload line: {found}")
        return found[0] if found else None

    def relabel(self, metric_id, label):
        if metric_id in self.lines:
            self.lines[metric_id]["label"] = label


def _tree(rows, root_id):
    """The rows under one row of a layout, in their order, depths relative to it."""
    out, ids = [], {root_id}
    for row in rows:
        if row.get("parent") in ids:
            ids.add(row["id"])
            out.append(row)
    return out


def _rank(income, children):
    """is_token_rows.rank: largest first by the sum of |monthly amount|; past five, "Other tokens"."""
    elapsed = [p["key"] for p in income.periods if p["state"] != "future"]

    def size(row):
        cells = income.lines[row["metric_id"]]["values"]
        with localcontext() as ctx:
            ctx.prec = 100
            return sum((abs(amount(cells[m]) or Decimal(0)) for m in elapsed), Decimal(0))

    sized = sorted(((size(r), i, r) for i, r in enumerate(children)), key=lambda x: (-x[0], x[1]))
    live = [r for s, _, r in sized if s > 0]
    nil = [r for s, _, r in sized if s <= 0]
    if len(live) <= TOP_TOKENS:
        return live + nil, []
    return live[:TOP_TOKENS], live[TOP_TOKENS:] + nil


def apply_income(prime, report):
    if not any(line["id"] == NONINTEREST for line in report["lines"]):
        _income_layout(prime, report)
    _shared_income(prime, report)
    return report


def _income_layout(prime, report):
    income = _Income(prime, report)
    lines = income.lines
    old = report.get("statement_rows") or _entity_rows(income)
    by_metric = {}
    for row in old:
        if row.get("metric_id"):
            by_metric.setdefault(row["metric_id"], row)
    slot = {key: income.metric(key, by_metric) for key in SLOTS}
    for key in ("L6", "L10", "L17"):
        if not slot[key]:
            raise ValueError(f"{prime}: income payload has no {key} line")

    # Noninterest revenue now holds L1-L3; Other income holds L4 and L5 (is_layout: L6 = L1+L2+L3, L5c = L4+L5+...).
    # Rebuild from the retained rows so excluded estimates cannot taint L6.
    retained = [(slot[k], 1) for k in ("L1", "L2", "L3") if slot[k]]
    if "revenue.services" in lines:
        retained.append(("revenue.services", 1))
    income.add(NONINTEREST, LABELS["L6"], retained)
    measured = [metric_id for _, metric_id, _, _ in UNMEASURED if metric_id in lines]
    other = [(slot[k], 1) for k in ("L4", "L5") if slot[k]] + [(m, 1) for m in measured]
    if other:
        income.add(OTHER_INCOME, LABELS["L5c"], other)
    income.add(
        NET_OPERATING,
        LABELS["L10a"],
        [*([(slot["L9"], 1)] if slot["L9"] else []), (NONINTEREST, 1)],
    )

    rows = [_row("revenue", "Revenue", None, "section")]

    def block(key, row_id, depth=1, parent=None):
        """A Sheet row and the build's rows under it, moved as one block."""
        metric_id = slot[key]
        source = by_metric.get(metric_id)
        label = LABELS[key]
        income.relabel(metric_id, label)
        rows.append(
            {
                "id": row_id,
                "label": label,
                "parent": parent,
                "depth": depth,
                "kind": None,
                "metric_id": metric_id,
            }
        )
        if not source:
            return
        shift = depth - source["depth"]
        for child in _tree(old, source["id"]):
            rows.append(
                {
                    **child,
                    "depth": child["depth"] + shift,
                    "parent": row_id if child["parent"] == source["id"] else child["parent"],
                }
            )

    # Allocation revenue, Cost of capital, Net interest income (L7, L8, L9)
    if slot["L7"]:
        block("L7", "interest")
    if slot["L8"]:
        block("L8", "interest-expense")
        _relabel_funding(income, rows)
    if slot["L9"]:
        income.relabel(slot["L9"], LABELS["L9"])
        rows.append(_row("net-interest", LABELS["L9"], slot["L9"], "subtotal"))
    # Demand-side revenue, SparkLend fees, Curator fees, then Noninterest revenue (L1, L2, L3, L6)
    block("L1", "demand")
    _relabel_demand(income, rows)
    chronicle = "demand.chronicle_points"
    if prime == "grove" and chronicle in lines and not any(r.get("metric_id") == chronicle for r in rows):
        rows.append({**_row(chronicle, "Chronicle Points", chronicle), "parent": "demand", "depth": 2})

    if slot["L2"]:
        block("L2", "protocol")
    if slot["L3"]:
        block("L3", "curator")
    for row in old:  # other noninterest revenue a prime has (Osero: services revenue)
        if row.get("metric_id") == "revenue.services":
            rows.append({**row, "parent": None, "depth": 1})
    rows.append(_row("noninterest-income", LABELS["L6"], NONINTEREST, "subtotal"))
    rows.append(_row("net-operating-revenue", LABELS["L10a"], NET_OPERATING, "subtotal"))
    # Other income: Incentives and rewards, Gains (losses) on non-stable assets (L5c, L4, L5)
    if other:
        rows.append({**_row("other-income", LABELS["L5c"], OTHER_INCOME), "depth": 1})
        for key, row_id in (("L4", "rewards"), ("L5", "gains")):
            if not slot[key]:
                continue
            at = len(rows)
            block(key, row_id, depth=2, parent="other-income")
            _token_rows(income, rows, at)
    income.relabel(slot["L10"], LABELS["L10"])
    rows.append(_row("net-revenue", LABELS["L10"], slot["L10"], "subtotal"))

    # Expenses (L11-L16)
    rows.append(_row("expenses", "Expenses", None, "section"))
    start = next((i for i, r in enumerate(old) if r["id"] == "expenses"), None)
    expense_rows = old[start + 1 :] if start is not None else _entity_expense_rows(income)
    if income.entity:
        rows.extend(_entity_expenses(income, expense_rows))
    else:
        rows.extend(_spark_expenses(income, expense_rows))
    income.relabel(slot["L17"], LABELS["L17"])

    _check(prime, rows, lines)
    report["statement_rows"] = rows
    return report


def _children(income, metric_id):
    """Rows under a payload line without a layout (Obex, Osero, Keel, Skybase): its components."""
    line = income.lines[metric_id]
    out = []
    for term in line.get("components") or []:
        child = income.lines.get(term["id"])
        if child and term["sign"] == 1:
            out.append(
                {
                    "id": child["id"],
                    "label": child["label"],
                    "parent": "__root__",
                    "depth": 1,
                    "kind": None,
                    "metric_id": child["id"],
                }
            )
    return out


def _entity_rows(income):
    """A starting layout for an entity payload without one: its top-level revenue lines."""
    rows = []
    for metric_id in (
        *SLOTS["L1"],
        *SLOTS["L3"],
        *SLOTS["L4"],
        *SLOTS["L5"],
        *SLOTS["L7"],
        *SLOTS["L8"],
    ):
        if metric_id in income.lines:
            line = income.lines[metric_id]
            rows.append(
                {
                    "id": metric_id,
                    "label": line["label"],
                    "parent": None,
                    "depth": 1,
                    "kind": None,
                    "metric_id": metric_id,
                }
            )
            if metric_id == "statement.demand":
                for leaf in DEMAND:
                    if leaf in income.lines:
                        rows.append(
                            {
                                "id": leaf,
                                "label": income.lines[leaf]["label"],
                                "parent": metric_id,
                                "depth": 2,
                                "kind": None,
                                "metric_id": leaf,
                            }
                        )
            else:
                for child in _children(income, metric_id):
                    rows.append({**child, "parent": metric_id, "depth": 2})
    if "revenue.services" in income.lines:
        rows.append(
            {
                "id": "revenue.services",
                "label": income.lines["revenue.services"]["label"],
                "parent": None,
                "depth": 1,
                "kind": None,
                "metric_id": "revenue.services",
            }
        )
    return rows


def _relabel_demand(income, rows):
    for row in rows:
        key = DEMAND.get(row.get("metric_id"))
        if key and row.get("parent") == "demand":
            row["label"] = LABELS[key]
            income.relabel(row["metric_id"], LABELS[key])


def _relabel_funding(income, rows):
    for row in rows:
        if row.get("parent") != "interest-expense":
            continue
        if row["metric_id"] == "funding.sky.net":
            row["label"] = LABELS["L8a"]
            income.relabel("funding.sky.net", LABELS["L8a"])
        elif row["metric_id"] == "funding.savings":
            row["label"] = LABELS["L8b"]
            income.relabel("funding.savings", LABELS["L8b"])


def _token_rows(income, rows, at):
    """D-311: under L4 and L5, the five largest rows by amount, then "Other tokens"."""
    parent = rows[at]
    children = [r for r in rows[at + 1 :] if r.get("parent") == parent["id"]]
    if len(children) != len(rows) - at - 1:
        return  # rows nested deeper than one level are not token rows; keep the build's order
    for row in children:
        label = row["label"]
        if label.endswith(" rewards") and row["metric_id"].startswith("rewards.treasury."):
            row["label"] = label[: -len(" rewards")]
    own, rest = _rank(income, children)
    out = own
    if rest:
        key = parent["metric_id"] + ".other_tokens"
        income.add(key, OTHER_TOKENS, [(r["metric_id"], 1) for r in rest])
        other = {
            **parent,
            "id": parent["id"] + ".other-tokens",
            "label": OTHER_TOKENS,
            "parent": parent["id"],
            "depth": parent["depth"] + 1,
            "metric_id": key,
        }
        out = [
            *own,
            other,
            *({**r, "parent": other["id"], "depth": other["depth"] + 1} for r in rest),
        ]
    rows[at + 1 :] = out


def _entity_expense_rows(income):
    rows = []
    for line in income.report["lines"]:
        if (line["id"].startswith("expenses.") and line["id"] != "expenses.total") or line[
            "id"
        ] == "reference.income.L15d":
            rows.append(
                {
                    "id": line["id"],
                    "label": line["label"],
                    "parent": line.get("parent"),
                    "depth": line.get("depth") or 1,
                    "kind": None,
                    "metric_id": line["id"],
                }
            )
    return rows


def _entity_expenses(income, old):
    """Operating expenses; Incentives expense with DR paid to partners; Other expenses; Total expenses."""
    lines = income.lines
    rows = []
    by_id = {r["id"]: r for r in old}
    operating = by_id.get("expenses.operating")
    if operating:
        rows.append({**operating, "parent": None, "depth": 1, "label": LABELS["L12"]})
        for row in _tree(old, "expenses.operating"):
            rows.append({**row, "depth": row["depth"] - operating["depth"] + 1})
    parts = [(m, 1) for m in ("expenses.incentives", "expenses.distribution") if m in lines]
    if parts:
        income.add(INCENTIVES, LABELS["L13"], parts)
        rows.append(
            {
                "id": "incentives",
                "label": LABELS["L13"],
                "parent": None,
                "depth": 1,
                "kind": None,
                "metric_id": INCENTIVES,
            }
        )
        for metric_id in ("expenses.prime_token", "expenses.stablecoin", "expenses.distribution"):
            if metric_id in lines:
                label = LABELS[EXPENSE_GROUPS[metric_id]]
                income.relabel(metric_id, label)
                rows.append(
                    {
                        "id": metric_id,
                        "label": label,
                        "parent": "incentives",
                        "depth": 2,
                        "kind": None,
                        "metric_id": metric_id,
                    }
                )
    other = by_id.get("expenses.other")
    if other:
        rows.append({**other, "parent": None, "depth": 1, "label": LABELS["L15"]})
        children = {EXPENSE_GROUPS.get(r["metric_id"]): r for r in _tree(old, "expenses.other")}
        unknown = set(children) - set(OTHER_EXPENSE_ORDER)
        if unknown:
            raise ValueError(
                f"{income.prime}: rows under Other expenses the layout does not know: {unknown}"
            )
        for key in OTHER_EXPENSE_ORDER:
            if key in children:
                income.relabel(children[key]["metric_id"], LABELS[key])
                rows.append(
                    {**children[key], "parent": "expenses.other", "depth": 2, "label": LABELS[key]}
                )
    placed = {r["metric_id"] for r in rows} | {"expenses.incentives"}
    missing = [
        r["id"]
        for r in old
        if r.get("metric_id")
        and r["metric_id"] not in placed
        and r["metric_id"]
        not in ("expenses.total", "statement.noninterest_expense", "statement.net_income")
    ]
    if missing:
        raise ValueError(f"{income.prime}: expense rows the layout does not place: {missing}")
    income.relabel("expenses.total", LABELS["L16"])
    income.relabel("statement.noninterest_expense", LABELS["L16"])
    rows.append(_row("noninterest-expense", LABELS["L16"], "expenses.total", "subtotal"))
    rows.append(_row("net-income", LABELS["L17"], "statement.net_income", "total"))
    return rows


# Spark's expense rows are placeholders in the API payload (the dashboard composes them from the pinned
# expense input), so only their groups and labels follow the Sheet here.
SPARK_EXPENSES = {
    "operating": (None, "L12"),
    "incentives": (None, "L13"),
    "own-token": ("incentives", "L13a"),
    "stablecoin": ("incentives", "L13b"),
    "distribution": ("incentives", "L14"),
    "other-expenses": (None, "L15"),
    # Spark's launch liquidity is published beside the expense input's own Token liquidity and listing
    # costs row (both under L15c in the Sheet), so it keeps its own label.
    "launch-liquidity": ("other-expenses", None),
    "licence": ("other-expenses", "L15a"),
    "noninterest-expense": (None, "L16"),
    "net-income": (None, "L17"),
}


def _spark_expenses(income, old):
    by_id = {r["id"]: r for r in old}
    unknown = set(by_id) - set(SPARK_EXPENSES) - {r["id"] for r in _tree(old, "operating")}
    if unknown:
        raise ValueError(f"spark: expense rows the layout does not know: {sorted(unknown)}")
    rows = []

    def put(row_id):
        if row_id not in by_id:
            return
        parent, key = SPARK_EXPENSES[row_id]
        row = by_id[row_id]
        label = LABELS[key] if key else row["label"]
        rows.append(
            {
                **row,
                "parent": parent,
                "depth": 2 if parent else (0 if row["kind"] else 1),
                "label": label,
            }
        )
        income.relabel(row["metric_id"], label)

    put("operating")
    for row in _tree(old, "operating"):
        rows.append({**row, "depth": row["depth"] - by_id["operating"]["depth"] + 1})
    for row_id in (
        "incentives",
        "own-token",
        "stablecoin",
        "distribution",
        "other-expenses",
        "launch-liquidity",
        "licence",
        "noninterest-expense",
        "net-income",
    ):
        put(row_id)
    return rows


def _check(prime, rows, lines):
    ids = set()
    depth = {}
    for row in rows:
        if row["id"] in ids:
            raise ValueError(f"{prime}: layout row {row['id']} repeats")
        ids.add(row["id"])
        if row["kind"] != "section" and row["metric_id"] not in lines:
            raise ValueError(f"{prime}: layout row {row['id']} reads no payload line")
        if row.get("parent"):
            if depth.get(row["parent"]) is None or depth[row["parent"]] + 1 != row["depth"]:
                raise ValueError(
                    f"{prime}: layout row {row['id']} is not one level under its parent"
                )
        depth[row["id"]] = row["depth"]


# ---- balance sheet (line_labels.py, equity_layout.py): Grove, Obex and Osero, whose lines follow the Sheet's rows.
# Keel and Skybase keep their compact balance sheet (cash, receivable, debt, equity), which has none of these rows.

BS_LABELS = {
    "liabilities.deposits": "User deposits",
    "liabilities.other": "Other payables",
    "equity.offchain": "Other contributions",
    "equity.opening": "Opening balance",
    "equity.token_awards": "Add back: Prime token expenses",
    "equity.buybacks": "Token buybacks",
}
EQUITY_ORDER = (
    "equity.capital",
    "equity.opening",
    "equity.retained",
    "equity.token_awards",
    "equity.buybacks",
)


def _nil(line):
    return all(not amount(cell) for cell in line["values"].values())


def _move_under(report, child_id, parent_id):
    """Put a line last under a parent. Where the line has an amount, the parent takes it in (the move is
    within the face line's total: Total liabilities or Total equity keep their cells)."""
    lines = report["lines"]
    by = {line["id"]: line for line in lines}
    child, parent = by.get(child_id), by.get(parent_id)
    if not child or not parent:
        return lines
    if not _nil(child):
        _absorb(report, parent, child)
    lines.remove(child)
    child = {**child, "parent": parent_id, "depth": parent["depth"] + 1}
    at = lines.index(parent) + 1
    while at < len(lines) and _descends(by, lines[at], parent_id):
        at += 1
    lines.insert(at, child)
    return lines


def _absorb(report, parent, child):
    from .entity.project import combine

    periods = report["periods"]
    for period in periods:
        month = period["key"]
        cell = child["values"][month]
        if period["state"] == "future" or not amount(cell):
            continue
        merged = total(
            [(parent["id"], 1, parent["values"][month]), (child["id"], 1, cell)],
            reason="Missing balance components",
        )
        merged.pop("components", None)
        merged["recognition"] = parent["values"][month].get("recognition") or merged["recognition"]
        if parent["values"][month].get("source_ref"):
            merged["source_ref"] = parent["values"][month]["source_ref"]
        parent["values"][month] = merged
    elapsed = [p for p in periods if p["state"] != "future"]
    pick = {"last": elapsed[-1:], "first": elapsed[:1]}.get(parent.get("aggregation"), elapsed)
    cells = [
        parent["values"][p["key"]]
        for p in pick
        if parent["values"][p["key"]].get("applicability") != "not_applicable"
    ]
    parent["total"] = combine(cells) if cells else parent["total"]


def _descends(by, line, ancestor):
    parent = line.get("parent")
    while parent:
        if parent == ancestor:
            return True
        parent = by[parent].get("parent") if parent in by else None
    return False


def apply_balance(prime, report):
    if not report.get("entity_reporting"):
        return _spark_balance(report) if prime == "spark" else report
    if report.get("business_model") == "demand_only":
        return _compact_balance(prime, report)
    by = {line["id"]: line for line in report["lines"]}
    if "equity.opening" not in by:
        return report
    if (
        "equity.of_which.subproxy" not in by
        and by["equity.opening"]["label"] != BS_LABELS["equity.opening"]
    ):
        _entity_balance_layout(prime, report)
    return _entity_balance_rest(prime, report)


def _entity_balance_layout(prime, report):
    lines = report["lines"]
    by = {line["id"]: line for line in lines}
    for key, label in BS_LABELS.items():
        if key in by:
            by[key]["label"] = label
    _move_under(report, "liabilities.other", "liabilities.payables")
    _move_under(report, "equity.offchain", "equity.capital")
    # Equity: the five face lines in the Sheet's order, each with the rows under it.
    by = {line["id"]: line for line in lines}
    start = lines.index(by["equity"]) + 1
    end = lines.index(by["equity.total"])
    block = lines[start:end]
    face = [line for line in block if not line.get("parent")]
    order = [by[k] for k in EQUITY_ORDER if k in by and by[k] in face]
    order += [line for line in face if line not in order]
    rebuilt = []
    for top in order:
        rebuilt.append(top)
        rebuilt.extend(line for line in block if line is not top and _descends(by, line, top["id"]))
    if len(rebuilt) != len(block):
        raise ValueError(f"{prime}: equity rows the layout does not place")
    lines[start:end] = rebuilt
    _of_which(report)
    return report


def _of_which(report):
    """D-312: below Total equity, outside every total, Of which: SubProxy (= Cash: SubProxy) and Of which: other."""
    by = {line["id"]: line for line in report["lines"]}
    cash = by.get("reference.balance.cash.0")
    equity = by.get("equity.total")
    if not cash or not equity or cash.get("label") != "SubProxy":
        return
    rows = []
    for key, label, terms in (
        ("equity.of_which.subproxy", "Of which: SubProxy", [("reference.balance.cash.0", 1)]),
        (
            "equity.of_which.other",
            "Of which: other",
            [("equity.total", 1), ("reference.balance.cash.0", -1)],
        ),
    ):
        values = {}
        for period in report["periods"]:
            month = period["key"]
            if period["state"] == "future":
                values[month] = deepcopy(equity["values"][month])
                continue
            cells = [(t, s, by[t]["values"][month]) for t, s in terms]
            cell = total(cells, reason="Missing balance components")
            cell.pop("components", None)
            if any(amount(c) is None for _, _, c in cells):
                # A split with one side unknown would show all of Total equity as "other": show neither.
                cell.update(
                    value=None,
                    known_value=None,
                    status="unavailable",
                    reason="SubProxy cash or Total equity is unavailable this month",
                )
            elif key == "equity.of_which.other":
                cell["reason"] = "Total equity less SubProxy cash" + (
                    "; some balance components are missing" if cell["status"] == "partial" else ""
                )
            cell["recognition"] = "closing_balance"
            if period.get("revision"):
                cell["source_ref"] = period["revision"]
            values[month] = cell
        elapsed = [p for p in report["periods"] if p["state"] != "future"][-1:]
        line = {
            key: value
            for key, value in equity.items()
            if key not in ("values", "total", "components")
        }
        line.update(
            id=key,
            label=label,
            kind=None,
            depth=1,
            parent="equity.total",
            values=values,
        )
        # Of which: other lists no components: the dashboard checks a line that does against the
        # partial sum of its known parts, and this row shows nothing when one side is unknown.
        # Its cells name the formula instead.
        if key == "equity.of_which.subproxy":
            line["components"] = [{"id": t, "sign": s} for t, s in terms]
        from .entity.project import combine

        line["total"] = combine([values[p["key"]] for p in elapsed])
        rows.append(line)
    at = report["lines"].index(equity) + 1
    report["lines"][at:at] = rows


# ---- the rest of the Sheet's balance sheet (line_labels.py, equity_layout.py, D-078)

# Rows the Sheet shows on every Prime Agent, nil where it has none: the dashboard shows a line that
# carries this flag even when it has no amount.
ALWAYS = "always"


def _elapsed(report):
    return [p for p in report["periods"] if p["state"] != "future"]


def _bare(cell):
    cell = deepcopy(cell)
    cell.pop("components", None)
    cell.pop("missing_components", None)
    return cell


def _entity_balance_cell(period, cells, recognition="closing_balance"):
    """One month of an entity subtotal: the signed sum of its rows, as the entity projection sums them."""
    if period["state"] == "future":
        return _bare(cells[0][2])
    live = [(t, s, c) for t, s, c in cells if c.get("applicability") != "not_applicable"]
    if not live:
        return _bare(cells[0][2])
    cell = total(live, reason="Missing balance components")
    cell.pop("components", None)
    cell["recognition"] = recognition
    if period.get("stale") and amount(cell) is not None and cell["status"] == "available":
        cell.update(
            value=None,
            known_value=str(amount(cell)),
            status="partial",
            reason="Delayed entity source",
        )
    if period.get("revision"):
        cell["source_ref"] = period["revision"]
    return cell


def _entity_last(report, line):
    from .entity.project import combine, inactive

    last = _elapsed(report)[-1:]
    cells = [
        line["values"][p["key"]]
        for p in last
        if line["values"][p["key"]].get("applicability") != "not_applicable"
    ]
    return combine(cells) if cells else inactive("No applicable elapsed period")


def _entity_line(report, key, label, parent=None, depth=0, values=None):
    line = {
        "id": key,
        "label": label,
        "parent": parent,
        "depth": depth,
        "kind": None,
        "aggregation": "last",
        "check": False,
        "values": values or {},
    }
    if values is not None:
        line["total"] = _entity_last(report, line)
    return line


def _entity_sum(report, line, children):
    """Fill an entity line with the sum of its rows (the face line of the rows under it)."""
    line["values"] = {
        p["key"]: _entity_balance_cell(p, [(c["id"], 1, c["values"][p["key"]]) for c in children])
        for p in report["periods"]
    }
    line["total"] = _entity_last(report, line)
    return line


def _entity_nil(report, key, label, template, parent=None, depth=0, recognition="closing_balance"):
    """A row the Sheet shows nil on this Prime Agent ("None."): 0 in every month the statement has a
    source, as the template line has; the template's own cell in the months it has none."""
    values = {}
    for period in report["periods"]:
        cell = template["values"][period["key"]]
        if period["state"] == "future" or amount(cell) is None:
            values[period["key"]] = _bare(cell)
            continue
        nil = {
            "value": "0",
            "known_value": None,
            "status": "available",
            "unit": "USD",
            "recognition": recognition,
            "quality": "supported",
            "basis": "sheet_nil_row",
            "reason": "None.",
            "source_paths": [],
        }
        if period.get("stale"):
            nil.update(
                value=None, known_value="0", status="partial", reason="Delayed entity source"
            )
        if period.get("revision"):
            nil["source_ref"] = period["revision"]
        values[period["key"]] = nil
    return {**_entity_line(report, key, label, parent, depth, values), ALWAYS: True}


def _place(lines, line, after=None, before=None):
    """Put a line after another line and the rows under it, or before a line."""
    if line in lines:
        lines.remove(line)
    by = {x["id"]: x for x in lines}
    if before is not None:
        lines.insert(lines.index(by[before]), line)
        return
    at = lines.index(by[after]) + 1
    while at < len(lines) and _descends(by, lines[at], after):
        at += 1
    lines.insert(at, line)


def _same_totals(prime, before, report, keys):
    by = {line["id"]: line for line in report["lines"]}
    for key in keys:
        for month, cell in by[key]["values"].items():
            was = before[key]["values"][month]
            if amount(cell) != amount(was) or cell["status"] != was["status"]:
                raise ValueError(
                    f"{prime}: {key} {month} would change; the layout moves amounts within it only"
                )


def _entity_balance_rest(prime, report):
    """Grove, Obex, Osero: Investments (line_labels.INVESTMENTS) before Other assets; the shared rows."""
    lines = report["lines"]
    by = {line["id"]: line for line in lines}
    if "assets.investments" in by:
        return report
    before = {k: deepcopy(by[k]) for k in ("assets.total", "liabilities.total", "equity.total")}
    face = by["assets.other"]["depth"]
    investments = _entity_line(report, "assets.investments", "Investments", depth=face)
    _place(lines, investments, before="assets.other")
    children = []
    if "reference.balance.oa.eq" in by:
        eq = by["reference.balance.oa.eq"]
        eq.update(parent="assets.investments", depth=face + 1)
        _place(lines, eq, after="assets.investments")
        children.append(eq)
    if prime == "grove":
        children.append(_grove_galaxy(report, by))
    _entity_sum(report, investments, children)
    others = [line for line in lines if line.get("parent") == "assets.other"]
    _entity_sum(report, by["assets.other"], others)
    # Native documents carry explicit component lists. Move the components
    # with their rows so the investment is still counted once in total assets.
    if by["assets.total"].get("components"):
        terms = by["assets.total"]["components"]
        index = next(i for i, t in enumerate(terms) if t["id"] == "assets.other")
        terms.insert(index, {"id": "assets.investments", "sign": 1})
    for parent, items in ((by["assets.other"], others), (investments, children)):
        if items and (parent.get("components") or by["assets.total"].get("components")):
            parent["components"] = [{"id": item["id"], "sign": 1} for item in items]
    by["assets.investments"] = investments
    for key in (
        "assets.investments",
        "liabilities.deposits",
        "equity.capital",
        "equity.opening",
        "equity.retained",
        "equity.token_awards",
        "equity.buybacks",
    ):
        if key in by:
            by[key][ALWAYS] = True
    _same_totals(prime, before, report, before)
    return report


def _grove_galaxy(report, by):
    """Split Grove's Other assets into SKY (Galaxy deal) and the GROVE/USDC pool (line_labels.py).

    The entity build sums them into one row (grove_balance.rows: the Arrakis vault's USDC leg plus the
    Galaxy deposits); the deposits are the pinned distribution facility movements of grove.json, so the
    pool is that row less them. Every deposit must be among the row's own sources."""
    import json
    from datetime import date
    from importlib.resources import files

    from .entity.grove_balance import _deposits

    config = json.loads(files("settle.revenue.entity").joinpath("grove.json").read_text())
    other = by["reference.balance.oa.other"]
    other["label"] = "GROVE/USDC pool"
    sky = _entity_line(
        report,
        "reference.balance.inv.sky",
        "SKY (Galaxy deal)",
        "assets.investments",
        by["assets.other"]["depth"] + 1,
    )
    for period in report["periods"]:
        month = period["key"]
        cell = other["values"][month]
        if period["state"] == "future" or amount(cell) is None:
            sky["values"][month] = _bare(cell)
            continue
        deposits = _deposits(config, date.fromisoformat(period["actual_cutoff"]))
        refs = [ref for d in deposits for ref in d["source_paths"]]
        events = [d["source_paths"][0] for d in deposits]
        if any(event not in cell["source_paths"] for event in events):
            raise ValueError(f"grove: {month} Other assets does not hold the Galaxy deposits")
        paid = total([(str(i), 1, d) for i, d in enumerate(deposits)]) if deposits else None
        held = amount(paid) if paid else Decimal(0)
        part = {
            **_bare(cell),
            "basis": "distribution_facility_deposit_at_amount_paid",
            "reason": None,
            "quality": "supported",
            "source_paths": sorted(set(refs)),
        }
        field = "value" if cell["status"] == "available" else "known_value"
        part[field] = str(held)
        sky["values"][month] = part
        with localcontext() as ctx:
            ctx.prec = 100
            pool = amount(cell) - held
        cell[field] = str(pool)
        cell["source_paths"] = [p for p in cell["source_paths"] if p not in events]
    sky["total"] = _entity_last(report, sky)
    other["total"] = _entity_last(report, other)
    _place(report["lines"], sky, after="assets.investments")
    by[sky["id"]] = sky
    return sky


# Keel and Skybase: the compact balance sheet in the Sheet's rows (accounting-reference keel/skybase
# statements_by_month.json), the face lines they hold; the lines the payload has keep their cells.
COMPACT_LABELS = {
    "assets.cash": "Cash",
    "assets.sky_receivable": "Receivable from Sky",
    "assets.other": "Other assets",
    "assets.treasury": "Pendle sUSDS positions",
    "assets.prepaid_expenses": "Prepaid expenses",
    "liabilities.sky": "Debt to Sky",
    "equity.capital": "Contributed capital",
    "equity.retained": "Opening retained earnings",
    "equity.current": "Current-year net income",
}


def _compact_balance(prime, report):
    lines = report["lines"]
    by = {line["id"]: line for line in lines}
    if "assets.receivables" in by:
        return report
    if "liabilities.other" not in by or "equity.current" not in by:
        raise ValueError(f"{prime}: compact balance sheet rows differ")
    before = {k: deepcopy(by[k]) for k in ("assets.total", "liabilities.total", "equity.total")}
    template = by["assets.total"]
    face = by["assets.cash"]["depth"]  # the compact statement's face lines sit one level in
    for key, label in COMPACT_LABELS.items():
        if key in by:
            by[key]["label"] = label
    by["liabilities.other"]["label"] = (
        "Expenses accrued, not yet paid" if prime == "skybase" else "Other payables"
    )

    def child(key, parent):
        line = by[key]
        line.update(parent=parent, depth=face + 1)
        return line

    def nil(key, label):
        return _entity_nil(report, key, label, template, depth=face)

    # Assets: Cash, Accounts receivable, Other assets. The Sheet's nil face lines (Investments, User
    # deposits, Opening balance, Add back: Prime token expenses, Token buybacks) are not added: the
    # owner hides them on Keel and Skybase (23 Dec 2026).
    receivables = _entity_line(report, "assets.receivables", "Accounts receivable", depth=face)
    _place(lines, receivables, after="assets.cash")
    rec = [child("assets.sky_receivable", "assets.receivables")]
    _place(lines, rec[0], after="assets.receivables")
    _entity_sum(report, receivables, rec)
    receivables["components"] = [{"id": "assets.sky_receivable", "sign": 1}]
    other = by["assets.other"]
    _place(lines, other, after="assets.receivables")
    rest = [
        child(t["id"], "assets.other")
        for t in other.get("components") or []
        if t["id"] != "assets.sky_receivable"
    ]
    for line in rest:
        _place(lines, line, after="assets.other")
    if rest:
        _entity_sum(report, other, rest)
        other["components"] = [{"id": line["id"], "sign": 1} for line in rest]
    else:  # Keel: no other assets
        empty = nil("assets.other", "Other assets")
        other.update(values=empty["values"], total=empty["total"])
        other.pop("components", None)
    by["assets.total"]["components"] = [
        {"id": k, "sign": 1} for k in ("assets.cash", "assets.receivables", "assets.other")
    ]
    # Liabilities: Debt to Sky, Accounts payable.
    payables = _entity_line(report, "liabilities.payables", "Accounts payable", depth=face)
    _place(lines, payables, after="liabilities.sky")
    owed = child("liabilities.other", "liabilities.payables")
    _place(lines, owed, after="liabilities.payables")
    _entity_sum(report, payables, [owed])
    payables["components"] = [{"id": "liabilities.other", "sign": 1}]
    by["liabilities.total"]["components"] = [
        {"id": k, "sign": 1} for k in ("liabilities.sky", "liabilities.payables")
    ]
    # Equity: Contributed capital, Retained earnings (the opening balance and this year's income).
    retained = _entity_line(report, "equity.retained_earnings", "Retained earnings", depth=face)
    _place(lines, retained, after="equity.capital")
    parts = [child("equity.retained", retained["id"]), child("equity.current", retained["id"])]
    for line in parts:
        _place(lines, line, after=retained["id"])
    _entity_sum(report, retained, parts)
    retained["components"] = [{"id": line["id"], "sign": 1} for line in parts]
    by["equity.total"]["components"] = [
        {"id": k, "sign": 1} for k in ("equity.capital", retained["id"])
    ]
    _same_totals(prime, before, report, before)
    return report


# Spark: the Sheet's rows (accounting-reference Build/raw/tabs/balance_sheet_grid.json, the tab of
# 30 Nov 2026). (line, label, rows under it); a line the payload lacks is a new subtotal of its rows.
def _g(key, label, *rows):
    return (key, label, rows)


def _r(key, label=None):
    return (key, label, None)


SPARK_BALANCE = (
    _g(
        "assets",
        None,
        _g(
            "cash.total",
            "Cash",
            _r("cash", "Wallets and savings vaults"),
            _r("cash.sdai", "sDAI outside the ALM Proxies"),
            _r("bridge_transit", "Assets in bridge transit"),
            _g(
                "savings_idle",
                "Savings vaults, undeployed deposits outside measured cash",
                _r("idle.S56", "Savings USDC"),
                _r("idle.S57", "Savings USDT"),
                _r("idle.S59", "Savings PYUSD"),
                _r("idle.S60", "Savings USDC (Avalanche)"),
                _r("idle.S63", "Savings USDG"),
                _r("idle.arb_usdt", "Savings USDT (Arbitrum)"),
                _r("idle.xlayer_usdc", "Savings USDC (XLayer)"),
                _r("idle.xlayer_usdt", "Savings USDT (XLayer)"),
            ),
        ),
        _g(
            "allocations",
            "Allocations",
            _g(
                "allocations.sparklend",
                "SparkLend",
                _r("position.S1", "USDS market"),
                _r("position.S2", "USDC market"),
                _r("position.S3", "USDT market"),
                _r("position.S4", "DAI market"),
                _r("position.S5", "PYUSD market"),
                _r("position.S70", "RLUSD market"),
                _r("position.S71", "USDG market"),
                _r("position.sparklend_weth", "WETH market"),
            ),
            _g(
                "allocations.aave",
                "Aave",
                *(_r("position." + k) for k in ("S6", "S7", "S8", "S9", "S35", "S41", "S54")),
            ),
            _g(
                "allocations.morpho",
                "Morpho vaults",
                _r("position.S10", "Spark Blue Chip USDC"),
                _r("position.S11"),
                _r("position.S65", "Spark Blue Chip USDT"),
                _r("position.S12"),
                _r("position.S13"),
                _r("position.S34", "Spark USDC (Base)"),
                _r("position.S72", "Sentora RLUSD"),
                _r("position.xlayer_blue_chip_usdc", "Spark Blue Chip USDC (XLayer)"),
            ),
            _g(
                "allocations.maple",
                "Maple",
                _r("position.S14", "Maple syrupUSDC"),
                _r("position.S15"),
            ),
            _r("position.S16", "Ethena sUSDe"),
            _r("position.S30", "USDe"),
            _g(
                "allocations.fluid",
                "Fluid",
                _r("position.S17"),
                _r("position.S36"),
                _r("position.S42"),
            ),
            _g(
                "allocations.uniswap",
                "Uniswap v4",
                _r("position.S61", "PYUSD / USDS"),
                _r("position.S62", "USDT / USDS"),
                _r("position.S66", "RLUSD / USDS"),
            ),
            _g(
                "allocations.curve",
                "Curve",
                _r("position.S25", "PYUSD / USDS"),
                _r("position.S24", "sUSDS / USDT"),
            ),
            _r("position.S18", "Arkis Spark Prime USDC 1"),
            _r("position.S19", "BUIDL-I"),
            _r("position.S20", "JTRSY"),
            _r("position.S21", "USTB"),
            _r("position.S22", "USCC"),
            _r("position.S23", "Anchorage"),
            _r("position.S28", "PYUSD"),
            _r("position.S64", "RLUSD"),
            _r("position.usdg", "USDG"),
            _g(
                "allocations.susds",
                "sUSDS",
                *(_r("position." + k) for k in ("S32", "S37", "S43", "S47", "S51")),
            ),
            _r("position.pau_susdc", "sUSDC"),
            _g(
                "allocations.psm",
                "PSM3",
                _r("position.psm.base", "PSM3 (Base)"),
                _r("position.psm.arbitrum", "PSM3 (Arbitrum)"),
                _r("position.psm.optimism", "PSM3 (Optimism)"),
                _r("position.psm.unichain", "PSM3 (Unichain)"),
            ),
            _r("allocation_gaps", "Other allocation assets"),
        ),
        _g(
            "receivables",
            "Accounts receivable",
            _r("msc_receivable", "Receivable from Sky"),
            _g(
                "reward_receivables",
                "Rewards receivable",
                *(_r("reward_receivable." + k) for k in ("S67", "S68", "S69")),
            ),
            _r("other_receivables", "Other receivables"),
        ),
        _g(
            "nonstable_assets",
            "Non-stable assets",
            _r("idle.S58", "WETH (Savings ETH vault)"),
            _r("nonstable", "Other non-stable tokens"),
        ),
        _g(
            "investments",
            "Investments",
            _r("investment.arkis_safe", "Arkis SAFE"),
            _r("other.investment_deposits", "SKY (Galaxy deal)"),
        ),
        _g(
            "other_assets",
            "Other assets",
            _r("position.steakhouse", "3F x Steakhouse vault"),
            _r("other.subproxy_stable_fees", "SparkLend deposits"),
        ),
    ),
    _g(
        "liabilities",
        None,
        _r("sky_debt", "Debt to Sky"),
        _g(
            "savings",
            "User deposits",
            _g(
                "savings.usdc",
                "Savings USDC",
                _r("savings.S56", "Ethereum"),
                _r("savings.S60", "Avalanche"),
                _r("savings.xlayer_usdc", "XLayer"),
            ),
            _g(
                "savings.usdt",
                "Savings USDT",
                _r("savings.S57", "Ethereum"),
                _r("savings.arb_usdt", "Arbitrum"),
                _r("savings.xlayer_usdt", "XLayer"),
            ),
            _r("savings.S58", "Savings ETH"),
            _r("savings.S59", "Savings PYUSD"),
            _r("savings.S63", "Savings USDG"),
            _r("savings.eliminations", "Controlled-holder share eliminations"),
        ),
        _g(
            "accounts_payable",
            "Accounts payable",
            _r("msc_payable", "Payable to Sky"),
            _r("payables", "Expenses accrued, not yet paid"),
            _g(
                "reward_advances",
                "Other payables",
                _r("reward_advance.S67", "Prepaid issuer rewards: RLUSD"),
                _r("reward_advance.S68", "Prepaid issuer rewards: PYUSD"),
                _r("reward_advance.S69", "Prepaid issuer rewards: USDG"),
            ),
        ),
    ),
    _g(
        "equity",
        None,
        _g(
            "capital",
            "Contributed capital",
            _r("contributed_capital", "Contributions from Sky"),
            _r("funds_from_offchain", "Other contributions"),
        ),
        _g(
            "opening_capital",
            "Opening balance",
            _r("opening_capital.operating_wallets", "Operating wallets"),
            _r("opening_capital.allocation_system", "Allocation system"),
        ),
        _g(
            "retained_earnings",
            "Retained earnings",
            _r("opening_earnings", "Opening retained earnings"),
            _r("current_earnings", "Current-year net income"),
        ),
        _r("token_awards", "Add back: Prime token expenses"),
        _r("buybacks_equity", "Token buybacks"),
    ),
)
SPARK_TOTALS = {
    "assets": "total_assets",
    "liabilities": "total_liabilities",
    "equity": "total_equity",
}
# Rows only some payloads carry. The approved November balance sheet holds the
# D-278 Galaxy deposit, staged with the October–November reconciliation (#377);
# the live builder does not produce that line, so its candidates go without it.
# Opening balance has its two parts (D-103) only under the v5 opening policy; under
# older policies it stays one line.
SPARK_OPTIONAL = {
    "other.investment_deposits",
    # The Sheet's allocations of 22 Dec 2026 (sheet_allocations.py).
    "cash.sdai",
    "position.xlayer_blue_chip_usdc",
    "position.usdg",
    "opening_capital.operating_wallets",
    "opening_capital.allocation_system",
}
# Subtotals of the old layout whose rows the Sheet's layout groups differently.
SPARK_RETIRED = (
    "allocations.arkis",
    "allocations.rwa",
    "allocations.anchorage",
    "allocations.amm",
    "allocations.issuer_tokens",
    "allocations.other_vaults",
)
SPARK_MEMO = {
    "sky_debt_memo": "Sky direct exposure (not part of the balance sheet)",
    "sky_debt_gross": "On-chain debt to Sky",
    "sky_debt_sde": "Less: Sky direct exposure",
}
SPARK_ALWAYS = (
    "capital",
    "opening_capital",
    "retained_earnings",
    "token_awards",
    "buybacks_equity",
    "investments",
    "savings",
)


def _spark_balance(report):
    from .balance_sheet import combine, stock

    lines = report["lines"]
    by = {line["id"]: line for line in lines}
    if "investments" in by:
        return report
    latest = _elapsed(report)[-1]["key"]
    before = {k: deepcopy(by[k]) for k in (*SPARK_TOTALS.values(), "liabilities_equity")}
    out, subtotals = [], []

    def place(node, parent, depth):
        key, label, rows = node
        line = by.get(key)
        if line is None:
            if rows is None:
                if key in SPARK_OPTIONAL:
                    return
                raise ValueError(f"spark: balance sheet has no {key} line")
            line = {
                "id": key,
                "label": label,
                "parent": None,
                "depth": 0,
                "kind": "subtotal",
                "aggregation": "last",
                "components": [],
                "values": {},
            }
            by[key] = line
        if label:
            line["label"] = label
        line.update(parent=parent, depth=depth)
        out.append(line)
        for row in rows or ():
            place(row, key, depth + 1)
        if rows is not None and line["kind"] != "section" and any(r[0] in by for r in rows):
            line.update(kind="subtotal", components=[{"id": r[0], "sign": 1} for r in rows if r[0] in by])
            subtotals.append(line)

    for section in SPARK_BALANCE:
        place(section, None, 0)
        face = by[SPARK_TOTALS[section[0]]]
        face["components"] = [{"id": r[0], "sign": 1} for r in section[2] if r[0] in by]
        out.append(face)
    # Rows under their subtotals first (place() lists a subtotal after the rows under it).
    for line in subtotals:
        for period in report["periods"]:
            month = period["key"]
            cells = [(t["id"], 1, by[t["id"]]["values"][month]) for t in line["components"]]
            line["values"][month] = (
                deepcopy(cells[0][2]) if period["state"] == "future" else combine(cells)
            )
        line["total"] = deepcopy(line["values"][latest])
    for key, face in before.items():
        cells = {
            p["key"]: combine(
                [(t["id"], 1, by[t["id"]]["values"][p["key"]]) for t in by[key]["components"]]
            )
            for p in _elapsed(report)
        }
        for month, cell in cells.items():
            was = face["values"][month]
            # Reordering 100-digit sums can change the last decimal place. Preserve
            # the strict dashboard sum, rejecting any change at accounting precision.
            old, new = amount(was), amount(cell)
            if (old is not None and new is not None and old != new
                    and abs(old - new) <= Decimal("1e-80") and cell["status"] == was["status"]):
                by[key]["values"][month] = cell
                if month == latest:
                    by[key]["total"] = deepcopy(cell)
                continue
            if amount(cell) != amount(was) or cell["status"] != was["status"]:
                raise ValueError(
                    f"spark: {key} {month} would change; the layout moves amounts within it only"
                )
    # D-312: Of which: SubProxy and Of which: other, below Total equity. Spark's measured cash is not
    # split by wallet in this statement, so both stay blank.
    equity = by["total_equity"]
    of_which = []
    for key, label in (
        ("equity.of_which.subproxy", "Of which: SubProxy"),
        ("equity.of_which.other", "Of which: other"),
    ):
        values = {
            p["key"]: deepcopy(equity["values"][p["key"]])
            if p["state"] == "future"
            else stock(reason="SubProxy cash is not split out of Spark's measured cash")
            for p in report["periods"]
        }
        of_which.append(
            {
                "id": key,
                "label": label,
                "parent": "total_equity",
                "depth": 1,
                "kind": None,
                "aggregation": "last",
                "components": [],
                "values": values,
                "total": deepcopy(values[latest]),
                ALWAYS: True,
            }
        )
    at = out.index(equity) + 1
    out[at:at] = of_which
    placed = {line["id"] for line in out}
    rest = [line for line in lines if line["id"] not in placed and line["id"] not in SPARK_RETIRED]
    if any(line["id"] not in SPARK_MEMO and line["id"] != "liabilities_equity" for line in rest):
        raise ValueError(
            "spark: balance sheet lines the layout does not place: "
            + str([line["id"] for line in rest if line["id"] not in SPARK_MEMO])
        )
    for line in rest:
        if line["id"] in SPARK_MEMO:
            line["label"] = SPARK_MEMO[line["id"]]
    for key in SPARK_ALWAYS:
        by[key][ALWAYS] = True
    lines[:] = out + rest
    return report


# ---- the rest of the Sheet's income statement (is_layout.py, D-078, D-281)

# Other income's last three rows (is_layout.py L5b, L5c.1, L5c.2). The settlement engine does not
# measure them yet, so they show as unavailable and stay out of Other income.
UNMEASURED = (
    (
        "L5b",
        "other_income.stablecoin_swaps",
        "stablecoin-swaps",
        "swaps of one cash stablecoin for another (D-284, D-297)",
    ),
    (
        "L5c.1",
        "other_income.other_interest",
        "other-interest-income",
        "interest received outside the allocation system (D-028)",
    ),
    (
        "L5c.2",
        "other_income.unidentified_receipts",
        "unidentified-receipts",
        "stablecoins received from senders not identified",
    ),
)
# Shared rows (is_layout.py: on every Prime Agent's statement, nil where it has none). Keel and Skybase
# have no allocation business: their statements keep none of the allocation rows (dashboard #57).
# Skybase keeps its income rows as they were: the owner hides the Sheet's nil rows there (23 Dec 2026).
SHARED_INCOME_EXEMPT = {"skybase"}
SHARED_ROWS = {
    "interest", "interest-expense", "sky-funding", "funding.sky.net", "funding.savings",
    "net-interest", "demand", "dr", "ar", "demand.distribution_rewards", "demand.agent_rate",
    "curator", "noninterest-income", "net-operating-revenue", "other-income",
    "rewards", "gains", "net-revenue", "operating", "expenses.operating", "incentives",
    "expenses.prime_token", "own-token", "expenses.stablecoin", "stablecoin",
    "expenses.distribution", "distribution", "expenses.other", "other-expenses",
    "expenses.liquidity", "noninterest-expense", "net-income",
}  # fmt: skip
ALLOCATION_ROWS = {"interest", "interest-expense", "sky-funding", "funding.sky.net", "funding.savings", "net-interest"}  # fmt: skip


def _income_cell(income, period, template, value=None, reason=None):
    """A cell of a row the layout adds: nil (value "0") or unmeasured (value None), in the template
    line's months, coverage and provenance."""
    cell = template["values"][period["key"]]
    if (
        period["state"] == "future"
        or cell.get("applicability") == "not_applicable"
        or (value is not None and amount(cell) is None)
    ):
        out = deepcopy(cell)
        out.pop("components", None)
        for field in ("component_ids", "missing_components"):
            out.pop(field, None)
        return out
    out = {
        "value": value,
        "known_value": None,
        "status": "available" if value is not None else "unavailable",
        "unit": "USD",
        "recognition": "accrual",
        "quality": "supported",
        "basis": "sheet_nil_row" if value is not None else "not_measured",
        "reason": "None." if value is not None else reason,
        "source_paths": [],
    }
    if income.entity:
        if value is not None and period.get("stale"):
            out.update(
                value=None, known_value=value, status="partial", reason="Delayed entity source"
            )
        if period.get("revision"):
            out["source_ref"] = period["revision"]
    else:
        out["missing_components"] = []
        out["source_refs"] = list(cell.get("source_refs") or []) if value is not None else []
    return out


def _income_line(income, key, label, template, value=None, reason=None):
    values = {p["key"]: _income_cell(income, p, template, value, reason) for p in income.periods}
    line = {"id": key, "label": label, "aggregation": "leaf", "values": values}
    if income.entity:
        line.update(
            kind=None,
            check=False,
            depth=1,
            parent=None,
            source_aggregation="leaf",
            annual_aggregation="sum",
        )
        cells = [
            values[p["key"]]
            for p in income._elapsed()
            if values[p["key"]].get("applicability") != "not_applicable"
        ]
        line["total"] = income._entity_total(cells)
    else:
        from .statement_rollups import combine

        line["total"] = combine(
            [(p["key"], 1, values[p["key"]]) for p in income.periods if p["state"] != "future"]
        )
    income.report["lines"].append(line)
    income.lines[key] = line
    return line


def _row_after(rows, anchor, row):
    """Insert a layout row after another row and the rows under it."""
    at = next(i for i, r in enumerate(rows) if r["id"] == anchor) + 1
    under = {anchor}
    while at < len(rows) and rows[at].get("parent") in under:
        under.add(rows[at]["id"])
        at += 1
    rows.insert(at, row)


def _shared_income(prime, report):
    if prime in SHARED_INCOME_EXEMPT:
        return report
    if any(row["id"] == UNMEASURED[-1][2] for row in report.get("statement_rows") or []):
        return report
    income = _Income(prime, report)
    lines = income.lines
    rows = report["statement_rows"]
    ids = {r["id"] for r in rows}
    allocation = report.get("business_model") != "demand_only"
    template = next(r["metric_id"] for r in rows if r["id"] == "net-revenue")

    def nil(row_id, metric_id, label, parent, depth, after=None, before=None):
        if metric_id not in lines:
            _income_line(income, metric_id, label, lines[template], value="0")
        row = {
            "id": row_id,
            "label": label,
            "parent": parent,
            "depth": depth,
            "kind": None,
            "metric_id": metric_id,
        }
        if before:
            rows.insert(next(i for i, r in enumerate(rows) if r["id"] == before), row)
        else:
            _row_after(rows, after, row)
        ids.add(row_id)

    # Governance Accessibility Rewards (L1c) is Skybase's alone: no nil row elsewhere (owner, 23 Dec
    # 2026), though the Sheet shows it on every prime.
    # Curator fees (L3), after SparkLend fees.
    if "curator" not in ids:
        before = "revenue.services" if "revenue.services" in ids else "noninterest-income"
        nil("curator", "revenue.curator_fees", LABELS["L3"], None, 1, before=before)
    # User deposit rate (L8b), under Cost of capital.
    if allocation and "interest-expense" in ids:
        if not any(r.get("metric_id") == "funding.savings" for r in rows):
            nil(
                "funding.savings",
                "funding.savings",
                LABELS["L8b"],
                "interest-expense",
                2,
                after="interest-expense",
            )
    # Other income (L5c) and its five rows.
    if "other-income" not in ids:
        parts = (
            ("rewards", "revenue.other_rewards", LABELS["L4"]),
            ("gains", "statement.gains", LABELS["L5"]),
        )
        for _, metric_id, label in parts:
            if metric_id not in lines:
                _income_line(income, metric_id, label, lines[template], value="0")
        income.add(OTHER_INCOME, LABELS["L5c"], [(m, 1) for _, m, _ in parts])
        _row_after(
            rows,
            "net-operating-revenue",
            {**_row("other-income", LABELS["L5c"], OTHER_INCOME), "depth": 1},
        )
        ids.add("other-income")
        for row_id, metric_id, label in parts:
            nil(row_id, metric_id, label, "other-income", 2, after="other-income")
    elif "rewards" not in ids:
        nil("rewards", "revenue.other_rewards", LABELS["L4"], "other-income", 2, before="gains")
    for key, metric_id, row_id, what in UNMEASURED:
        if metric_id not in lines:  # a line the build measures is already in Other income
            _income_line(
                income,
                metric_id,
                LABELS[key],
                lines[template],
                reason="Not measured by the settlement engine yet: " + what,
            )
        _row_after(
            rows,
            "other-income",
            {
                "id": row_id,
                "label": LABELS[key],
                "parent": "other-income",
                "depth": 2,
                "kind": None,
                "metric_id": metric_id,
            },
        )
        ids.add(row_id)
    if prime == "grove":
        _grove_adjusted(income, rows)
    for row in rows:
        shared = row["id"] in SHARED_ROWS or row["id"] in {r[2] for r in UNMEASURED}
        if shared and (allocation or row["id"] not in ALLOCATION_ROWS):
            row[ALWAYS] = True
        if row.get("parent") in ("operating", "expenses.operating") and row["depth"] == 2:
            row[ALWAYS] = True  # the Sheet's five Operating expenses rows (L12a-L12e)
    _check(prime, rows, lines)
    return report


def _grove_adjusted(income, rows):
    """Compensation in cash and in GROVE (L12a.1, L12a.2), and the Adjusted block (L18, D-281).

    Grove's compensation line holds the contributor grant (grants.expenses: budget plus grant); the
    grant is the pinned grove.json terms accrued to each month's cutoff (grants.accrued), the same
    figure the line was built with. Every month that carries it names the terms among its sources."""
    import json
    from datetime import date
    from importlib.resources import files

    from .entity.grants import accrued
    from .verification import digest

    config = json.loads(files("settle.revenue.entity").joinpath("grove.json").read_text())
    terms = config["contributor_grant"]
    compensation = income.lines["expenses.compensation"]
    tokens = {}
    for period in income.periods:
        month = period["key"]
        cell = compensation["values"][month]
        if period["state"] == "future" or amount(cell) is None:
            tokens[month] = _bare(cell)
            continue
        grant = accrued(terms, date.fromisoformat(period["actual_cutoff"]))
        if amount(grant) and month >= "2026-10" and digest(terms) not in cell["source_paths"]:
            raise ValueError(
                f"grove: {month} compensation was not built with the pinned grant terms"
            )
        grant.pop("grant_cumulative_value_usd", None)
        grant["source_ref"] = period["revision"]
        if period.get("stale"):
            grant.update(value=None, known_value=grant["value"], status="partial")
        tokens[month] = grant
    line = {
        "id": "expenses.compensation.prime_tokens",
        "label": LABELS["L12a.2"],
        "aggregation": "leaf",
        "kind": None,
        "check": False,
        "depth": (compensation.get("depth") or 0) + 1,
        "parent": "expenses.compensation",
        "source_aggregation": "leaf",
        "annual_aggregation": "sum",
        "values": tokens,
    }
    line["total"] = income._entity_total(
        [
            tokens[p["key"]]
            for p in income._elapsed()
            if tokens[p["key"]].get("applicability") != "not_applicable"
        ]
    )
    income.report["lines"].append(line)
    income.lines[line["id"]] = line
    cash = income.add(
        "expenses.compensation.cash",
        LABELS["L12a.1"],
        [("expenses.compensation", 1), (line["id"], -1)],
    )
    for key, label in ((cash["id"], LABELS["L12a.1"]), (line["id"], LABELS["L12a.2"])):
        _row_after(
            rows,
            "expenses.compensation",
            {
                "id": key,
                "label": label,
                "parent": "expenses.compensation",
                "depth": 3,
                "kind": None,
                "metric_id": key,
            },
        )
    for key, label, terms_ in (
        ("adjusted.total_expenses", LABELS["L18a"], [("expenses.total", 1)]),
        ("adjusted.less.compensation", LABELS["L18b.1"], [(line["id"], -1)]),
        ("adjusted.less.incentives", LABELS["L18b.2"], [("expenses.prime_token", -1)]),
        ("adjusted.less.liquidity", LABELS["L18b.3"], [("expenses.liquidity", -1)]),
        (
            "adjusted.less",
            LABELS["L18b"],
            [
                ("adjusted.less.compensation", 1),
                ("adjusted.less.incentives", 1),
                ("adjusted.less.liquidity", 1),
            ],
        ),
        (
            "adjusted.expenses",
            LABELS["L18c"],
            [("adjusted.total_expenses", 1), ("adjusted.less", 1)],
        ),
        (
            "adjusted.net_income",
            LABELS["L18d"],
            [("statement.net_revenue", 1), ("adjusted.expenses", -1)],
        ),
    ):
        income.add(key, label, terms_)
    rows.extend(
        [
            {
                "id": "adjusted",
                "label": LABELS["L18"],
                "parent": None,
                "depth": 0,
                "kind": "section",
                "metric_id": None,
            },
            {
                "id": "adjusted.total-expenses",
                "label": LABELS["L18a"],
                "parent": None,
                "depth": 1,
                "kind": None,
                "metric_id": "adjusted.total_expenses",
            },
            {
                "id": "adjusted.less",
                "label": LABELS["L18b"],
                "parent": None,
                "depth": 1,
                "kind": None,
                "metric_id": "adjusted.less",
            },
            {
                "id": "adjusted.less.compensation",
                "label": LABELS["L18b.1"],
                "parent": "adjusted.less",
                "depth": 2,
                "kind": None,
                "metric_id": "adjusted.less.compensation",
            },
            {
                "id": "adjusted.less.incentives",
                "label": LABELS["L18b.2"],
                "parent": "adjusted.less",
                "depth": 2,
                "kind": None,
                "metric_id": "adjusted.less.incentives",
            },
            {
                "id": "adjusted.less.liquidity",
                "label": LABELS["L18b.3"],
                "parent": "adjusted.less",
                "depth": 2,
                "kind": None,
                "metric_id": "adjusted.less.liquidity",
            },
            {
                "id": "adjusted.expenses",
                "label": LABELS["L18c"],
                "parent": None,
                "depth": 0,
                "kind": "subtotal",
                "metric_id": "adjusted.expenses",
            },
            {
                "id": "adjusted.net-income",
                "label": LABELS["L18d"],
                "parent": None,
                "depth": 0,
                "kind": "subtotal",
                "metric_id": "adjusted.net_income",
            },
        ]
    )


# ---- cash flow (line_labels.py CF_ROW_17A/17B, CF_ROW_27; D-160, D-168, D-211, D-257): Spark.

CF_LABELS = {
    "deposits": "Net change in user deposits",
    "funds-from-offchain": "Other contributions",
    "savings-interest-paid": "Interest paid to users",
}
INTEREST_OWED = "interest-owed-to-users"
NET_CASH_CHANGE = (
    "Net increase (decrease) in cash and stablecoin balances"  # every prime's cash flow
)
# The cash-flow model's subtotals, with Interest owed to users (row 17a) after Expenses paid in payables.
CF_CHILDREN = {
    key: [
        *ids[: ids.index("expenses-paid") + 1],
        INTEREST_OWED,
        *ids[ids.index("expenses-paid") + 1 :],
    ]
    if key == "payables"
    else list(ids)
    for key, ids in CHILDREN.items()
}


def apply_cash_flow(prime, report):
    lines = report["lines"]
    by = {line["id"]: line for line in lines}
    if "net-cash-change" in by:
        by["net-cash-change"]["label"] = NET_CASH_CHANGE
    if prime != "spark" or report.get("entity_reporting") or INTEREST_OWED in by:
        return report  # the entity cash flows have no savings vaults and none of these rows
    for key, label in CF_LABELS.items():
        if key in by:
            by[key]["label"] = label
    source = by["other-non-cash"]
    if not by.get("payables"):
        raise ValueError("spark: cash flow has no Change in payables")
    # Interest owed to users: the savings interest accrued in the month, added back (until 21 Dec 2026 in
    # Other non-cash items, D-160). Other non-cash items keeps only what is still unresolved.
    owed = deepcopy(source)
    owed.update(
        id=INTEREST_OWED,
        label="Interest owed to users",
        parent="payables",
        depth=by["payables"]["depth"] + 1,
    )
    for cell in owed["values"].values():
        if amount(cell) is not None:
            cell["reason"] = "Interest accrued to users on the savings vaults, added back (D-160)"
    for month, cell in source["values"].items():
        if cell.get("status") == "future":
            continue
        source["values"][month] = {
            **cell,
            "value": None,
            "known_value": None,
            "status": "unavailable",
            "reason": "Full-cluster noncash adjustments other than interest owed to users are unresolved",
            "source_paths": [],
        }
        # Live D-028 publications also reverse interest retained in positions.
        # Keep that reversal here. Only the depositor accrual belongs under payables.
        refs = cell.get("source_paths", [])
        if "accounting-reference:D-028" in refs:
            from . import sheet_other_income as other

            kept = other.parts("spark", other.INTEREST_IN_POSITIONS).get(month)
            if not kept or other.policy_hash() not in refs or amount(cell) is None:
                raise ValueError(f"Unverified D-028 cash-flow split for {month}")
            accrual = owed["values"][month]
            with localcontext() as ctx:
                ctx.prec = 100
                value = amount(cell) + kept
            missing = "savings-accrual-unavailable" in refs
            accrual.update(value=None, known_value=None if missing else str(value),
                           status="unavailable" if missing else "partial",
                           source_paths=[r for r in refs if r not in {
                               "accounting-reference:D-028", other.policy_hash(), "savings-accrual-unavailable"}])
            source["values"][month].update(
                status="partial", known_value=str(-kept), quality="estimate",
                source_paths=["accounting-reference:D-028", other.policy_hash()],
                reason="Savings interest retained in positions reversed, other adjustments unresolved")
            for part in (accrual, source["values"][month]):
                part.pop("components", None)
                part.pop("missing_components", None)
    after = (
        lines.index(by["expenses-paid"]) + 1
        if "expenses-paid" in by
        else lines.index(by["payables"]) + 1
    )
    lines.insert(after, owed)
    by[INTEREST_OWED] = owed
    if "savings-interest-paid" in by:  # Interest paid to users follows Interest owed to users
        paid = by["savings-interest-paid"]
        lines.remove(paid)
        lines.insert(lines.index(owed) + 1, paid)
    _cash_totals(report, by, [source, owed])
    return report


def _cash_totals(report, by, moved):
    """Recompute the parents from their children, as the cash-flow projection does."""
    before = {key: {m: amount(c) for m, c in by[key]["values"].items()} for key in CF_CHILDREN}
    periods = report["periods"]
    elapsed = [p for p in periods if p["state"] != "future"]
    for line in moved:
        line["total"] = total([(p["key"], 1, line["values"][p["key"]]) for p in elapsed])
    for key, children in CF_CHILDREN.items():
        for p in elapsed:
            cell = total([(c, 1, by[c]["values"][p["key"]]) for c in children if c in by])
            if by[key]["values"][p["key"]].get("source_ref"):
                cell["source_ref"] = by[key]["values"][p["key"]]["source_ref"]
            by[key]["values"][p["key"]] = cell
        by[key]["total"] = total([(p["key"], 1, by[key]["values"][p["key"]]) for p in elapsed])
    for key in CF_CHILDREN:
        if key in ("non-cash", "payables"):
            continue
        for p in elapsed:
            if amount(by[key]["values"][p["key"]]) != before[key][p["key"]]:
                raise ValueError(
                    f"spark: {key} {p['key']} would change; the layout moves amounts within it only"
                )


def rehash(report):
    report.pop("report_hash", None)
    report["report_hash"] = digest(report)
    return report


PASSES = {"income": apply_income, "balance-sheet": apply_balance, "cash-flow": apply_cash_flow}
STATEMENT_TOTALS = {"income": "statement.net_income", "balance-sheet": "equity.total"}


def _preallocation_rewards(report):
    """Later annual component lists include new venues such as E46.
    A missing reward before the first allocation is inapplicable. Preserve
    actual receipts and all missing cells after the first allocation."""
    lines = {line["id"]: line for line in report["lines"]}
    for key, line in lines.items():
        if not key.startswith("rewards.lending.venue."):
            continue
        investment = lines.get(key.replace("rewards.lending.", "investment.", 1))
        if not investment:
            continue
        for month, cell in line["values"].items():
            position = investment["values"].get(month, {})
            if (position.get("applicability") == "not_applicable"
                    and position.get("reason") == "Before first allocation"
                    and cell.get("reason") == "Entity month/row not published"
                    and cell["status"] == "unavailable" and amount(cell) is None):
                cell.update(applicability="not_applicable", reason=position["reason"])
                yield line


def _months_not_covered(prime, view, report):
    """A month an entity statement does not cover (its own total is not applicable, as before the
    prime's statement lifecycle) shows every row as not applicable, not as a missing amount. A few
    lines the projection derives, and the Of which rows, came out of such a month as unavailable;
    no amount moves, and the year total of a line it touches is taken again without that month."""
    if not report.get("entity_reporting"):
        return
    total = next((line for line in report["lines"] if line["id"] == STATEMENT_TOTALS[view]), None)
    if total is None:
        return
    touched = []
    if view == "income" and prime == "grove":
        touched.extend(_preallocation_rewards(report))
    for key, cell in total["values"].items():
        if cell.get("applicability") != "not_applicable":
            continue
        for line in report["lines"]:
            other = line["values"].get(key)
            if (
                other
                and other.get("applicability") != "not_applicable"
                and other.get("status") == "unavailable"
                and other.get("value") is None
                and other.get("known_value") is None
            ):
                other["applicability"] = "not_applicable"
                other["reason"] = cell.get("reason")
                for field in ("components", "component_ids", "missing_components"):
                    other.pop(field, None)
                touched.append(line)
    income = _Income(prime, report)
    for line in {id(line): line for line in touched}.values():
        if view == "balance-sheet":
            line["total"] = _entity_last(report, line)
            continue
        cells = [
            line["values"][p["key"]]
            for p in income._elapsed()
            if line["values"][p["key"]].get("applicability") != "not_applicable"
        ]
        line["total"] = income._entity_total(cells)


def apply(view, prime, report):
    """The Sheet layout of one dashboard payload. A payload the layout changes gets a fresh report hash;
    one it leaves as it is keeps its own, so its revision does not move."""
    before = deepcopy(report)
    if view in PASSES:
        PASSES[view](prime, report)
    if view in STATEMENT_TOTALS:
        _months_not_covered(prime, view, report)
    return report if report == before else rehash(report)

def match_savings_coverage(cash, income):
    """Use the savings accrual's own coverage only for the same amount and cutoff."""
    by = {line["id"]: line for line in cash["lines"]}
    owed = by.get(INTEREST_OWED)
    savings = next((line for line in income["lines"] if line["id"] == "funding.savings"), None)
    if not owed or not savings or income["prime"] != "spark" or cash["prime"] != "spark":
        return
    periods = {p["key"]: p for p in income["periods"]}
    for p in cash["periods"]:
        month = p["key"]
        ref = periods.get(month, {})
        source = savings["values"].get(month)
        cell = owed["values"][month]
        if (not ref.get("actual_cutoff") or ref["actual_cutoff"] != p.get("actual_cutoff")
                or p.get("stale") or ref.get("stale") or not source or source["status"] != "available"
                or amount(source) is None or amount(source) != amount(cell)):
            continue
        cell.update(status="available", value=source["value"], known_value=None,
                    quality=source.get("quality") or "supported")
    _cash_totals(cash, by, [owed])
    rehash(cash)
