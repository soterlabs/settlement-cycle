"""Low-level Envio HyperSync client — raw log queries over HTTP.

HyperSync is a stateless query API (not an indexer): you POST a selection
(addresses + topic filters + block range) and it streams back matching logs,
paginating by a server-side time budget via ``next_block``. Auth is a bearer
``ENVIO_API_TOKEN`` (free at https://app.envio.dev/api-tokens; 401 without one).

This module is transport only — no decoding, no persistence. The reorg-safe
persistence layer is ``hypersync_store``; domain decoding lives in the
``normalize/sources/hypersync_*`` sources.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import requests

from .cache import cached
from .publication import source_operation

_DEFAULT_TIMEOUT = 40
_MAX_PAGES = 100_000  # runaway backstop

# chain value (domain.Chain.value) → HyperSync host.
HYPERSYNC_HOSTS: dict[str, str] = {
    "ethereum": "eth.hypersync.xyz",
    "base": "base.hypersync.xyz",
    "arbitrum": "arbitrum.hypersync.xyz",
    "optimism": "optimism.hypersync.xyz",
    "unichain": "unichain.hypersync.xyz",
    "avalanche_c": "avalanche.hypersync.xyz",
    "plume": "plume.hypersync.xyz",
    "monad": "monad.hypersync.xyz",
    "robinhood": "robinhood.hypersync.xyz",
    "plasma": "plasma.hypersync.xyz",
    "xlayer": "196.hypersync.xyz",
}

_DEFAULT_LOG_FIELDS = [
    "block_number", "log_index", "address",
    "topic0", "topic1", "topic2", "topic3", "data",
]
_DEFAULT_BLOCK_FIELDS = ["number", "timestamp"]


class HyperSyncError(RuntimeError):
    """Raised on HyperSync transport / auth / query errors."""


class HyperSyncBlockUnavailable(HyperSyncError):
    """A successful archive response did not yet contain the requested block."""


class _ProvisionalHead(Exception):
    def __init__(self, block: int, timestamp: int) -> None:
        self.block = block
        self.timestamp = timestamp


@dataclass(frozen=True)
class LogRow:
    block_number: int
    log_index: int
    block_time: int          # unix seconds, UTC
    address: str
    topic0: str | None
    topic1: str | None
    topic2: str | None
    topic3: str | None
    data: str
    # Populated only when the caller requests "transaction_hash" in
    # ``log_fields`` (default field set omits it); None otherwise. Used for
    # same-transaction classification (e.g. non_msc surplus vs PSM/RWA jar).
    transaction_hash: str | None = None


@dataclass
class QueryResult:
    rows: list[LogRow] = field(default_factory=list)
    archive_height: int = 0  # HyperSync's indexed chain head


def endpoint(chain: str) -> str:
    """Resolve the HyperSync ``/query`` URL for ``chain``.

    Override per chain with ``HYPERSYNC_URL_<CHAIN>`` (e.g. ``HYPERSYNC_URL_ETHEREUM``);
    ``HYPERSYNC_URL`` overrides ethereum (back-compat with the debt source / tests).
    """
    override = os.environ.get(f"HYPERSYNC_URL_{chain.upper()}")
    if override:
        return override
    if chain == "ethereum" and os.environ.get("HYPERSYNC_URL"):
        return os.environ["HYPERSYNC_URL"]
    host = HYPERSYNC_HOSTS.get(chain)
    if not host:
        raise HyperSyncError(f"No HyperSync host mapping for chain {chain!r}")
    return f"https://{host}/query"


def _token() -> str:
    tok = os.environ.get("ENVIO_API_TOKEN")
    if not tok:
        raise HyperSyncError(
            "Missing env var ENVIO_API_TOKEN (free token at "
            "https://app.envio.dev/api-tokens; HyperSync returns 401 without it)"
        )
    return tok


def to_int(v: Any) -> int:
    """HyperSync JSON returns numerics as hex strings ('0x..') or ints."""
    if isinstance(v, int):
        return v
    s = str(v)
    return int(s, 16) if s.startswith("0x") else int(s)


@source_operation
def query_logs(
    chain: str,
    selections: list[dict[str, Any]],
    from_block: int,
    to_block: int,
    *,
    log_fields: list[str] | None = None,
    block_fields: list[str] | None = None,
    join_mode: str | None = None,
    result_topic0: str | None = None,
    max_num_logs: int | None = None,
    post: Callable[..., Any] = requests.post,
) -> QueryResult:
    """Fetch all logs matching ``selections`` in ``[from_block, to_block]`` (inclusive).

    ``selections`` is HyperSync's ``logs`` array — each entry is
    ``{"address": [...], "topics": [[topic0...], [topic1...], ...]}``; multiple
    entries are OR'd. Pages are followed via ``next_block`` until ``to_block``.
    ``JoinAll`` also returns sibling logs of matching transactions;
    ``result_topic0`` retains only that event type from the joined response.
    """
    lf = log_fields or _DEFAULT_LOG_FIELDS
    if result_topic0 is not None and 'topic0' not in lf:
        raise ValueError('Joined event projection requires the topic0 field')
    bf = block_fields or _DEFAULT_BLOCK_FIELDS
    headers = {"Content-Type": "application/json", "Authorization": f"Bearer {_token()}"}
    base = {
        "logs": selections,
        "field_selection": {"log": lf, "block": bf},
    }
    if join_mode is not None:
        if join_mode not in {'Default', 'JoinAll', 'JoinNothing'}:
            raise ValueError('Invalid HyperSync join mode')
        base['join_mode'] = join_mode
        if join_mode == 'JoinAll':
            # Joined transactions contain many sibling logs. The provider's
            # ~1,000-row defaults exhaust request quotas while barely moving
            # the cursor. Larger bounded pages preserve the same selection.
            base.update(max_num_logs=100_000, max_num_blocks=100_000,
                        max_num_transactions=100_000)
    if max_num_logs is not None:
        if not 1 <= max_num_logs <= 100_000:
            raise ValueError("max_num_logs must be between 1 and 100000")
        # The provider also caps joined blocks/transactions. Raising only
        # the log cap can still produce 1,000-row pages and exhaust quotas.
        base.update(max_num_logs=max_num_logs, max_num_blocks=max_num_logs,
                    max_num_transactions=max_num_logs)
    result = QueryResult()
    cursor = from_block
    end_exclusive = to_block + 1  # HyperSync to_block is exclusive
    page_heights: list[int] = []
    for _ in range(_MAX_PAGES):
        if cursor >= end_exclusive:
            break
        body = {**base, "from_block": cursor, "to_block": end_exclusive}
        page = _execute(chain, body, headers, post)
        page_heights.append(to_int(page.get("archive_height", 0) or 0))
        # Persistence must use the head observed when the oldest page was
        # read, not a later page's advanced head. Missing metadata is unsafe.
        result.archive_height = min(page_heights)
        for group in page.get("data") or []:
            ts_by_block = {
                to_int(b["number"]): to_int(b["timestamp"])
                for b in (group.get("blocks") or [])
            }
            for lg in group.get("logs") or []:
                if result_topic0 is not None and _lower(lg.get('topic0')) != result_topic0.lower():
                    continue
                bn = to_int(lg["block_number"])
                ts = ts_by_block.get(bn)
                if ts is None:
                    # A log whose block entry is missing from the same
                    # response group would otherwise be dated 1970 and
                    # silently dropped by every ``block_date >= start``
                    # filter downstream (and persisted misdated).
                    raise HyperSyncError(
                        f"HyperSync {chain} response has a log at block {bn} "
                        f"with no matching block timestamp — refusing to "
                        f"misdate the row."
                    )
                result.rows.append(
                    LogRow(
                        block_number=bn,
                        log_index=to_int(lg.get("log_index", 0)),
                        block_time=ts,
                        address=(lg.get("address") or "").lower(),
                        topic0=_lower(lg.get("topic0")),
                        topic1=_lower(lg.get("topic1")),
                        topic2=_lower(lg.get("topic2")),
                        topic3=_lower(lg.get("topic3")),
                        data=lg.get("data") or "0x",
                        transaction_hash=_lower(lg.get("transaction_hash")),
                    )
                )
        nxt = page.get("next_block")
        if nxt is None or to_int(nxt) <= cursor:
            break
        cursor = to_int(nxt)
    # Completeness check — Dune-parity semantics are "complete data up to
    # pin_block or FAIL". When the archive has not indexed the requested
    # range yet (archive lag, or a pin beyond the archive head), pagination
    # stops advancing at the archive height; returning the partial rows as
    # if complete silently understates every downstream cum series. Require
    # the completion cursor even when archive-height metadata is absent.
    if cursor < end_exclusive:
        raise HyperSyncError(
            f"HyperSync {chain} returned an incomplete range: pagination "
            f"stopped at block {cursor} < requested to_block {to_block} "
            f"(archive_height={result.archive_height}). "
            + ("The archive has not indexed the requested range yet — "
               "retry once it catches up."
               if result.archive_height < to_block
               else "The server stopped advancing inside an indexed range "
                    "(server anomaly).")
        )
    return result


@source_operation
def archive_height(chain: str, *, post: Callable[..., Any] = requests.post) -> int:
    """Current HyperSync-indexed chain head — a cheap zero-row probe."""
    headers = {"Content-Type": "application/json", "Authorization": f"Bearer {_token()}"}
    body = {"from_block": 0, "to_block": 1, "logs": [], "field_selection": {"block": ["number"]}}
    return to_int(_execute(chain, body, headers, post).get("archive_height", 0) or 0)


@cached(source_id="hypersync.block_timestamp")
def block_timestamp(chain: str, block: int) -> int:
    """UNIX timestamp of a single ``block`` via HyperSync.

    ``include_all_blocks`` returns the block even with no matching logs. Cached
    (deterministic given chain+block) — the binary search reuses probes across
    dates/venues/primes. Verified byte-identical to ``extract.rpc.block_timestamp``.
    """
    return block_timestamp_uncached(chain, block)


def block_timestamp_uncached(chain: str, block: int) -> int:
    """Read a timestamp directly, including when certifying cached boundaries.

    A timestamp cached before finality may belong to a replaced block. This
    path bypasses both local and Postgres caches and does not populate them.
    """
    headers = {"Content-Type": "application/json", "Authorization": f"Bearer {_token()}"}
    body = {
        "from_block": block,
        "to_block": block + 1,
        "include_all_blocks": True,
        "logs": [],
        "field_selection": {"block": ["number", "timestamp"]},
    }
    data = _execute(chain, body, headers, requests.post)
    for group in data.get("data") or []:
        for b in group.get("blocks") or []:
            if to_int(b["number"]) == block:
                return to_int(b["timestamp"])
    raise HyperSyncBlockUnavailable(f"HyperSync {chain}: block {block} not returned")


def _returnable_head(chain: str) -> tuple[int, int]:
    """Exact highest query-returnable block on ``chain`` and its timestamp.

    ``archive_height`` can report a head block whose data isn't yet
    query-returnable (``include_all_blocks`` returns nothing for the very
    tip). Step back by STEP until a block is returnable, then binary-search
    the (returnable, non-returnable) gap so the result is the EXACT highest
    serveable block. Returning the coarse stepped-back block directly would
    mis-resolve a near-head target by up to STEP blocks; historical
    settlement anchors sit far below head and are unaffected either way.
    """
    _STEP = 16
    high = archive_height(chain)
    above: int | None = None          # a known NON-returnable block just above ``high``
    head_ts: int | None = None
    for _ in range(64):
        if high <= 0:
            break
        try:
            head_ts = block_timestamp(chain, high)
            break
        except HyperSyncBlockUnavailable:
            above = high
            high -= _STEP
    if head_ts is None:
        raise HyperSyncError(
            f"_returnable_head({chain}): no returnable block near head "
            f"{archive_height(chain)}"
        )
    # Refine upward: the highest returnable block is in [high, above).
    if above is not None and above - high > 1:
        lo, hi = high, above          # lo returnable, hi not
        while lo + 1 < hi:
            mid = (lo + hi) // 2
            try:
                block_timestamp(chain, mid)
                lo = mid
            except HyperSyncBlockUnavailable:
                hi = mid
        high = lo
        head_ts = block_timestamp(chain, high)   # cached — free
    return high, head_ts


def find_block_at_or_before(chain: str, target_ts: int) -> int:
    """Highest block on ``chain`` whose timestamp <= ``target_ts`` (unix, UTC).

    Bounded search over HyperSync block timestamps, using timestamp-guided
    probes with a periodic bisection fallback. It resolves the same exact
    boundary as the RPC resolver without archive RPC timestamp requests.

    Caching: a resolution where the archive HEAD is at/behind the target is a
    provisional head-clamp — it changes as the archive catches up, and durably
    caching it is exactly the poisoned-EoD-block class behind the #156 June
    restatement. Only resolutions the archive fully covers are cached
    (``_find_block_at_or_before_cached``); head-clamps are served live with a
    warning and re-resolved on every call.
    """
    try:
        return _find_block_at_or_before_cached(chain, target_ts)
    except _ProvisionalHead as head:
        import logging
        logging.getLogger(__name__).warning(
            "find_block_at_or_before(%s, ts=%d): archive head (block %d, "
            "ts %d) is at/behind the target — returning the head WITHOUT "
            "caching; re-run after the archive catches up for a stable pin.",
            chain, target_ts, head.block, head.timestamp,
        )
        return head.block


@cached(source_id="hypersync.find_block_at_or_before")
def _find_block_at_or_before_cached(chain: str, target_ts: int) -> int:
    """Cache only fully covered resolutions; provisional heads raise before
    the cache decorator writes anything. A valid historical cache hit needs
    no new head probes — the completed result is already immutable."""
    high, head_ts = _returnable_head(chain)
    if head_ts <= target_ts:
        raise _ProvisionalHead(high, head_ts)
    low_ts = block_timestamp(chain, 0)
    if low_ts > target_ts:
        raise HyperSyncError(
            f"find_block_at_or_before({chain}, ts={target_ts}): target precedes "
            f"genesis (block 0 ts = {block_timestamp(chain, 0)})."
        )
    low, high_ts, iteration = 0, head_ts, 0
    # Maintain timestamp(low) <= target < timestamp(high). Timestamp-guided
    # probes converge quickly on regular chains; every fourth probe bisects
    # the interval so long stalls or changing block times cannot make this
    # an unbounded linear search. The estimate NEVER decides the answer:
    # only observed timestamps move the bounds, until they are adjacent.
    while low + 1 < high:
        iteration += 1
        if iteration % 4 == 0:
            mid = (low + high) // 2
        else:
            estimate = low + (target_ts - low_ts) * (high - low) // (high_ts - low_ts)
            mid = max(low + 1, min(high - 1, estimate))
        mid_ts = block_timestamp(chain, mid)
        if mid_ts <= target_ts:
            low, low_ts = mid, mid_ts
        else:
            high, high_ts = mid, mid_ts
    return low


@cached(source_id="hypersync.finalized_block_at_or_before")
@source_operation
def find_finalized_block_at_or_before(chain: str, target_ts: int, margin: int) -> int:
    """Cache only boundaries resolved from fresh, finalized observations.

    Use a separate namespace from legacy resolutions/timestamps, which may
    have been cached before a reorg. Failed attempts write nothing, so a later
    worker can retry after the archive advances. Margin is part of the key.
    Callers still certify returned pins, including cache hits, before use.
    """
    if margin < 0:
        raise ValueError("HYPERSYNC_REORG_MARGIN must be nonnegative")
    high = archive_height(chain) - margin
    if high <= 0 or block_timestamp_uncached(chain, high) <= target_ts:
        raise HyperSyncError(f"{chain}: cutoff boundary is not finalized; retry later")
    if block_timestamp_uncached(chain, 0) > target_ts:
        raise HyperSyncError(f"{chain}: cutoff precedes genesis")
    low = 0
    # The upper bound is finalized and strictly after the cutoff. Thus the
    # eventual successor is also finalized; never persist a head clamp.
    while low + 1 < high:
        mid = (low + high) // 2
        if block_timestamp_uncached(chain, mid) <= target_ts:
            low = mid
        else:
            high = mid
    return low


@cached(source_id="hypersync.finalized_block_timestamp")
@source_operation
def finalized_block_timestamp(chain: str, block: int, margin: int) -> int:
    """Date event blocks without reusing timestamps cached before finality."""
    if margin < 0:
        raise ValueError("HYPERSYNC_REORG_MARGIN must be nonnegative")
    if block > archive_height(chain) - margin:
        raise HyperSyncError(f"{chain}: block {block} is not finalized; retry later")
    return block_timestamp_uncached(chain, block)


def _lower(v: Any) -> str | None:
    return v.lower() if isinstance(v, str) else v


@source_operation
def _execute(chain: str, body: dict[str, Any], headers: dict[str, str], post) -> dict[str, Any]:
    for attempt in range(4):
        try:
            resp = post(endpoint(chain), json=body, headers=headers, timeout=_DEFAULT_TIMEOUT)
        except requests.RequestException as exc:
            raise HyperSyncError(f"HyperSync request failed: {exc}") from exc
        if resp.status_code != 429 or attempt == 3:
            break
        response_headers = getattr(resp, "headers", {})
        delay = response_headers.get("Retry-After", response_headers.get("x-ratelimit-reset"))
        try:
            seconds = max(1.0, float(delay)) if delay is not None else 15.0 * 2**attempt
        except (TypeError, ValueError):
            seconds = 15.0 * 2**attempt
        # Do not retry before a long provider cooldown has elapsed. Let the
        # caller fail and resume later instead of sleeping indefinitely.
        if seconds > 60:
            break
        time.sleep(seconds)
    if not resp.ok:
        raise HyperSyncError(f"HyperSync {chain} -> HTTP {resp.status_code}: {resp.text[:400]}")
    data: dict[str, Any] = resp.json()
    return data
