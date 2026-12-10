"""Demand Side Buffer (DSB) replenishment — Atlas A.2.4.1.2.1.1.2 / A.2.4.1.2.1.5.5.

Each month the net USDS paid out of the DSB is reimbursed from the Surplus
Buffer at the MSC and recognized as a Step 0 expense in the month covered.
Transition (A.2.4.1.2.1.5.5): the DSB's balance at 00:00 UTC on October 1,
2026 (the Opening Balance) is drawn down first; nothing is replenished or
expensed until it is exhausted.

Classification of the month's USDS transfers:

* **payout** — any transfer out of the DSB.
* **funding** — a mint into the DSB (``from = 0x0``): the MSC spell's
  replenishment or a one-time top-up. A transfer between Sky accounts, never
  an expense, so it is excluded from net outflows.
* **return** — any other transfer in (e.g. unused incentive-campaign funds
  reclaimed from the Merkl distributor). Netted against payouts.

net outflows = payouts − returns. The month's opening and closing on-chain
balances must reconcile to the transfers exactly, or the month fails.

Transition balance: remaining_end = remaining_start − net. Once that goes
below zero, the shortfall is the replenishment and the remaining balance is
0. A month whose returns exceed its payouts leaves a positive remaining
balance that offsets the next months' replenishment, rather than a negative
expense.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

from ..normalize.sources.hypersync_dsb import DsbMonthFlows, DsbTransfer
from datetime import UTC

__all__ = ["DsbMonthly", "compute_dsb_monthly", "load_dsb_monthly",
           "render_dsb_summary", "write_dsb"]

_ZERO_ADDRESS = "0x" + "0" * 40
_BALANCE_TOLERANCE = Decimal("1e-12")


@dataclass(frozen=True)
class DsbMonthly:
    month: str
    dsb: str
    from_block: int
    to_block: int
    opening_balance: Decimal
    closing_balance: Decimal
    payouts: Decimal
    returns: Decimal
    funding: Decimal
    remaining_start: Decimal
    transfers: tuple[tuple[str, DsbTransfer], ...] = field(default_factory=tuple)

    @property
    def net_outflows(self) -> Decimal:
        return self.payouts - self.returns

    @property
    def replenishment(self) -> Decimal:
        """Step 0 expense: the part of net outflows the remaining balance can't cover."""
        return max(self.net_outflows - self.remaining_start, Decimal(0))

    @property
    def remaining_end(self) -> Decimal:
        return max(self.remaining_start - self.net_outflows, Decimal(0))


def _classify(t: DsbTransfer, dsb: str) -> str:
    if t.sender == dsb and t.recipient == dsb:
        return "self"
    if t.sender == dsb:
        return "payout"
    if t.recipient != dsb:
        raise ValueError(f"Transfer {t.transaction_hash}:{t.log_index} does not touch the DSB")
    return "funding" if t.sender == _ZERO_ADDRESS else "return"


def compute_dsb_monthly(flows: DsbMonthFlows, *, remaining_start: Decimal) -> DsbMonthly:
    """Classify, reconcile against on-chain balances and apply the transition."""
    if not remaining_start.is_finite() or remaining_start < 0:
        raise ValueError("DSB remaining Opening Balance must be finite and nonnegative")
    totals = {"payout": Decimal(0), "return": Decimal(0), "funding": Decimal(0), "self": Decimal(0)}
    tagged = []
    for t in flows.transfers:
        if not t.amount.is_finite() or t.amount < 0:
            raise ValueError("Invalid DSB transfer amount")
        kind = _classify(t, flows.dsb)
        totals[kind] += t.amount
        tagged.append((kind, t))
    expected = flows.opening_balance + totals["funding"] + totals["return"] - totals["payout"]
    if abs(expected - flows.closing_balance) > _BALANCE_TOLERANCE:
        raise ValueError(
            f"DSB {flows.month}: opening {flows.opening_balance} + inflows − outflows = "
            f"{expected}, but the closing balance is {flows.closing_balance}"
        )
    return DsbMonthly(
        month=flows.month, dsb=flows.dsb, from_block=flows.from_block, to_block=flows.to_block,
        opening_balance=flows.opening_balance, closing_balance=flows.closing_balance,
        payouts=totals["payout"], returns=totals["return"], funding=totals["funding"],
        remaining_start=remaining_start, transfers=tuple(tagged),
    )


def _usds(x: Decimal) -> str:
    return f"{x:,.2f}"


def render_dsb_summary(r: DsbMonthly) -> str:
    L = [
        f"# DSB — {r.month}",
        "",
        "Demand Side Buffer replenishment (Atlas A.2.4.1.2.1.1.2): the month's net USDS "
        "paid out of the DSB is reimbursed at the MSC and recognized as a Step 0 expense "
        "in the month covered. Transition (A.2.4.1.2.1.5.5): the October 1, 2026 Opening "
        "Balance is drawn down first. Mints into the DSB (MSC replenishments, one-time "
        "top-ups) are transfers between Sky accounts and are excluded.",
        "",
        f"DSB `{r.dsb}`, blocks {r.from_block:,}–{r.to_block:,}.",
        "",
        "## Replenishment",
        "",
        "| Line | USDS |",
        "|---|---:|",
        f"| Opening Balance remaining, start of month | {_usds(r.remaining_start)} |",
        f"| DSB outflows | {_usds(r.payouts)} |",
        f"| Returned to the DSB | -{_usds(r.returns)} |",
        f"| **Net DSB outflows** | **{_usds(r.net_outflows)}** |",
        f"| Opening Balance remaining, end of month | {_usds(r.remaining_end)} |",
        f"| **DSB replenishment (Step 0 expense)** | **{_usds(r.replenishment)}** |",
        "",
        "## Balance reconciliation",
        "",
        "| Line | USDS |",
        "|---|---:|",
        f"| On-chain balance, start of month | {_usds(r.opening_balance)} |",
        f"| Funding from Sky (mints, excluded) | {_usds(r.funding)} |",
        f"| Returns | {_usds(r.returns)} |",
        f"| Outflows | -{_usds(r.payouts)} |",
        f"| **On-chain balance, end of month** | **{_usds(r.closing_balance)}** |",
        "",
        "## Transfers",
        "",
        "| Date (UTC) | Type | Counterparty | USDS | Tx |",
        "|---|---|---|---:|---|",
    ]
    from datetime import datetime
    for kind, t in r.transfers:
        when = datetime.fromtimestamp(t.block_time, tz=UTC).strftime("%Y-%m-%d %H:%M")
        other = t.recipient if kind == "payout" else t.sender
        L.append(f"| {when} | {kind} | `{other}` | {_usds(t.amount)} | `{t.transaction_hash[:10]}…` |")
    L.append("")
    return "\n".join(L)


def write_dsb(r: DsbMonthly, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    prov = {
        "id": "dsb",
        "month": r.month,
        "dsb": r.dsb,
        "blocks": [r.from_block, r.to_block],
        "results": {
            "opening_balance": str(r.opening_balance),
            "closing_balance": str(r.closing_balance),
            "payouts": str(r.payouts),
            "returns": str(r.returns),
            "funding": str(r.funding),
            "net_outflows": str(r.net_outflows),
            "remaining_start": str(r.remaining_start),
            "remaining_end": str(r.remaining_end),
            "replenishment": str(r.replenishment),
        },
        "transfers": [
            {"type": kind, "block": t.block_number, "tx": t.transaction_hash,
             "log_index": t.log_index, "from": t.sender, "to": t.recipient,
             "amount": str(t.amount)}
            for kind, t in r.transfers
        ],
    }
    (out_dir / "provenance.json").write_text(json.dumps(prov, indent=2) + "\n")
    (out_dir / "summary.md").write_text(render_dsb_summary(r))


def load_dsb_monthly(repo_root: Path, label: str) -> dict[str, Decimal]:
    """The month's results from ``settlements/dsb/<label>/provenance.json``."""
    path = repo_root / "settlements" / "dsb" / label / "provenance.json"
    if not path.exists():
        raise FileNotFoundError(
            f"Missing {path.relative_to(repo_root)} — run scripts/run_dsb_2026.py first: "
            "the DSB replenishment is a Step 0 expense in Sky Net Revenue"
        )
    results = json.loads(path.read_text())["results"]
    out = {k: Decimal(v) for k, v in results.items()}
    if any(not v.is_finite() for v in out.values()):
        raise ValueError(f"Non-finite DSB result in {path}")
    return out
