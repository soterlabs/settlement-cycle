"""The Sheet layout of the prime dashboard statements (accounting-reference 505f039, 22 Dec 2026).

A display pass over a finished dashboard payload, the way the Sheet's own builds apply
``Build/scripts/is_layout.py`` over their rows: it orders, labels and groups rows and adds the
subtotals the layout needs. It changes no figure. Every line the payload already carries keeps its
cells; a new subtotal is a signed sum of lines already in the payload, with the payload's own
coverage rules; and the totals (Total net revenue, Net income) are the lines they were.

Sources: ``is_layout.py`` (order, parents, labels), ``line_labels.py`` (shared labels),
``is_token_rows.py`` (token rows: the five largest, then "Other tokens").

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
    "L5c": "Other income",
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
    if any(line["id"] == NONINTEREST for line in report["lines"]):
        return report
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
    other = [(slot[k], 1) for k in ("L4", "L5") if slot[k]]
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
    lines = report["lines"]
    by = {line["id"]: line for line in lines}
    if (
        "equity.opening" not in by
        or "equity.of_which.subproxy" in by
        or by["equity.opening"]["label"] == BS_LABELS["equity.opening"]
    ):  # Keel, Skybase: the compact balance sheet
        return report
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


def apply(view, prime, report):
    """The Sheet layout of one dashboard payload. A payload the layout changes gets a fresh report hash;
    one it leaves as it is keeps its own, so its revision does not move."""
    before = deepcopy(report)
    if view in PASSES:
        PASSES[view](prime, report)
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
