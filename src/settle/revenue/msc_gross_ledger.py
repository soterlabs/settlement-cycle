"""Gross MSC claims: cash due from Sky and debt still to be booked to Sky.

Retrospective approved-cycle reporting. Future execution evidence establishes
the approved amount but never clears an earlier closing obligation. This does
not reassign prior-period correction income or change MSC payment calculations.
"""

import json
from datetime import UTC, date, datetime
from decimal import Decimal as D
from decimal import localcontext
from importlib.resources import files

from .cash_flow.collector import TRANSFER
from .verification import digest

VAT = "0x35d1b3f3d7966a1dfe207aa4514c12a259a0492b"
USDS = "0xdc035d45d973e3ec169d2276ddab16f1e407384f"
SUBPROXY = "0x3300f198988e4c9c63f75df86de36421f06af8c4"
URN = "0x691a6c29e9e96dd897718305427ad5d534db16ba"
ILK = b"ALLOCATOR-SPARK-A".ljust(32, b"\0").hex()


def manifest(version="v2"):
    if version not in {"v1", "v2"}:
        raise ValueError("Unsupported gross MSC policy")
    return json.loads(files(__package__).joinpath(f"spark_msc_gross.{version}.json").read_text())


PENDING_BASIS = "approved_msc_pending_execution_v1"


def pending():
    """Approved earning months whose MSC spell has not executed yet.

    Reporting accruals only. These records never enter ``project``: the gross
    ledger stays proof-backed, and a cycle must leave this file when its
    executed record joins the ledger.
    """
    data = json.loads(files(__package__).joinpath("spark_msc_pending.v1.json").read_text())
    ledger = manifest("v2")
    executed = {r["cycle"] for r in ledger["records"]}
    for r in data["records"]:
        if r["cycle"] in executed or r["recognition_date"] <= ledger["coverage_end"]:
            raise ValueError("Pending MSC cycle overlaps the executed gross ledger")
        for leg, expected in (("receivable", "expected_send_usds"), ("payable", "expected_mint_usds")):
            rows = r["components"][leg]
            if any(c["recognition_date"][:7] != r["earned_month"] for c in rows):
                raise ValueError("Pending MSC component is outside its earning month")
            if sum((D(c["amount"]) for c in rows), D(0)) != D(r[expected]):
                raise ValueError("Pending MSC components differ from the instructed total")
    return data


def earned_components(leg, cutoff):
    """Components recognized in the cutoff's earning month, with their basis.

    Executed cycles come from the gross ledger. Beyond its coverage, only an
    approved cycle awaiting execution is used. None outside both.
    """
    policy = manifest("v2")
    if policy["coverage_start"] <= str(cutoff) <= policy["coverage_end"]:
        records, basis = policy["records"], "approved_msc_earned_month_v2"
    else:
        policy = pending()
        records = [r for r in policy["records"] if r["earned_month"] == str(cutoff)[:7]]
        if not records:
            return None
        basis = PENDING_BASIS
    rows = [
        c
        for r in records
        for c in r["components"][leg]
        if c["recognition_date"][:7] == str(cutoff)[:7] and c["recognition_date"] <= str(cutoff)
    ]
    return rows, basis, policy


def funding_correction(cutoff):
    """The D-037 portion of MSC #14, recognized at each earned month end."""
    policy = manifest("v2")
    cycle = next(record for record in policy["records"] if record["cycle"] == 14)
    rows = [
        row for row in cycle["components"]["payable"]
        if row["kind"] == "sky_share" and row["recognition_date"] == str(cutoff)
    ]
    if not rows:
        return None
    return {
        "status": "available",
        "quality": "supported",
        "value": str(sum((D(row["amount"]) for row in rows), D(0))),
        "basis": "D-037 Reconciliation IV Sky funding charge by earning month",
        "source_paths": [*sorted({row["source"] for row in rows}), cycle["execution_tx"]],
    }


def execution(record, proof):
    """Authenticate the approved send and the same spell's allocator debt leg."""
    r, block = proof["receipt"], proof["block"]
    if (
        r["status"] != "0x1"
        or r["transactionHash"].lower() != record["execution_tx"]
        or r["blockHash"] != block["hash"]
        or r["blockNumber"] != block["number"]
    ):
        raise ValueError("Invalid MSC execution receipt")
    executed = datetime.fromtimestamp(int(block["timestamp"], 16), UTC).date().isoformat()
    if executed != record["execution_date"]:
        raise ValueError("MSC execution date differs from chain")
    send = D(record["expected_send_usds"])
    payments = [
        log
        for log in r["logs"]
        if log["address"].lower() == USDS
        and len(log["topics"]) == 3
        and log["topics"][0] == TRANSFER
        and log["topics"][2][-40:].lower() == SUBPROXY[2:]
        and int(log["data"], 16) == int(send * 10**18)
    ]
    if len(payments) != 1:
        raise ValueError("Approved MSC payout not uniquely evidenced")
    raw = proof["ilk_result"]
    if not isinstance(raw, str) or len(raw) != 322:
        raise ValueError("Invalid Vat ilk getter")
    rate = int(raw[66:130], 16)
    grabs = []
    for log in r["logs"]:
        if log["address"].lower() != VAT or not log["topics"]:
            continue
        if not log["topics"][0].startswith("0x7bab3f40"):
            continue
        data = bytes.fromhex(log["data"][2:])
        offset = int.from_bytes(data[:32], "big")
        size = int.from_bytes(data[offset : offset + 32], "big")
        call = data[offset + 32 : offset + 32 + size]
        if len(call) < 196 or call[:4].hex() != "7bab3f40":
            raise ValueError("Malformed Vat grab note")
        args = [call[4 + i * 32 : 36 + i * 32] for i in range(6)]
        if args[0].hex() != ILK or args[1].hex()[-40:] != URN[2:]:
            continue
        dart = int.from_bytes(args[5], "big", signed=True)
        if dart <= 0 or int.from_bytes(args[4], "big", signed=True) != 0:
            raise ValueError("Unsupported allocator debt execution")
        grabs.append((log, dart))
    if len(grabs) != 1 or rate <= 0:
        raise ValueError("MSC allocator debt leg not uniquely evidenced")
    with localcontext() as ctx:
        ctx.prec = 100
        debt = D(grabs[0][1] * rate) / D(10**45)
        # Executive payment helpers take whole USDS and round normalized art up.
        payable = debt.to_integral_value(rounding="ROUND_FLOOR")
        if payable != D(record["expected_mint_usds"]):
            raise ValueError("MSC debt differs from reviewed execution amount")
        if not D(0) <= debt - payable < D(rate) / D(10**45):
            raise ValueError("Debt is not whole-USDS settlement plus normalized rounding")
    return dict(
        receivable=str(send),
        payable=str(payable),
        debt_increment=str(debt),
        executed=executed,
        cash_log=payments[0]["logIndex"],
        debt_log=grabs[0][0]["logIndex"],
    )


def project(cutoff, proofs, policy=None):
    policy = policy or manifest()
    if not policy["coverage_start"] <= str(cutoff) <= policy["coverage_end"]:
        return dict(status="unavailable", reason="Gross MSC ledger outside reviewed coverage")
    rows = []
    seen = set()
    unresolved = []
    with localcontext() as ctx:
        ctx.prec = 100
        totals = dict(receivable=D(0), payable=D(0))
        for r in policy["records"]:
            if r["execution_tx"] in seen:
                raise ValueError("Duplicate MSC execution")
            seen.add(r["execution_tx"])
            if r["execution_tx"] not in proofs:
                return dict(status="unavailable", reason="Missing MSC execution proof")
            e = execution(r, proofs[r["execution_tx"]])
            outstanding = r["recognition_date"] <= str(cutoff) < e["executed"]
            leg_balances = {}
            for leg in totals:
                components = r.get('components', {}).get(leg)
                if components is not None:
                    if (not components or any(not D(c['amount']).is_finite() for c in components)
                            or sum((D(c['amount']) for c in components), D(0)) != D(e[leg])):
                        raise ValueError('Earned-month components differ from executed total')
                    for component in components:
                        date.fromisoformat(component['recognition_date'])
                        if component['recognition_date'] >= e['executed']:
                            raise ValueError('Obligation cannot start after execution')
                    leg_balances[leg] = sum((D(c['amount']) for c in components
                        if c['recognition_date'] <= str(cutoff) < e['executed']), D(0))
                else:
                    leg_balances[leg] = D(e[leg]) if outstanding else D(0)
                totals[leg] += leg_balances[leg]
            outstanding = any(leg_balances.values())
            if outstanding and r.get("recognition_review") != "approved_cycle":
                unresolved.append(r["cycle"])
            rows.append(
                dict(
                    cycle=r["cycle"],
                    recognition_date=r["recognition_date"],
                    source_url=r["source_url"],
                    execution_tx=r["execution_tx"],
                    **({"reconciliation": r["reconciliation"]} if "reconciliation" in r else {}),
                    outstanding=outstanding,
                    **({'components': r['components'], 'outstanding_legs': {k: str(v) for k,v in leg_balances.items()}} if 'components' in r else {}),
                    **e,
                )
            )
    return dict(
        status="partial" if unresolved else "available",
        **{k: str(v) for k, v in totals.items()},
        rows=rows,
        reason="Correction recognition cutoff unresolved for cycles " + str(unresolved)
        if unresolved
        else None,
        basis=policy["basis"],
        policy_hash=digest(policy),
    )


def collect(cutoff, rpc):
    policy = manifest()
    if not policy["coverage_start"] <= str(cutoff) <= policy["coverage_end"]:
        return dict(cutoff=str(cutoff), policy=policy, proofs={}, result=project(cutoff, {}))
    proofs = {}
    try:
        for r in policy["records"]:
            tx = r["execution_tx"]
            receipt = rpc("ethereum", "eth_getTransactionReceipt", [tx])
            block = rpc("ethereum", "eth_getBlockByNumber", [receipt["blockNumber"], False])
            raw = rpc(
                "ethereum",
                "eth_call",
                [{"to": VAT, "data": "0xd9638d36" + ILK}, receipt["blockNumber"]],
            )
            proofs[tx] = dict(
                receipt=receipt,
                block={k: block[k] for k in ("number", "hash", "timestamp")},
                ilk_result=raw,
            )
            execution(r, proofs[tx])
        result = project(cutoff, proofs, policy)
    except Exception as error:
        result = dict(status="unavailable", reason=type(error).__name__)
    return dict(cutoff=str(cutoff), policy=policy, proofs=proofs, result=result)


def validate(document):
    if document["policy"] not in (manifest("v1"), manifest("v2")):
        raise ValueError("Unknown gross MSC policy")
    actual = project(date.fromisoformat(document["cutoff"]), document["proofs"], document["policy"])
    if document["result"]["status"] not in {"available", "partial", "unavailable"}:
        raise ValueError("Invalid gross MSC status")
    if document["result"]["status"] in {"available", "partial"} and document["result"] != actual:
        raise ValueError("Gross MSC ledger differs from evidence")
    return document["result"]
