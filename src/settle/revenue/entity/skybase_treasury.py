"""Skybase's non-allocator treasury: historical Pendle values and DSM payments."""

from decimal import Decimal, localcontext

from ...domain.config import load_prime_by_id
from ...domain.period import Month, Period
from ...domain.primes import Chain
from ..spark_onchain import Source, topic
from ..verification import canonical, digest
from .project import known

DSM = "0x3f32bc09d41ee699844f8296e806417d6bf61bba"
ORACLE = "0x9a9fa8338dd5e5b2188006f1cd2ef26d921650c2"
MARKET = "0x9c560ebaf78e596cbcc27411d633a74d628dd7dc"
YT = "0xc7b8551c6b286ce0b44952320e940bd3dee58a09"
SUSDS = "0xa3931d71877c0e7a3148cb7eb4463524fec27fbd"
USDS = "0xdc035d45d973e3ec169d2276ddab16f1e407384f"
ROUTER = "0x888888888889758f76e7103c6cbf23abbf58f946"
INCENTIVE_PAYEES = {
    "0x3ef3d8ba38ebe18db133cec108f4d14ce00dd9ae",
    "0xeac6a75e19beb1283352d24c0311de865a867dab",
    "0x477fba4f877feb7b21467a5a1e6e5290ba7cb742",
}
REIMBURSEMENT = "0xd6891d1dffda6b0b1af3524018a1ee2e608785f7"
CASH_ROUTES = {ROUTER, SUSDS, MARKET, "0x9008d19f58aabd9ed0d60971565aa8510560ab41", "0x" + "0" * 40}


def incentive_flows(chain, config):
    """All reviewed dollar cash tokens; campaign fees and returned funds included."""
    from ..cash_flow.collector import TRANSFER

    amount = Decimal(0)
    legs = []
    for event in chain.get("events", []):
        meta = config["tokens"]["ethereum"][event["address"]]
        if (
            event["topic0"] != TRANSFER
            or not meta["cash"]
            or meta["symbol"] not in {"USDS", "USDC", "USDT", "DAI"}
            or meta.get("cash_vault")
        ):
            continue
        sender, receiver = "0x" + event["topic1"][-40:], "0x" + event["topic2"][-40:]
        sign = (
            1
            if sender == DSM and receiver in INCENTIVE_PAYEES
            else -1
            if receiver == DSM and sender in INCENTIVE_PAYEES | {REIMBURSEMENT}
            else 0
        )
        if sign:
            value = sign * Decimal(int(event["data"], 16)) / 10 ** meta["decimals"]
            amount += value
            legs.append(dict(event=event, expense_usd=str(value)))
    return amount, legs


def collect(cutoff, evidence, config):
    from ..cash_flow.collector import TRANSFER
    from ..spark_reconciliation import unique
    from .cash_valuations import verified

    prime = load_prime_by_id("skybase")
    chain = evidence["chains"].get("ethereum", {})
    if chain.get("status") != "available":
        return {"gains": known(reason="Complete treasury chain evidence required")}
    pins = chain["pins"]
    period = Period.from_month(
        Month(cutoff.year, cutoff.month), {Chain.ETHEREUM: pins["closing"]["block"]}, as_of=cutoff
    )
    source = Source(prime, period, {Chain.ETHEREUM: pins["opening"]["block"]})
    owners = set(config["wallets"]["ethereum"])
    cash_values = verified(evidence)
    with localcontext() as ctx:
        ctx.prec = 100

        def value(block):
            parts = []
            for token, fn in [
                (MARKET, "getLpToAssetRate(address,uint32)"),
                (YT, "getYtToAssetRate(address,uint32)"),
            ]:
                balances = {
                    owner: source.number(
                        "ethereum", token, "balanceOf(address)", block, int(owner, 16)
                    )
                    if source.code("ethereum", token, block) != "0x"
                    else 0
                    for owner in sorted(owners)
                }
                rate = (
                    source.number("ethereum", ORACLE, fn, block, int(MARKET, 16), 900)
                    if any(balances.values())
                    else 0
                )
                parts.extend(
                    dict(
                        token=token,
                        owner=owner,
                        shares_raw=str(units),
                        rate_raw=str(rate),
                        block=block,
                    )
                    for owner, units in balances.items()
                )
            return sum(
                (Decimal(p["shares_raw"]) * Decimal(p["rate_raw"]) / 10**36 for p in parts),
                Decimal(0),
            ), parts

        opening, op = value(pins["opening"]["block"])
        closing, cl = value(pins["closing"]["block"])
        transfers = unique(
            source.logs(
                "ethereum",
                [
                    {
                        "address": [MARKET, YT],
                        "topics": [[TRANSFER], [topic(a) for a in sorted(owners)]],
                    },
                    {
                        "address": [MARKET, YT],
                        "topics": [[TRANSFER], [], [topic(a) for a in sorted(owners)]],
                    },
                ],
            )
        )
        deltas = {(token, owner): 0 for token in (MARKET, YT) for owner in owners}
        capital_txs = set()
        for r in transfers:
            sender, receiver = "0x" + r.topic1[-40:], "0x" + r.topic2[-40:]
            units = int(r.data, 16)
            if sender in owners:
                deltas[r.address, sender] -= units
            if receiver in owners:
                deltas[r.address, receiver] += units
            if (sender in owners) != (receiver in owners) and units:
                capital_txs.add(r.transaction_hash)
        starts = {(p["token"], p["owner"]): int(p["shares_raw"]) for p in op}
        ends = {(p["token"], p["owner"]): int(p["shares_raw"]) for p in cl}
        if any(ends[k] - starts[k] != delta for k, delta in deltas.items()):
            raise ValueError("Pendle transfers do not reconcile owned inventory")
        capital = []
        for tx in sorted(capital_txs):
            legs = []
            for r in chain.get("events", []):
                if r["tx_hash"] != tx or not config["tokens"]["ethereum"][r["address"]]["cash"]:
                    continue
                sender, receiver = "0x" + r["topic1"][-40:], "0x" + r["topic2"][-40:]
                if (sender in owners) == (receiver in owners):
                    continue
                peer = receiver if sender in owners else sender
                if peer not in CASH_ROUTES:
                    raise ValueError("Composite Pendle transaction needs reviewed cash-leg scope")
                meta = config["tokens"]["ethereum"][r["address"]]
                identity = f"ethereum:{r['tx_hash']}:{r['log_index']}"
                usd = (
                    Decimal(cash_values["events"][identity])
                    if meta.get("cash_vault")
                    else Decimal(int(r["data"], 16)) / 10 ** meta["decimals"]
                )
                legs.append(dict(event=r, amount_usd=str(usd * (-1 if sender in owners else 1))))
            if not legs:
                raise ValueError("Pendle inventory movement has no proved cash consideration")
            capital.extend(legs)
        paid = -sum((Decimal(p["amount_usd"]) for p in capital), Decimal(0))
        incentives, incentive_events = incentive_flows(chain, config)
        proof = canonical(
            dict(
                opening=op,
                closing=cl,
                position_events=transfers,
                capital_cash_events=capital,
                incentive_events=incentive_events,
            )
        )
        ref = digest(proof)
        return dict(
            opening=known(opening, recognition="closing_balance", quality="estimate", refs=[ref]),
            closing=known(closing, recognition="closing_balance", quality="estimate", refs=[ref]),
            gains=known(
                closing - opening - paid,
                recognition="remeasurement",
                quality="estimate",
                refs=[ref],
            ),
            capital=known(paid, recognition="principal", refs=[ref]),
            stablecoin_incentives=known(incentives, recognition="receipt", refs=[ref]),
            evidence=proof,
            evidence_hash=ref,
        )


def cash_classifications(fact):
    if not fact or not fact.get("evidence"):
        return {}
    if digest(fact["evidence"]) != fact["evidence_hash"]:
        raise ValueError("Treasury cash evidence changed")
    result = {}
    for entry in fact["evidence"]["capital_cash_events"]:
        r = entry["event"]
        identity = f"ethereum:{r['tx_hash']}:{r['log_index']}"
        if identity in result:
            raise ValueError("Treasury cash leg booked twice")
        result[identity] = dict(
            line="investments", amount=Decimal(entry["amount_usd"]), token=r["address"]
        )
    for entry in fact["evidence"]["incentive_events"]:
        r = entry["event"]
        identity = f"ethereum:{r['tx_hash']}:{r['log_index']}"
        if identity in result:
            raise ValueError("Treasury cash leg booked twice")
        result[identity] = dict(
            line="incentives-in-net-income",
            amount=-Decimal(entry["expense_usd"]),
            token=r["address"],
        )
    return result
