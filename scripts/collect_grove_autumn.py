"""Extract inputs from two pinned checkouts, without importing statement outputs."""

import json
import subprocess
import sys
from decimal import Decimal

from settle.revenue.november_expenses import SOURCE

MSC = "2fab8be04c2eb9199cb433b8725c23a250c5bbdd"
REF = SOURCE.split("@")[1]
COINS = {
    "E14": [
        *"E6 E11 E12 E44 E30 E33 E14 E31 E34 E36 E25".split(),
        "E14 (Diamond PAU)",
        "grove-steakAUSD (Monad)",
    ],
    "USDG": ["USDG held (Robinhood)", "groveUSDG (Robinhood)"],
}


def collect(reports, reference):
    def read(directory, rev, path):
        return subprocess.check_output(["git", "-C", directory, "show", f"{rev}:{path}"]).decode()

    def raw(path):
        return json.loads(
            read(reference, REF, "Build/raw/grove/" + path + ".json"), parse_float=Decimal
        )

    flows = raw("venue_inflows")["venues"]
    cash = raw("net_change_in_allocations")["by_month"]
    prices = raw("reference/partner_token_receipts_priced_2026-12-11")["by_token_and_month"]
    result = {"settlement_reports": MSC, "accounting_reference": REF}
    for month in ["2026-09", "2026-10", "2026-11"]:
        d = raw(month + "/bs_reads")
        if d["read_errors"] or d["month"] != month:
            raise ValueError("Missing balance reads")
        s = d["summary"]
        item = result[month] = {"holdings": {}, "blocks": d["blocks"]}
        for h in d["nonstable"]["holdings"]:
            dest = item["holdings"].setdefault(h["token"], [0, 0])
            dest[0] += h["units"]
            dest[1] += h["value"] or 0
        item["balances"] = {
            "E14": s["allocations_by_venue"].get("E14", {}).get("value") or 0,
            "E41": s["allocations_by_venue"]["E41"]["value"],
            "USDG": next(
                x["value"]
                for x in s["issuer_or_susds_idle_in_alm"]
                if x["token"] == "USDG" and x["chain"] == "robinhood"
            ),
            "vault": next(
                x["value"] for x in s["allocations_not_in_config"] if x["token"] == "groveUSDG"
            ),
        }
        for key in ["E31", "E33", "E34", "E13", "JTRSY (Plume)"]:
            item["balances"][key] = s["allocations_by_venue"].get(key, {}).get("value") or 0
        item["balances"]["E14 (Diamond PAU)"] = sum(
            x["value"]
            for x in s["issuer_or_susds_idle_in_alm"]
            if x["token"] == "AUSD" and x["wallet"] == "Diamond PAU ALM Proxy"
        )
        if month == "2026-09":
            continue
        item["rebates"] = (
            raw("settlements")["partner_rebates"]["by_month"].get(month, {}).get("grove_part", 0)
        )
        item["accord"] = json.loads(
            read(reference, REF, "Build/raw/grove_revenue_share.json"), parse_float=Decimal
        )["earned_by_month"].get(month, 0)
        item["receipts"] = {t: ms[month] for t, ms in prices.items() if month in ms}
        item["flows"] = {}
        for key, ids in COINS.items():
            item["flows"][key] = {
                v: [
                    flows.get(v, {}).get("months", {}).get(month, {}).get("inflow", 0),
                    sum(
                        x["net"] for k, x in cash[month]["lines"].items() if x.get("venue", k) == v
                    ),
                ]
                for v in ids
            }
        item["usdg_receipts"] = flows["USDG held (Robinhood)"]["months"][month]["outside_receipts"]
        # D-119, Bridge.xy USDC proceeds on 16-17 Oct, grove_assemble_statements.py PLUME_CASH.
        item["plume_cash"] = "1484740.59" if month == "2026-10" else "0"
        item["pending"] = flows["E14"]["months"][month].get(
            "of_which_paid_for_and_delivered_after_the_month_end", 0
        )
        item["basin"] = flows["E41"]["months"].get(month, {}).get("inflow", 0)
        item["jtrsy_plume_flow"] = (
            flows.get("JTRSY (Plume)", {}).get("months", {}).get(month, {}).get("inflow", 0)
        )
        item["msc"] = {}
        text = read(reports, MSC, f"reports/grove/{month}/summary.md")
        for line in text.splitlines():
            cols = [v.strip() for v in line.strip("|").split("|")]
            if (
                len(cols) == 11
                and cols[0] in "E8 E9 E10 E11 E12 E13 E20 E21 E22 E30 E38 E42 E43 E44".split()
            ):
                if cols[0] in item["msc"]:
                    raise ValueError("duplicate venue")
                item["msc"][cols[0]] = line
    return result


if __name__ == "__main__":
    print(json.dumps(collect(*sys.argv[1:]), indent=2, default=str))
