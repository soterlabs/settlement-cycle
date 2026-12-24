"""Keep the precise accrual and independently compare whole USDS settlement instructions."""

from scripts.dec_entity_control import MONTHS, run


def calculate(m, bs, cf, inc, data):
    spells = data["spells"]
    executed = sum(s["send"] for s in spells if (s["spell_utc"] or "")[:7] == m)
    if executed != cf("sky-demand-receipts"):
        raise ValueError("Keel payment mismatch")
    earned = sum(inc("statement.net_income", t) for t in MONTHS if data["start"] <= t <= m)
    paid = sum(s["send"] for s in spells if s["spell_utc"] and s["spell_utc"][:7] <= m)
    accrued = earned - paid
    if accrued != bs("assets.receivables"):
        raise ValueError("Keel receivable no longer rolls")
    # Earlier spells contain later true-ups. Compare only after those have executed.
    (due,) = [s for s in spells if s["months"] == [m]]
    return {
        "asset change": 0,
        "liability change": 0,
        "equity change": 0,
        "operating change": 0,
        "investing change": 0,
        "paid": executed,
        "accrued less payments": accrued,
        "whole send less accrual": due["send"] - accrued if m >= "2026-07" else None,
    }


if __name__ == "__main__":
    run("keel", calculate)
