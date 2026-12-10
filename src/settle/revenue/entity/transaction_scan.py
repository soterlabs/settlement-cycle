"""Discover owned token flows without inferring revenue from an unknown receipt.

Scans are reporting evidence, never MSC inputs or approved journal entries.
Unknown token contracts are retained in raw units. No token-name/price lookup
or amount/date proximity match is used to classify cross-chain funding.
"""

from collections import Counter, defaultdict
from datetime import UTC, datetime
from decimal import Decimal, localcontext

from ...domain.primes import Chain
from ...domain.sky_tokens import PAR_STABLES_BY_CHAIN
from ...extract.hypersync import _DEFAULT_LOG_FIELDS
from ...extract.transfer_logs import TRANSFER_TOPIC0
from ..cash_flow.collector import boundaries, event
from ..spark_onchain import fetch_logs, topic
from ..spark_reconciliation import unique
from ..verification import canonical, digest

POLICY = "reporting-owned-token-discovery.v1"


def metadata(config):
    result = {}
    for chain, tokens in config["tokens"].items():
        for address, spec in tokens.items():
            result[chain, address] = dict(spec)
    for v in config.get("venues", []):
        for key in ("token", "underlying"):
            spec = v.get(key)
            if spec:
                result.setdefault((v["chain"], spec["address"]), dict(spec))
    for (chain, address), spec in result.items():
        par = bytes.fromhex(address[2:]) in PAR_STABLES_BY_CHAIN.get(Chain(chain), {})
        spec["role"] = (
            "cash"
            if spec.get("cash")
            else "allocation_coin"
            if par or spec.get("symbol") == "USDG"
            else "position"
        )
        spec["par_priced"] = par or spec.get("symbol") == "USDG"
    return result


def funding_pairs(config):
    """Existing reviewed capital proofs identify funding counterparties, not amounts."""
    import json
    from importlib.resources import files

    name = config.get("capital_receipts")
    if not name:
        return set()
    source = json.loads(files(__package__).joinpath(name).read_text())
    return {
        (
            source["chain"],
            "0x" + r["log"]["topics"][1][-40:],
            "0x" + r["log"]["topics"][2][-40:],
            r["log"]["address"],
        )
        for r in source["receipts"]
    }


def analyze(config, start, end, chains, *, capital_pairs=()):
    if start.day != 1 or start > end or (start.year, start.month) != (end.year, end.month):
        raise ValueError("Transaction discovery requires one calendar month or MTD")
    meta, events, candidates = metadata(config), [], []
    missing, malformed = [], []
    txs = defaultdict(list)
    identities = {}
    for chain in sorted(config["wallets"]):
        fact = chains.get(chain)
        if fact is None or fact["status"] != "available":
            missing.append(chain)
            continue
        owners = set(config["wallets"][chain])
        lo, hi = fact["pins"]["opening"]["block"], fact["pins"]["closing"]["block"]
        for row in unique(fact["logs"]):
            day = datetime.fromtimestamp(row.block_time, UTC).date()
            if (
                not row.transaction_hash
                or not lo < row.block_number <= hi
                or not start <= day <= end
                or row.topic0 != TRANSFER_TOPIC0
                or not row.topic1
                or not row.topic2
            ):
                raise ValueError("Invalid or unpinned owned transfer discovery evidence")
            tx_key = chain, row.transaction_hash
            identity = row.block_number, row.block_time
            if tx_key in identities and identities[tx_key] != identity:
                raise ValueError("Inconsistent discovery transaction identity")
            identities[tx_key] = identity
            sender, receiver = "0x" + row.topic1[-40:], "0x" + row.topic2[-40:]
            if (
                len(row.topic1) != 66
                or len(row.topic2) != 66
                or int(row.topic1[2:26], 16)
                or int(row.topic2[2:26], 16)
                or not (sender in owners or receiver in owners)
            ):
                raise ValueError("Discovery transfer is outside the configured wallet perimeter")
            item = event(row, chain)
            item.update(
                id=f"{chain}:{row.transaction_hash}:{row.log_index}",
                date=str(day),
                sender=sender,
                receiver=receiver,
                internal=sender in owners and receiver in owners,
            )
            spec = meta.get((chain, row.address), {})
            item.update(
                symbol=spec.get("symbol"),
                role=spec.get("role", "unknown"),
                par_priced=spec.get("par_priced", False),
                decimals=spec.get("decimals"),
            )
            # ERC721's Transfer indexes its tokenId. It is not an ERC20 amount.
            if row.topic3 is not None:
                item.update(kind="indexed_token_transfer", quantity_raw=None, quantity=None)
            elif len(row.data) == 66 and row.data.startswith("0x"):
                raw = int(row.data, 16)
                decimals = spec.get("decimals")
                if decimals is not None and (type(decimals) is not int or not 0 <= decimals <= 255):
                    raise ValueError("Invalid reviewed scanner token decimals")
                with localcontext() as ctx:
                    ctx.prec = 400
                    quantity = str(Decimal(raw) / 10**decimals) if decimals is not None else None
                item.update(kind="fungible_transfer", quantity_raw=str(raw), quantity=quantity)
            else:
                item.update(kind="unsupported_transfer", quantity_raw=None, quantity=None)
                malformed.append(item["id"])
            events.append(item)
            txs[chain, row.transaction_hash].append(item)
    for (chain, tx), rows in sorted(txs.items()):
        owners = set(config["wallets"][chain])
        tags = set()
        external = [r for r in rows if not r["internal"] and r["quantity_raw"] != "0"]
        for r in external:
            incoming = r["receiver"] in owners
            if (chain, r["sender"], r["receiver"], r["address"]) in capital_pairs:
                tags.add("known_funding_counterparty_receipt")
            elif incoming and any(
                p["chain"] == chain and p["payer"] == r["sender"] and p["token"] == r["address"]
                for p in config.get("income_payers", [])
            ):
                tags.add("configured_distribution_receipt")
            elif incoming and r["sender"] == "0x" + "0" * 40:
                tags.add(
                    "allocation_coin_issuance" if r["role"] == "allocation_coin" else "token_mint"
                )
            elif incoming:
                tags.add("external_token_receipt")
            else:
                tags.add("external_token_payment")
            if r["role"] == "unknown":
                tags.add("unregistered_token")
            if r["kind"] != "fungible_transfer":
                tags.add("nft_or_unsupported_transfer")
        if config["prime"] == "grove":
            from ...normalize.allocation_paxos import TOKEN, WALLET

            if any(r["address"] == TOKEN and r["receiver"] == WALLET for r in external):
                tags.add("paxos_cross_chain_funding")
        roles = {r["role"] for r in external}
        if "cash" in roles and roles & {"allocation_coin", "position"}:
            tags.add("cash_allocation_exchange")
        # A proposed par result is diagnostic only. Mixed gross directions,
        # extra assets/NFTs, and internal-only transfers cannot establish one.
        sides, delta = defaultdict(set), Decimal(0)
        eligible = bool(external) and all(
            r["kind"] == "fungible_transfer"
            and r["quantity"] is not None
            and r["par_priced"]
            and r["role"] in {"cash", "allocation_coin"}
            for r in external
        )
        with localcontext() as ctx:
            ctx.prec = 400
            for r in external:
                sign = 1 if r["receiver"] in owners else -1
                sides[r["address"]].add(sign)
                if eligible:
                    delta += sign * Decimal(r["quantity"])
        unambiguous = (
            eligible
            and roles == {"cash", "allocation_coin"}
            and len(sides) == 2
            and all(len(s) == 1 for s in sides.values())
            and set.union(*sides.values()) == {-1, 1}
        )
        if not external:
            continue
        candidates.append(
            dict(
                id=f"{chain}:{tx}",
                chain=chain,
                transaction=tx,
                tags=sorted(tags),
                event_ids=[r["id"] for r in rows],
                proposed_result_at_par=str(delta) if unambiguous else None,
                review_required=True,
                posting_authorized=False,
                reason="Pattern discovery only; earning period, principal basis and route attribution require an approved adapter",
            )
        )
    events.sort(key=lambda r: (r["chain"], r["block"], r["log_index"]))
    result = dict(
        schema_version=POLICY,
        prime=config["prime"],
        period_start=str(start),
        cutoff=str(end),
        configuration_revision=config["revision"],
        wallets={ch: sorted(wallets) for ch, wallets in config["wallets"].items()},
        scope="ERC20 and ERC721 Transfer logs touching configured wallets; no native-value traces or ERC1155 inventory",
        chains={ch: {k: v for k, v in fact.items() if k != "logs"} for ch, fact in chains.items()},
        events=events,
        candidates=candidates,
        summary=dict(
            status="partial" if missing or malformed else "available",
            transfer_events=len(events),
            candidate_transactions=len(candidates),
            missing_chains=missing,
            unsupported_events=malformed,
            tags=dict(sorted(Counter(t for c in candidates for t in c["tags"]).items())),
            financial_postings=0,
        ),
    )
    result["evidence_hash"] = digest(canonical(result))
    return validate(result)


def collect(config, cutoff, progress=None):
    start = cutoff.replace(day=1)
    chains = {}
    for chain, wallets in sorted(config["wallets"].items()):
        try:
            if not wallets:
                raise ValueError("Transaction discovery requires reviewed wallets")
            pins = boundaries(chain, cutoff)
            lo, hi = pins["opening"]["block"], pins["closing"]["block"]
            if type(lo) is not int or type(hi) is not int or not 0 <= lo <= hi:
                raise ValueError("Transaction discovery has invalid block boundaries")
            who = [topic(a) for a in sorted(wallets)]
            rows = (
                []
                if pins["closing"].get("before_genesis")
                else fetch_logs(
                    chain,
                    [
                        dict(topics=[[TRANSFER_TOPIC0], who]),
                        dict(topics=[[TRANSFER_TOPIC0], [], who]),
                    ],
                    lo + 1,
                    hi,
                    log_fields=[*_DEFAULT_LOG_FIELDS, "transaction_hash"],
                    max_num_logs=100000,
                )
            )
            chains[chain] = dict(status="available", pins=pins, logs=rows)
        except Exception as exc:
            # The enclosing finalized input scope rethrows marked fatal cache errors.
            chains[chain] = dict(status="unavailable", error_type=type(exc).__name__)
        if progress:
            progress(chain, "transaction-discovery:" + chains[chain]["status"])
    return analyze(config, start, cutoff, chains, capital_pairs=funding_pairs(config))


def validate(report):
    if report.get("schema_version") != POLICY or report.get("evidence_hash") != digest(
        {k: v for k, v in report.items() if k != "evidence_hash"}
    ):
        raise ValueError("Discovery evidence hash or schema differs")
    ids = {e["id"] for e in report["events"]}
    if len(ids) != len(report["events"]) or report["summary"]["financial_postings"] != 0:
        raise ValueError("Discovery cannot contain duplicate evidence or financial postings")
    if any(
        c.get("posting_authorized") is not False
        or c.get("review_required") is not True
        or not set(c["event_ids"]) <= ids
        for c in report["candidates"]
    ):
        raise ValueError("Discovery candidates are unapproved and must retain their source events")
    return report
