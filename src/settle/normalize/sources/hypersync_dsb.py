"""HyperSync scan of the Demand Side Buffer's USDS movements for one month.

The DSB (Atlas A.2.4.1.2.1.1.2) pays Integration Boost and other demand-side
incentives. Its monthly replenishment is a Step 0 expense, so Sky Net Revenue
depends on every USDS transfer into and out of it. This source returns the
raw transfers plus the USDS balance at both month boundaries; the compute
layer (``settle.compute.dsb``) classifies them and reconciles the balances.

USDS only: the DSB held no DAI at the October 1, 2026 Opening Balance, and
the balance reconciliation fails closed if anything moves outside USDS
Transfer logs (e.g. a rebasing or non-Transfer balance change).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time, UTC
from decimal import Decimal
from typing import Any

import requests

from ...domain import Month
from ...domain.primes import Address, Chain
from ...extract import hypersync
from ...extract.rpc import eth_call
from ...extract.transfer_logs import TRANSFER_TOPIC0

__all__ = ["DsbMonthFlows", "DsbTransfer", "HyperSyncDsbSource", "month_bounds"]

_CHAIN = "ethereum"
_USDS = "0xdc035d45d973e3ec169d2276ddab16f1e407384f"
_WAD = Decimal(10) ** 18
_BALANCE_OF = "0x70a08231"


@dataclass(frozen=True)
class DsbTransfer:
    block_number: int
    block_time: int
    transaction_hash: str
    log_index: int
    sender: str
    recipient: str
    amount: Decimal


@dataclass(frozen=True)
class DsbMonthFlows:
    month: str
    dsb: str
    from_block: int
    to_block: int
    opening_balance: Decimal   # USDS at 00:00 UTC on the 1st
    closing_balance: Decimal   # USDS at 00:00 UTC on the next 1st
    transfers: tuple[DsbTransfer, ...]


def month_bounds(month: Month) -> tuple[int, int]:
    start = date(month.year, month.month, 1)
    end = date(month.year + 1, 1, 1) if month.month == 12 else date(month.year, month.month + 1, 1)
    as_ts = lambda d: int(datetime.combine(d, time.min, tzinfo=UTC).timestamp())  # noqa: E731
    return as_ts(start), as_ts(end)


def _topic(addr: str) -> str:
    return "0x" + "0" * 24 + addr.lower()[2:]


class HyperSyncDsbSource:
    """``flows(month, dsb)``: USDS transfers touching the DSB in the month.

    The window is [00:00 UTC on the 1st, 00:00 UTC on the next 1st). Balances
    are read at the last block before each boundary. Injectable for tests.
    """

    def __init__(self, post: Callable[..., Any] = requests.post,
                 balance_of: Callable[[str, int], Decimal] | None = None) -> None:
        self._post = post
        self._balance_of = balance_of or self._rpc_balance

    @staticmethod
    def _rpc_balance(holder: str, block: int) -> Decimal:
        raw = eth_call(Chain.ETHEREUM, Address.from_str(_USDS),
                       _BALANCE_OF + _topic(holder)[2:], block)
        return Decimal(int(raw, 16)) / _WAD

    def flows(self, month: Month, dsb: str) -> DsbMonthFlows:
        dsb = dsb.lower()
        start_ts, end_ts = month_bounds(month)
        fb = hypersync.find_block_at_or_before(_CHAIN, start_ts - 1)
        tb = hypersync.find_block_at_or_before(_CHAIN, end_ts - 1)
        sel = [
            {"address": [_USDS], "topics": [[TRANSFER_TOPIC0], [_topic(dsb)]]},
            {"address": [_USDS], "topics": [[TRANSFER_TOPIC0], [], [_topic(dsb)]]},
        ]
        rows = hypersync.query_logs(
            _CHAIN, sel, fb + 1, tb,
            log_fields=[*hypersync._DEFAULT_LOG_FIELDS, "transaction_hash"],
            post=self._post,
        ).rows
        seen: set[tuple[str | None, int]] = set()
        transfers: list[DsbTransfer] = []
        for r in sorted(rows, key=lambda r: (r.block_number, r.log_index)):
            key = (r.transaction_hash, r.log_index)
            if key in seen:  # a self-transfer matches both selections
                continue
            seen.add(key)
            if not start_ts <= r.block_time < end_ts:
                raise ValueError(f"DSB transfer outside {month}: block {r.block_number}")
            transfers.append(DsbTransfer(
                block_number=r.block_number, block_time=r.block_time,
                transaction_hash=r.transaction_hash or "", log_index=r.log_index,
                sender="0x" + r.topic1[-40:], recipient="0x" + r.topic2[-40:],
                amount=Decimal(int(r.data, 16)) / _WAD,
            ))
        return DsbMonthFlows(
            month=f"{month.year}-{month.month:02d}", dsb=dsb,
            from_block=fb + 1, to_block=tb,
            opening_balance=self._balance_of(dsb, fb),
            closing_balance=self._balance_of(dsb, tb),
            transfers=tuple(transfers),
        )
