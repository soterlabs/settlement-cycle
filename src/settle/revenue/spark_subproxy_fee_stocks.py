"""Spark-owned, swept stable SparkLend reserves held by the SubProxy."""

from decimal import Decimal, localcontext

from .spark_genesis_capital import SUBPROXY

FEE_TOKENS = {
    "spDAI": "0x4dedf26112b3ec8ec46e7e31ea5e123490b05b8b",
    "spUSDS": "0xc02ab1a5eaa8d1b114ef786d9bde108cd4364359",
}
BALANCE_CALL = "0x70a08231" + SUBPROXY[2:].zfill(64)


def collect(reader):
    balances = {}
    for symbol, token in FEE_TOKENS.items():
        try:
            balances[symbol] = str(reader.number("ethereum", token, "balanceOf(address)", int(SUBPROXY, 16)))
        except Exception:
            balances[symbol] = None
    return balances


def validate(document):
    rows = document["subproxy_fee_stocks"]
    if set(rows) != set(FEE_TOKENS):
        raise ValueError("Invalid SubProxy stable fee inventory")
    for symbol, token in FEE_TOKENS.items():
        units = rows[symbol]
        if units is None:
            continue
        evidence = {
            int(row["result"], 16)
            for row in document["reads"]
            if row["chain"] == "ethereum" and row["method"] == "eth_call"
            and row["contract"].lower() == token and row.get("data") == BALANCE_CALL
            and len(row["result"]) == 66
        }
        if not isinstance(units, str) or not units.isdecimal() or evidence != {int(units)}:
            raise ValueError(f"{symbol} SubProxy fee stock differs from pinned balance")
    with localcontext() as context:
        context.prec = 100
        return sum((Decimal(v) for v in rows.values() if v is not None), Decimal(0)) / 10**18
