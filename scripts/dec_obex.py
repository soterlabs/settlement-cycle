"""MSC close stock uses the posted send/mint. Cash follows the executed spell."""

from scripts.dec_entity_control import run


def calculate(m, bs, cf, inc, data):
    ar, ap, paid = bs("assets.receivables"), bs("liabilities.payables"), cf("sky-demand-receipts")
    if m in data["receipts"]:
        (due,) = [s for s in data["spells"] if s["months"] == [m]]
        (settled,) = [s for s in data["spells"] if (s["spell_utc"] or "")[:7] == m]
        proof = data["receipts"][m]
        if (
            proof["settlement_txs"] != [settled["send_tx"]]
            or settled["send"] != proof["settlement_payments"]
        ):
            raise ValueError("Check spell execution against Obex SubProxy")
        (log,) = [e for e in data["ethereum_receipts"] if e["tx"] == settled["send_tx"]]
        if int(log["raw_units"]) != settled["send"] * 10**18:
            raise ValueError("Settlement transfer amount mismatch")
        ar, ap, paid = due["send"], due["mint"], proof["settlement_payments"]
    return {
        "asset change": ar - bs("assets.receivables"),
        "liability change": ap - bs("liabilities.payables"),
        "equity change": 0,
        "operating change": paid - cf("sky-demand-receipts"),
        "investing change": 0,
        "receivable": ar,
        "payable": ap,
        "cash received": paid,
    }


if __name__ == "__main__":
    run("obex", calculate)


def details(row, m, bs, cf, inc, data, lines):
    if m not in data["receipts"]:
        return
    for k in ("assets.receivables", "reference.balance.ar.sky"):
        bs(k, row["receivable"], replace=True)
    for k in ("liabilities.payables", "reference.balance.ap.sky"):
        bs(k, row["payable"], replace=True)
    cf("sky-demand-receipts", row["cash received"], replace=True)
