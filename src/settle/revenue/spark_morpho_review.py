"""Financial reporting only. D-030 retains the self fee in allocation income."""

import json
from calendar import monthrange
from decimal import Decimal as D
from decimal import localcontext
from functools import cache
from importlib.resources import files

from .verification import digest

FILE = "spark_morpho_review.json"
REWARD = "investment.venue.base_merkl_morpho"
MERKL = "0x3ef3d8ba38ebe18db133cec108f4d14ce00dd9ae"


@cache
def proof():
    return json.loads(files(__package__).joinpath(FILE).read_text())


def vault_income(record, external, rebate):
    """Return net supply before the existing rollup adds the self rebate once."""
    with localcontext() as ctx:
        ctx.prec = 100
        gross = D(record["closing"] - record["opening"] - record["net"]).scaleb(-6)
        return gross - D(external) - D(rebate)


def reviewed(document):
    day = document["cutoff"]
    if int(day[8:]) != monthrange(int(day[:4]), int(day[5:7]))[1]:
        return {}
    result = {}
    for venue, record in proof()["vaults"].get(day[:7], {}).items():
        if (document["opening_pins"]["ethereum"], document["closing_pins"]["ethereum"]) != (
            record["start"],
            record["end"],
        ):
            raise ValueError("Blue Chip USDT evidence outside source pins")
        result[venue] = record
    return result


def base_income(treasury):
    item = treasury.get("rewards", {}).get("morpho_base", {})
    if item.get("status") != "available" or not item.get("receipts"):
        return None
    return dict(
        status="available",
        quality="supported",
        value=item["value"],
        basis="Base Merkl MORPHO at receipt",
        source_paths=[e["tx"] for e in item["receipts"]],
    )


def base_changes(month):
    """Rebuild the increment over the old ALM-only perimeter for the retained release."""
    from .spark_treasury import OPS
    from .spark_onchain import BASE_ALM
    data = proof()["base"]
    claim, move = data["reward"], data["move"]
    if (
        claim["src"] != MERKL
        or claim["dst"] != BASE_ALM
        or move["dst"] != OPS
        or claim["dst"] != move["src"]
        or claim["units"] != move["units"]
        or data["ops"]["53350926"]
    ):
        raise ValueError("Inconsistent Merkl transfer")
    units = D(claim["units"]).scaleb(-18)

    def value(block):
        if data["ops"][block] != claim["units"]:
            raise ValueError("Base Ops holding changed")
        return units * D(data["marks"][block]["price"])

    if month == "2026-11":
        closing = value("64464121")
        # Original ALM-only bridge treated the Ops transfer as an exit at its transfer price.
        return (
            units * D(claim["quote"]["price"]),
            closing - units * D(move["quote"]["price"]),
            closing,
        )
    if month == "2026-12":
        closing = value("67920121")
        return D(0), closing - value("64464121"), closing
    return D(0), D(0), D(0)


def blue_chip(document, source=None):
    """Continue the same calculation on the active vault after the retained releases."""
    from ..extract.transfer_logs import TRANSFER_TOPIC0
    from .spark_onchain import CURATORS, ETH_ALM, topic

    if document["cutoff"] < "2026-12-01":
        return reviewed(document)
    start, end = (document[k]["ethereum"] for k in ("opening_pins", "closing_pins"))
    token = next(v[2] for v in CURATORS if v[0] == "S65")
    if source is None:
        record = document["blue_chip_usdt"]["S65"]
        if (record["vault"], record["start"], record["end"]) != (token, start, end) or not record[
            "digest"
        ]:
            raise ValueError("Blue Chip USDT boundary mismatch")
        return {"S65": record}

    def stock(block):
        shares = source.number("ethereum", token, "balanceOf(address)", block, int(ETH_ALM, 16))
        return source.number("ethereum", token, "convertToAssets(uint256)", block, shares)

    usdt = "0xdac17f958d2ee523a2206206994597c13d831ec7"
    logs = source.logs(
        "ethereum",
        [
            {"address": [usdt, token], "topics": [[TRANSFER_TOPIC0], [topic(ETH_ALM)]]},
            {"address": [usdt, token], "topics": [[TRANSFER_TOPIC0], [], [topic(ETH_ALM)]]},
        ],
    )
    rows = []
    for event in logs:
        sender, receiver = ("0x" + x[-40:].lower() for x in (event.topic1, event.topic2))
        if event.address.lower() == token:
            if "0x" + "0" * 40 not in (sender, receiver) and int(event.data, 16):
                raise ValueError("Unpriced in-kind Blue Chip USDT movement")
        elif {sender, receiver} == {ETH_ALM, token}:
            rows.append(
                (
                    event.block_number,
                    event.transaction_hash.lower(),
                    event.log_index,
                    int(event.data, 16) * (1 if sender == ETH_ALM else -1),
                )
            )
    if len({r[:3] for r in rows}) != len(rows):
        raise ValueError("Duplicate vault flow")
    return {
        "S65": dict(
            vault=token,
            start=start,
            end=end,
            opening=stock(start),
            closing=stock(end),
            net=sum(r[-1] for r in rows),
            count=len(rows),
            digest=digest(sorted(rows)),
        )
    }
