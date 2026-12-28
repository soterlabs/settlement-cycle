"""Classify observed cash movements; unknown counterparties remain explicit.

No balancing plugs and no assumption that every unrecognised payment is an
allocation. All amounts originate in indexed Transfer/Deposit/Withdraw logs.
"""

import json
from collections import defaultdict
from datetime import UTC, datetime
from decimal import Decimal, localcontext
from functools import cache
from importlib.resources import files

from ...domain.config import load_prime_by_id
from ..verification import digest
from .accuracy import principal_splits
from .collector import TRANSFER
from .config import load
from .liability import ZERO, address
from .liability import split as savings_split
from .model import metric, total
from ..spark_genesis_capital import GRANT_REASON, grant_event
from .reviewed import conversion_complete, identity, index as reviewed_index, match as reviewed_match

def converter_subscription(chain, src, dst, token, tx, index, signed_value):
    """Match the cash leg only. The opposite RLUSD leg is outside measured cash."""
    if (chain != "ethereum" or src != "0x1601843c5e9bc251a3272907010afa41fa18347e"
            or dst != "0xd001ae433f254283fece51d4acce8c53263aa186"):
        return False
    from ..spark_rlusd_conversion import proof

    return any(
        pair["tx_hash"] == tx and pair["pool"] == dst
        and pair["sent"]["log_index"] == index and pair["sent"]["token"] == token
        and Decimal(pair["sent"]["amount_usd"]) == signed_value
        for pair in proof()[0]
    )


CASH_LEAVES = (
    "sky-allocation-receipts",
    "sky-demand-receipts",
    "external-receipts",
    "expenses-paid",
    "savings-interest-paid",
    "sky-direct-deployments",
    "treasury-disposals",
    "allocation-changes",
    "investments",
    "usds-drawn",
    "deposits",
    "sky-contributions",
    "buybacks",
)


def is_cash(config, chain, token, owner):
    meta = config["tokens"][chain].get(token)
    role = config["wallets"][chain].get(owner)
    return bool(
        meta
        and role
        and (
            meta["cash"]
            or (meta["symbol"] in ("PYUSD", "USDG") and role["role"] in ("savings_idle", "intents"))
        )
    )


@cache
def psm3_sky_direct_windows():
    """Spark's Sky-direct designation of PSM3 USDC outside Ethereum, from the same table the settlement uses."""
    from ...domain.sde import load_sde_table

    return tuple(
        e for e in load_sde_table().entries
        if e.prime_id == "spark" and e.kind == "pattern" and e.pattern == "psm3_usdc_non_ethereum"
    )


def psm3_sky_direct(chain, symbol, owner_label, rule, day):
    """A USDC leg between a Spark ALM Proxy and PSM3 outside Ethereum, inside the designation: Sky-direct
    (accounting-reference D-043, D-172), so it is netted in Net change in USDS drawn, not an allocation."""
    return (
        chain != "ethereum"
        and rule.get("kind") == "allocation"
        and rule.get("label") == "PSM3"
        and symbol == "USDC"
        and owner_label.startswith("Spark ALM Proxy")
        and any(e.is_active_on(day) for e in psm3_sky_direct_windows())
    )


def collect_ledger(evidence, *, config=None, disposals=(), sde_principal=(), income_receipts=(), vault_cash=()):
    config = config or load()
    entries = []
    seen = set()
    errors = []
    settled = set()
    savings = savings_split(
        [r for c in evidence["chains"].values() for r in c.get("savings_events", [])],
        config["savings"],
    )
    savings_index = defaultdict(list)
    for e in savings["events"]:
        savings_index[(e["chain"], e["tx_hash"], e["vault"])].append(e)
    redemptions, allocation_failures = principal_splits(evidence.get("accuracy"), config, evidence)
    redemption_index = defaultdict(list)
    for item in redemptions.values():
        redemption_index[(item["chain"], item["tx_hash"], item["vault"])].append(item)
    used_redemptions = set()
    reviewed, reviewed_revision = reviewed_index(config)
    amendments_by_event = {}
    if reviewed_revision:
        from ..spark_anchorage_receipt_interest import records as anchorage_remittances
        from ..spark_launch_liquidity import reviewed_returns
        from ..spark_stablecoin_incentives import records
        from .reviewed import investment_deposits, offchain_funds

        amendments = (
            reviewed_returns() + records() + offchain_funds() + anchorage_remittances()
            + investment_deposits()
        )
        amendments_by_event = {identity(r): r for r in amendments}
        reviewed.update(amendments_by_event)
    from . import spark_payees

    mints = spark_payees.operating_mints() if reviewed_revision else {}
    payees = spark_payees.reviewed_payees() if reviewed_revision else {}
    approved_grant = grant_event()
    income_index = {identity(r): r for r in income_receipts}
    if len(income_index) != len(income_receipts):
        raise ValueError("Duplicate income cash receipt witness")
    vault_index = {identity(r): r for r in vault_cash}
    if len(vault_index) != len(vault_cash):
        raise ValueError("Duplicate treasury vault cash witness")
    settlements = json.loads(files(__package__).joinpath("settlements.json").read_text())["records"]
    by_date = {r["execution_date"]: r for r in settlements}
    prime = load_prime_by_id("spark")
    loan_rules = []
    for _chain, payers in prime.principal_return_overrides.items():
        for payer, rules in payers.items():
            if payer.hex.lower() == "0x49506c3aa028693458d6ee816b2ec28522946872":
                loan_rules = list(rules)

    # One explicit underlying cash leg can be partitioned, but never consumed
    # twice. IDs retain the original log and a component suffix.
    def append(e, line, value, *, quality="supported", reason=None, suffix="cash"):
        identity = f"{e['chain']}:{e['tx_hash']}:{e['log_index']}:{suffix}"
        if identity in seen:
            raise ValueError("Duplicate cash-flow evidence")
        seen.add(identity)
        entries.append(
            {
                "id": identity,
                "source_event_id": f"{e['chain']}:{e['tx_hash']}:{e['log_index']}",
                "chain": e["chain"],
                "block": e["block"],
                "log_index": e["log_index"],
                "tx_hash": e["tx_hash"],
                "timestamp": e["timestamp"],
                "date": datetime.fromtimestamp(e["timestamp"], UTC).date().isoformat(),
                "token": e["address"],
                "from": address(e["topic1"]),
                "to": address(e["topic2"]),
                "line_id": line,
                "amount_usd": str(value),
                "quality": quality,
                "reason": reason,
            }
        )

    with localcontext() as ctx:
        ctx.prec = 100
        for chain, source in sorted(evidence["chains"].items()):
            wallets = config["wallets"][chain]
            tokens = config["tokens"][chain]
            counter = config["counterparties"][chain]
            rows = source.get("events", [])
            by_tx = defaultdict(list)
            for e in rows:
                by_tx[e["tx_hash"]].append(e)
            loan_daily = defaultdict(Decimal)
            for e in rows:
                if (
                    e["topic0"] == TRANSFER
                    and address(e["topic1"]) == "0x49506c3aa028693458d6ee816b2ec28522946872"
                    and address(e["topic2"]) in wallets
                    and e["address"] in tokens
                    and tokens[e["address"]]["symbol"] == "USDC"
                ):
                    loan_daily[datetime.fromtimestamp(e["timestamp"], UTC).date()] += (
                        Decimal(int(e["data"], 16)) / 10 ** tokens[e["address"]]["decimals"]
                    )
            loan_remaining = {}
            loan_verified = {}
            for day, received in loan_daily.items():
                matches = [r for r in loan_rules if r.date == day and abs(r.amount - received) <= 1]
                if len(matches) > 1:
                    raise ValueError("Ambiguous Anchorage split")
                loan_verified[day] = bool(
                    matches
                    and matches[0].capital_amount is not None
                    and matches[0].amount == received
                )
                loan_remaining[day] = (
                    (
                        matches[0].capital_amount
                        if matches[0].capital_amount is not None
                        else received
                    )
                    if matches
                    else Decimal(0)
                )
            for e in sorted(rows, key=lambda r: (r["block"], r["log_index"])):
                if e["topic0"] != TRANSFER or len(e["data"]) != 66 or e["address"] not in tokens:
                    continue
                src, dst = address(e["topic1"]), address(e["topic2"])
                meta = tokens[e["address"]]
                if src == dst:
                    continue
                units = Decimal(int(e["data"], 16))
                value = units / 10 ** meta["decimals"]
                if value == 0:
                    continue
                if payees and chain == "ethereum":
                    mint = mints.get((e["tx_hash"], e["log_index"]))
                    if mint:
                        reason = spark_payees.conversion(mint, e["address"], src, dst, units)
                        append(e, "internal-routing", -value, reason=reason)
                        continue
                    payment = spark_payees.classify(
                        payees, e["tx_hash"], e["log_index"], e["address"], src, dst, units, wallets
                    )
                    if payment:
                        line, signed, reason = payment
                        append(e, line, signed, reason=reason)
                        continue
                # Issuer tokens at ALM are allocations, including rewards.
                # Income/accrual settlement is independent of cash eligibility.
                cash_from, cash_to = (
                    is_cash(config, chain, e["address"], src),
                    is_cash(config, chain, e["address"], dst),
                )
                if cash_from == cash_to:
                    continue
                # A relay between two owned cash accounts is internal only when
                # both exact token/amount legs share the same intermediary and tx.
                relay = dst if cash_from else src
                pair = [
                    other
                    for other in by_tx[e["tx_hash"]]
                    if other["log_index"] != e["log_index"]
                    and other["topic0"] == TRANSFER
                    and other["address"] == e["address"]
                    and other["data"] == e["data"]
                    and (
                        (
                            cash_from
                            and address(other["topic1"]) == relay
                            and is_cash(config, chain, e["address"], address(other["topic2"]))
                        )
                        or (
                            cash_to
                            and address(other["topic2"]) == relay
                            and is_cash(config, chain, e["address"], address(other["topic1"]))
                        )
                    )
                ]
                if relay != ZERO and len(pair) == 1:
                    # Require uniqueness in both directions, not a many-to-one
                    # amount match that could reuse one receipt twice.
                    same = [
                        other
                        for other in by_tx[e["tx_hash"]]
                        if other["topic0"] == TRANSFER
                        and other["address"] == e["address"]
                        and other["data"] == e["data"]
                        and (
                            address(other["topic2"]) == relay
                            if cash_from
                            else address(other["topic1"]) == relay
                        )
                        and is_cash(
                            config,
                            chain,
                            e["address"],
                            address(other["topic1"]) if cash_from else address(other["topic2"]),
                        )
                    ]
                    if len(same) == 1:
                        append(
                            e,
                            "internal-routing",
                            value * (-1 if cash_from else 1),
                            reason="Exact same-token cash relay between owned accounts in one transaction",
                        )
                        continue
                sign = 1 if cash_to else -1
                other = src if sign == 1 else dst
                owner = dst if sign == 1 else src
                day = datetime.fromtimestamp(e["timestamp"], UTC).date()
                rule = counter.get(other, {})
                if other == ZERO and meta["cash"]:
                    opposite = []
                    for sibling in by_tx[e["tx_hash"]]:
                        if (
                            sibling["address"] not in tokens
                            or sibling["log_index"] == e["log_index"]
                            or sibling["topic0"] != TRANSFER
                        ):
                            continue
                        sf, st = address(sibling["topic1"]), address(sibling["topic2"])
                        sm = tokens[sibling["address"]]
                        sc_from, sc_to = (
                            is_cash(config, chain, sibling["address"], sf),
                            is_cash(config, chain, sibling["address"], st),
                        )
                        if sc_from == sc_to:
                            continue
                        ss = 1 if sc_to else -1
                        cp = sf if ss == 1 else st
                        if (
                            ss == -sign
                            and counter.get(cp, {}).get("kind") == "conversion"
                            and Decimal(int(sibling["data"], 16)) / 10 ** sm["decimals"] == value
                        ):
                            opposite.append(sibling)
                    if len(opposite) == 1:
                        append(
                            e,
                            "internal-routing",
                            value * sign,
                            reason="Cash-to-cash converter mint/burn matches the opposite cash leg in the same transaction",
                        )
                        continue

                vault_record = vault_index.get(identity(e))
                if vault_record and reviewed_match(vault_record, e, value * sign):
                    from ..spark_steakhouse import VAULT, USDC
                    if chain != "ethereum" or e["address"] != USDC or not (
                        vault_record["direction"] == "subscription" and sign < 0
                        or vault_record["direction"] == "redemption" and sign > 0 and src == VAULT
                    ):
                        raise ValueError("Treasury vault cash witness differs from its perimeter")
                    if sum(Decimal(p["amount_usd"]) for p in vault_record["parts"]) != value * sign:
                        raise ValueError("Treasury vault cash split does not conserve the original transfer")
                    for part in vault_record["parts"]:
                        append(e, part["line_id"], Decimal(part["amount_usd"]),
                               reason="Verified Steakhouse subscription cost and redeemed yield; monthly accrual recognized separately",
                               suffix=part["suffix"])
                        entries[-1]["principal_evidence"] = {
                            "source_revision": vault_record["source_ref"],
                            "history_digest": vault_record["history_digest"],
                            "semantic_log_index": vault_record["semantic_log_index"],
                        }
                    continue
                if reviewed and reviewed_match(approved_grant, e, value * sign):
                    append(e, "sky-contributions", value * sign, reason=GRANT_REASON)
                    continue
                reviewed_record = reviewed.get(identity(e))
                if reviewed_record and not conversion_complete(
                    reviewed_record, rows if reviewed_record.get("conversion_group") else by_tx[e["tx_hash"]], reviewed, config
                ):
                    append(e, "unclassified", value * sign,
                           reason="Reviewed cash conversion lacks both exact paired cash legs")
                    continue
                # A complete cost-basis witness takes precedence over a reviewed
                # gross redemption. All other matches are exact historical facts.
                verified_basis = any(
                    item["asset"] == e["address"] and item["receiver"] == dst
                    and Decimal(item["assets_units"]) == units
                    for item in redemption_index.get((chain, e["tx_hash"], src), [])
                )
                if (reviewed_record and reviewed_match(reviewed_record, e, value * sign)
                        and not (reviewed_record.get("basis_pending") and verified_basis)):
                    for i, part in enumerate(reviewed_record["parts"]):
                        append(e, part["line_id"], Decimal(part["amount_usd"]),
                               quality=part["quality"], reason=part["reason"],
                               suffix=part.get("suffix", f"reviewed-{i}"))
                        entries[-1]["classification_evidence"] = {
                            "source_revision": digest(reviewed_record)
                            if identity(e) in amendments_by_event else reviewed_revision,
                            "event_id": entries[-1]["source_event_id"],
                            "basis_pending": reviewed_record.get("basis_pending", False),
                        }
                    continue

                income_receipt = income_index.get(identity(e))
                if income_receipt and reviewed_match(income_receipt, e, value * sign):
                    from ..spark_sky_staking import URN, USDS
                    if chain != "ethereum" or src != URN or e["address"] != USDS or sign < 0:
                        raise ValueError("Income receipt differs from reviewed SKY staking perimeter")
                    append(e, "external-receipts", value,
                           reason="Retained RewardPaid and farm-funded SKY staking cash receipt")
                    entries[-1]["classification_evidence"] = {
                        "source_revision": income_receipt["source_ref"],
                        "event_id": entries[-1]["source_event_id"],
                        "reward_log_index": income_receipt["reward_log_index"],
                        "farm_log_index": income_receipt["farm_log_index"],
                    }
                    continue

                # Match Savings semantic events to the actual underlying cash
                # transfer and its external beneficiary, not just a share burn.
                vault = owner if wallets[owner]["role"] == "savings_idle" else None
                matches = (
                    [
                        v
                        for v in savings_index.get((chain, e["tx_hash"], vault), [])
                        if v["direction"] == sign
                        and Decimal(v["assets_units"]) == units
                        and (v["receiver"] == dst if sign < 0 else v["owner"] == dst)
                    ]
                    if vault
                    else []
                )
                if other in wallets:
                    append(
                        e,
                        "allocation-changes",
                        value * sign,
                        quality="estimate",
                        reason="Cash-boundary transfer between Savings idle assets and allocated issuer-stable principal; reward attribution may be mixed",
                    )
                    continue
                if wallets[owner]["role"] == "intents":
                    append(
                        e,
                        "unclassified",
                        value * sign,
                        reason="Queued Savings payout requires its request principal/interest attribution",
                    )
                    continue
                if vault:
                    # For deposits owner is the share beneficiary, not the vault;
                    # match by asset amount and consume each semantic event once.
                    matches = [
                        v
                        for v in savings_index.get((chain, e["tx_hash"], vault), [])
                        if v["direction"] == sign
                        and Decimal(v["assets_units"]) == units
                        and not v.get("_used")
                        and (sign > 0 or v["receiver"] == dst)
                    ]
                    if len(matches) == 1 and matches[0]["owner"] not in wallets:
                        item = matches[0]
                        item["_used"] = True
                        append(
                            e,
                            "deposits",
                            Decimal(item["principal_units"]) / 10 ** meta["decimals"] * sign,
                            reason="Weighted-average deposited principal follows transferred shares",
                            suffix="savings-principal",
                        )
                        if Decimal(item["interest_units"]):
                            append(
                                e,
                                "savings-interest-paid",
                                -Decimal(item["interest_units"]) / 10 ** meta["decimals"],
                                reason="Savings interest paid; excluded from financing principal",
                                suffix="savings-interest",
                            )
                    else:
                        append(
                            e,
                            "unclassified",
                            value * sign,
                            reason="Savings payment lacks a complete principal/interest match",
                        )
                    continue
                if (
                    chain == "ethereum"
                    and owner == "0x3300f198988e4c9c63f75df86de36421f06af8c4"
                    and src == ZERO
                    and meta["symbol"] == "USDS"
                ):
                    record = by_date.get(str(day))
                    if (
                        record
                        and str(day) not in settled
                        and record["expected_send_usds"] is not None
                        and value == Decimal(record["expected_send_usds"])
                    ):
                        settled.add(str(day))
                        demand = Decimal(record["demand_usds"])
                        append(
                            e,
                            "sky-demand-receipts",
                            demand,
                            reason=record["source_url"],
                            suffix="msc-demand",
                        )
                        append(
                            e,
                            "sky-allocation-receipts",
                            value - demand,
                            reason=record["source_url"],
                            suffix="msc-allocation",
                        )
                    else:
                        append(
                            e,
                            "unclassified",
                            value,
                            reason="USDS mint to SubProxy is not matched to a reviewed executed MSC split",
                        )
                elif sign > 0 and any(
                    r["chain"] == chain and r["tx_hash"] == e["tx_hash"].lower()
                    and Decimal(r["amount_usd"]) == value for r in disposals
                ):
                    append(e, "treasury-disposals", value,
                           reason="Verified treasury token disposal cash proceeds; reward income recognized separately")
                elif reviewed_revision and converter_subscription(
                    chain, src, dst, e["address"], e["tx_hash"], e["log_index"], value * sign
                ):
                    append(e, "allocation-changes", -value,
                           reason="Spark USDC deployed through the RLUSD converter")
                elif rule.get("kind") == "borrowing":
                    append(
                        e,
                        "usds-drawn",
                        value * sign,
                        reason="Actual AllocatorBuffer cash movement; Sky-direct attribution separately disclosed",
                    )
                elif (
                    chain == "ethereum"
                    and e["tx_hash"].lower() == "0x4ad39783662761407cc239326f07ebe8102485838934f03a94d1b59bec512c69"
                    and src == "0x49506c3aa028693458d6ee816b2ec28522946872"
                    and meta["symbol"] == "USDC" and sign > 0
                    and value == Decimal("10000017.287194")
                ):
                    append(e, "allocation-changes", value,
                           reason="Verified Anchorage July 21 principal round trip; same witness as MSC correction")
                elif rule.get("kind") == "loan" and meta["symbol"] == "USDC":
                    if sign < 0:
                        append(e, "allocation-changes", -value, reason="Loan principal advanced")
                    else:
                        capital = min(value, loan_remaining.get(day, Decimal(0)))
                        loan_remaining[day] -= capital
                        if capital:
                            append(
                                e,
                                "allocation-changes",
                                capital,
                                quality="supported" if loan_verified.get(day) else "estimate",
                                reason="Reviewed explicit principal split preserves separately identified interest"
                                if loan_verified.get(day)
                                else "Registered principal override; embedded interest may be unresolved",
                                suffix="loan-principal",
                            )
                        if value - capital:
                            append(
                                e,
                                "external-receipts",
                                value - capital,
                                reason="Loan interest receipt after registered principal exclusions",
                                suffix="loan-interest",
                            )
                elif rule.get("kind") == "investment":
                    if (sign < 0 and e["chain"] == "ethereum" and e["log_index"] == 162
                            and e["tx_hash"] == "0xe705d4e288b340d98dc983769e75bed44f1014454adc622fb33491116f043b0a"):
                        # D-237 (accounting-reference 505f039): an ordinary DevCo payment to the
                        # Arkis SAFE payee, not part of the investment. Operating expenses stay on
                        # accrual (D-298), so it reduces Expenses accrued, not yet paid.
                        append(
                            e,
                            "expenses-paid",
                            value * sign,
                            reason="D-237: DevCo payment to the Arkis SAFE payee",
                        )
                    else:
                        append(
                            e,
                            "investments",
                            value * sign,
                            reason="Observed investment cash payment",
                        )
                elif rule.get("kind") == "expense":
                    append(e, "expenses-paid", value * sign, reason=rule["label"])
                elif rule.get("kind") == "unclassified":
                    append(
                        e,
                        "unclassified",
                        value * sign,
                        reason="Unidentified counterparty explicitly acknowledged as unresolved",
                    )
                elif (
                    owner == "0x797b010e0babb493b8dedd6f6ce5cc72778c2bf3"
                    and sign < 0
                    and any(
                        r["address"] == "0xc20059e0317de91738d13af027dfc4a50781b066"
                        and address(r["topic2"]) in wallets
                        for r in by_tx[e["tx_hash"]]
                    )
                ):
                    append(
                        e,
                        "buybacks",
                        -value,
                        reason="Stablecoin spent in transaction receiving SPK into the owned cluster",
                    )
                elif (
                    sign > 0
                    and len(
                        matches := [
                            r
                            for r in redemption_index.get((chain, e["tx_hash"], src), [])
                            if r["asset"] == e["address"]
                            and r["receiver"] == dst
                            and Decimal(r["assets_units"]) == units
                            and (chain, r["tx_hash"], r["log_index"]) not in used_redemptions
                        ]
                    )
                    == 1
                ):
                    item = matches[0]
                    used_redemptions.add((chain, item["tx_hash"], item["log_index"]))
                    append(
                        e,
                        "allocation-changes",
                        Decimal(item["principal_units"]) / 10 ** meta["decimals"],
                        reason="Verified ERC4626 redemption; owned-share subscription cost follows internal transfers",
                        suffix="vault-principal",
                    )
                    witness = {
                        "method": "owned_share_weighted_subscription_cost",
                        "withdrawal_id": f"{chain}:{item['tx_hash']}:{item['log_index']}",
                        "history_digest": item["history_digest"],
                        "principal_units": item["principal_units"],
                        "interest_units": item["interest_units"],
                        "asset": item["asset"],
                    }
                    entries[-1]["principal_evidence"] = witness
                    if Decimal(item["interest_units"]):
                        append(
                            e,
                            "external-receipts",
                            Decimal(item["interest_units"]) / 10 ** meta["decimals"],
                            reason="ERC4626 cash yield above carried subscription principal",
                            suffix="vault-interest",
                        )
                        entries[-1]["principal_evidence"] = witness
                elif rule.get("kind") == "sky_direct":
                    day = datetime.fromtimestamp(e["timestamp"], UTC).date().isoformat()
                    active = rule["start_date"] <= day <= rule["end_date"] and meta["symbol"] == "USDT" and not rule.get("principal_only")
                    append(e, "sky-direct-deployments" if active else "allocation-changes",
                           value * sign, quality="estimate",
                           reason="Observed cash movement on behalf of Sky; funding attribution pending" if active
                           else "AMM cash movement; authenticated LP principal is reclassified separately" if rule.get("principal_only")
                           else "Observed allocation movement outside historical SDE period")
                elif psm3_sky_direct(chain, meta["symbol"], wallets[owner]["label"], rule, day):
                    append(e, "sky-direct-deployments", value * sign,
                           reason="PSM3 USDC outside Ethereum, Sky-direct (config/sky_direct_exposures.yaml); "
                                  "netted in Net change in USDS drawn (accounting-reference D-043, D-172)")
                elif rule.get("kind") in (
                    "allocation",
                    "amm",
                    "sky_direct",
                    "allocation_conversion",
                ):
                    # A redemption includes principal and possibly income. Until
                    # its cost-basis witness is reconciled, preserve gross cash
                    # evidence without asserting that it is all principal.
                    if sign < 0:
                        append(
                            e,
                            "allocation-changes",
                            -value,
                            quality="estimate"
                            if rule["kind"] in ("amm", "sky_direct")
                            else "supported",
                            reason="Observed cash deployed; AMM/Sky-direct funding attribution pending"
                            if rule["kind"] in ("amm", "sky_direct")
                            else "Observed allocation cash subscription",
                        )
                    else:
                        append(
                            e,
                            "allocation-changes",
                            value,
                            quality="estimate",
                            reason="Observed allocation cash redemption; principal/income attribution remains provisional",
                        )
                elif rule.get("kind") in ("bridge", "conversion"):
                    append(
                        e,
                        "internal-routing",
                        value * sign,
                        quality="estimate",
                        reason="Known routing contract; cross-leg/message reconciliation pending",
                    )
                elif sign < 0 and (wallets[owner].get("role") == "operating" or wallets[owner]["label"] in (
                    "Spark Foundation",
                    "Spark Assets Foundation",
                    "Spark DevCo (Phoenix Labs)",
                    "Spark SPK Mid-term Treasury",
                )):
                    append(
                        e,
                        "expenses-paid",
                        -value,
                        quality="estimate",
                        reason="External operating-wallet payment under the supplied policy; payee/category unverified",
                    )
                else:
                    append(
                        e,
                        "unclassified",
                        value * sign,
                        reason="Unclassified cash movement; never inferred to be revenue or allocation capital",
                    )
    entries, sde_failures = reclassify_sde(entries, sde_principal, config)
    return {
        "sde_failures": sde_failures,
        "entries": entries,
        "savings": savings,
        "errors": errors,
        "allocation_failures": allocation_failures,
        "verified_redemptions": len(used_redemptions),
    }


def cash_metrics(evidence, ledger, config=None):
    with localcontext() as ctx:
        ctx.prec = 100
        config = config or load()
        metrics = {}
        rows = ledger["entries"]
        missing = [
            c
            for c, s in evidence["chains"].items()
            if not s.get("events_complete", s.get("status") == "available")
        ]
        leaves = CASH_LEAVES
        if config.get("reviewed_receipts"):
            leaves += ("funds-from-offchain",)
        for key in leaves:
            matching = [r for r in rows if r["line_id"] == key]
            required = (
                ["ethereum"]
                if key
                in (
                    "sky-allocation-receipts",
                    "sky-demand-receipts",
                    "usds-drawn",
                    "buybacks",
                    "investments",
                    "funds-from-offchain",
                )
                else sorted({v["chain"] for v in config["savings"]})
                if key == "deposits"
                else list(config["wallets"])
            )
            complete = all(ch not in missing for ch in required)
            reason = []
            if not complete:
                reason.append(
                    "Missing event coverage: " + ",".join(ch for ch in required if ch in missing)
                )
            if key in ("allocation-changes", "usds-drawn"):
                complete = False
                reason.append(
                    "Sky-direct funding attribution and redemption cost basis not fully reconciled"
                )
            if any(r["quality"] == "estimate" for r in matching):
                complete = False
                reason.append("Some transaction classifications remain provisional")
            if key == "deposits" and (
                ledger["savings"]["failures"]
                or any(
                    r["line_id"] == "unclassified" and ("Savings" in (r.get("reason") or ""))
                    for r in rows
                )
            ):
                complete = False
                reason.append("Some Savings principal/interest histories are incomplete")
            observed = any(ch not in missing for ch in required)
            if key == "sky-contributions":
                observed = bool(matching)
                complete = False
                reason.append("Sky-funded direct seed attribution is not reconciled")
            metrics[key] = metric(
                sum((Decimal(r["amount_usd"]) for r in matching), Decimal(0)) if observed else None,
                complete=complete,
                quality="estimate"
                if any(r["quality"] == "estimate" for r in matching)
                else "supported",
                reason="; ".join(reason) or None,
                refs=["event_ledger." + key],
            )
            metrics[key]["event_count"] = len(matching)
            estimates = defaultdict(list)
            for row in matching:
                if row["quality"] == "estimate":
                    estimates[row["reason"]].append(row)
            metrics[key]["estimate_components"] = [
                {
                    "reason": reason,
                    "amount_usd": str(sum((Decimal(r["amount_usd"]) for r in items), Decimal(0))),
                    "event_count": len(items),
                }
                for reason, items in sorted(estimates.items())
            ]
        metrics["unclassified-net"] = metric(
            sum(
                (Decimal(r["amount_usd"]) for r in rows if r["line_id"] == "unclassified"),
                Decimal(0),
            )
            if len(missing) < len(config["wallets"])
            else None,
            complete=not missing,
            reason="Unclassified movements are disclosed outside statement totals",
            refs=["event_ledger.unclassified"],
        )
        metrics["cash-in-transit"] = metric(
            reason="Authenticated bridge message matching is incomplete; no zero assumed"
        )
        metrics.update(cash_measurements(evidence["chains"], config))
        return metrics


def cash_measurements(chains, config):
    """Project measured cash from the same pinned balances used in collection."""
    metrics = {}
    with localcontext() as ctx:
        ctx.prec = 100
        for side, key in [("opening", "opening-cash"), ("closing", "closing-cash")]:
            known = Decimal(0)
            observed = False
            incomplete = []
            for chain, source in chains.items():
                if not source.get("balances") and not source.get("absence_proof"):
                    incomplete.append(chain)
                    continue
                if source.get("absence_proof"):
                    observed = True
                for r in source.get("balances", []):
                    if not is_cash(config, chain, r["token"], r["owner"]):
                        continue
                    if r.get(side) is None:
                        incomplete.append(chain)
                        continue
                    observed = True
                    known += (
                        Decimal(r[side]) / 10 ** config["tokens"][chain][r["token"]]["decimals"]
                    )
            # ALM issuer-token balances are allocations, regardless of origin.
            # Measured cash uses the same perimeter as classified cash movements.
            metrics[key] = metric(
                known if observed else None,
                complete=False,
                reason="Known par wallet/vault cash; bridge transit reconciliation pending"
                + (
                    "; missing balances: " + ",".join(sorted(set(incomplete))) if incomplete else ""
                ),
                refs=["pinned_balanceOf:" + side],
            )
        metrics["measured-cash"] = metrics["closing-cash"].copy()
        metrics["measured-change"] = total(
            [
                ("closing-cash", 1, metrics["closing-cash"]),
                ("opening-cash", -1, metrics["opening-cash"]),
            ]
        )
    return metrics


def reclassify_sde(entries, sde_principal, config):
    """Pure zero-sum category bridge, reusable for a retained-ledger preview."""
    entries = list(entries)
    seen = {e["id"] for e in entries}
    if len(seen) != len(entries):
        raise ValueError("Duplicate cash-flow evidence")
    # Reclassify authenticated liquidity principal, including netted swap/LP
    # transactions. The paired entries sum to zero: no cash is manufactured.
    sde_failures = []
    for proof in sde_principal:
        if proof.get("status") != "available":
            sde_failures.append("SDE principal source incomplete")
        for item in proof.get("entries", []):
            raw = int(item["principal_raw"])
            if not raw:
                continue
            chain, tx, token, counterparty = (item[k] for k in ("chain", "transaction", "token", "counterparty"))
            rule = config["counterparties"].get(chain, {}).get(counterparty, {})
            expected = {"S24": "0x00836fe54625be242bcfa286207795405ca4fd10", "S62": "0x000000000004444c5dc75cb358380d2e3de08a90"}
            if (rule.get("kind") != "sky_direct" or expected.get(item["venue"]) != counterparty
                    or config["tokens"].get(chain, {}).get(token, {}).get("symbol") != "USDT"):
                raise ValueError("SDE proof scope differs")
            candidates = [r for r in entries if r["chain"] == chain and r["tx_hash"] == tx and r["token"] == token
                          and counterparty in (r["from"], r["to"]) and r["line_id"] == "allocation-changes"]
            if not candidates:
                sde_failures.append("Liquidity change has no matched classified cash boundary: " + tx)
                continue
            base = candidates[0]
            if not rule["start_date"] <= base["date"] <= rule["end_date"]:
                raise ValueError("SDE principal is outside the designation period")
            amount = -Decimal(raw) / 10 ** config["tokens"][chain][token]["decimals"]
            for line, value in (("sky-direct-deployments", amount), ("allocation-changes", -amount)):
                identity = base["id"] + ":sde-reclass:" + item["venue"] + ":" + line
                if identity in seen:
                    raise ValueError("Duplicate SDE principal proof")
                seen.add(identity)
                entries.append({**base, "id": identity, "line_id": line, "amount_usd": str(value),
                    "quality": "supported", "reason": "Zero-sum reclassification of authenticated liquidity principal; swaps remain allocations",
                    "sde_principal_evidence": {**item, "source_ref": proof.get("source_ref")}, "reclassification": True})
    return entries, sde_failures
