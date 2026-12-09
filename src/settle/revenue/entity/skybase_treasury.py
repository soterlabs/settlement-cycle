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


def collect(cutoff, evidence):
    from ..cash_flow.collector import TRANSFER
    from ..spark_reconciliation import unique

    prime = load_prime_by_id("skybase")
    chain = evidence["chains"].get("ethereum", {})
    if chain.get("status") != "available":
        return {"gains": known(reason="Complete treasury chain evidence required")}
    pins = chain["pins"]
    period = Period.from_month(
        Month(cutoff.year, cutoff.month), {Chain.ETHEREUM: pins["closing"]["block"]}, as_of=cutoff
    )
    source = Source(prime, period, {Chain.ETHEREUM: pins["opening"]["block"]})
    holder = int(DSM, 16)
    with localcontext() as ctx:
        ctx.prec = 100

        def value(block):
            parts = []
            for token, fn in [
                (MARKET, "getLpToAssetRate(address,uint32)"),
                (YT, "getYtToAssetRate(address,uint32)"),
            ]:
                balance = (
                    source.number("ethereum", token, "balanceOf(address)", block, holder)
                    if source.code("ethereum", token, block) != "0x"
                    else 0
                )
                rate = (
                    source.number("ethereum", ORACLE, fn, block, int(MARKET, 16), 900)
                    if balance
                    else 0
                )
                parts.append(
                    dict(token=token, shares_raw=str(balance), rate_raw=str(rate), block=block)
                )
            total = sum(
                (Decimal(p["shares_raw"]) * Decimal(p["rate_raw"]) / 10**36 for p in parts),
                Decimal(0),
            )
            return total, parts

        opening, op = value(pins["opening"]["block"])
        closing, cl = value(pins["closing"]["block"])
        share_events = unique(
            source.logs(
                "ethereum",
                [
                    {"address": [SUSDS], "topics": [[TRANSFER], [topic(DSM)]]},
                    {"address": [SUSDS], "topics": [[TRANSFER], [], [topic(DSM)]]},
                ],
            )
        )
        purchase_txs = {
            r.transaction_hash
            for r in share_events
            if "0x" + r.topic1[-40:] == DSM and "0x" + r.topic2[-40:] == ROUTER
        }
        purchases = []
        for tx in sorted(purchase_txs):
            # The actual USDS deposit funding this atomic purchase, not the LP NAV.
            matches = [
                r
                for r in chain.get("events", [])
                if r["tx_hash"] == tx
                and r["address"] == USDS
                and "0x" + r["topic1"][-40:] == DSM
                and "0x" + r["topic2"][-40:] == SUSDS
            ]
            if not matches:
                raise ValueError("Pendle outlay has no actual underlying cash leg")
            purchases.extend(matches)
        paid = sum((Decimal(int(r["data"], 16)) / 10**18 for r in purchases), Decimal(0))
        incentives = Decimal(0)
        incentive_events = []
        for r in chain.get("events", []):
            if r["address"] != USDS:
                continue
            sender, receiver = "0x" + r["topic1"][-40:], "0x" + r["topic2"][-40:]
            sign = (
                1
                if sender == DSM and receiver in INCENTIVE_PAYEES
                else -1
                if receiver == DSM and sender in INCENTIVE_PAYEES | {REIMBURSEMENT}
                else 0
            )
            if sign:
                incentives += sign * Decimal(int(r["data"], 16)) / 10**18
                incentive_events.append(r)
        proof = canonical(
            dict(opening=op, closing=cl, purchases=purchases, incentive_events=incentive_events)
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
            purchases=known(paid, recognition="principal", refs=[ref]),
            stablecoin_incentives=known(incentives, recognition="receipt", refs=[ref]),
            evidence=proof,
            evidence_hash=ref,
        )
