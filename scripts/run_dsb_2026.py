#!/usr/bin/env python
"""Generate the Demand Side Buffer replenishment reports (settlements/dsb/<YYYY-MM>/).

Run before ``scripts/build_sky_total_2026.py``: from the month set in
``config/dsb.yaml → deduct_from`` the Sky total reads
each month's replenishment from here and fails if it is missing.

Months run in order from ``config/dsb.yaml → transition_start``: the first
month's remaining Opening Balance is the DSB's on-chain USDS balance at
00:00 UTC on its 1st (A.2.4.1.2.1.5.5); each later month starts from the
previous month's remaining balance. Requires ENVIO_API_TOKEN and ETH_RPC.
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

import yaml

_REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_REPO / "src"))

from settle.compute.dsb import compute_dsb_monthly, load_dsb_monthly, write_dsb  # noqa: E402
from settle.domain import Month  # noqa: E402
from settle.normalize.sources.hypersync_dsb import HyperSyncDsbSource  # noqa: E402

_LAST = Month(2026, 11)


def _months(start: Month) -> list[Month]:
    out, m = [], start
    while (m.year, m.month) <= (_LAST.year, _LAST.month):
        out.append(m)
        m = Month(m.year + (m.month == 12), m.month % 12 + 1)
    return out


def _label(m: Month) -> str:
    return f"{m.year}-{m.month:02d}"


def main() -> int:
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")
    if not os.environ.get("ENVIO_API_TOKEN"):
        print("Missing ENVIO_API_TOKEN (hint: `set -a; source .env; set +a`).")
        return 1
    cfg = yaml.safe_load((_REPO / "config" / "dsb.yaml").read_text())
    dsb = cfg["address"]
    start = Month.parse(str(cfg["transition_start"]))
    months = _months(start)
    from _months_arg import filter_by_months
    months = filter_by_months(months, lambda m: (m.year, m.month))

    source = HyperSyncDsbSource()
    print("DSB — Demand Side Buffer replenishment")
    print(f"{'Month':<10} {'net outflows':>16} {'remaining end':>16} {'replenishment':>16}")
    remaining = None
    for month in months:
        flows = source.flows(month, dsb)
        if month == start:
            remaining = flows.opening_balance
        elif remaining is None:
            prev = month.month - 1 or 12
            prev_month = Month(month.year - (month.month == 1), prev)
            remaining = load_dsb_monthly(_REPO, _label(prev_month))["remaining_end"]
        r = compute_dsb_monthly(flows, remaining_start=remaining)
        write_dsb(r, _REPO / "settlements" / "dsb" / _label(month))
        remaining = r.remaining_end
        print(f"{_label(month):<10} {float(r.net_outflows):>16,.2f} "
              f"{float(r.remaining_end):>16,.2f} {float(r.replenishment):>16,.2f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
