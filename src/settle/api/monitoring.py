"""Read-only monitoring evidence and verdicts; one pinned revision across sections."""

from datetime import date
from typing import Literal

from fastapi import Depends, HTTPException, Query, Request

from ..monitoring import store
from ..revenue.verification import PRIMES
from . import revenue

Section = Literal["transfers", "cash", "bookings", "positions", "funding"]


class MonitoringReaderMixin:
    def monitoring_bundle(self, prime, cutoff, revision=None):
        with self._pool.connection() as conn:
            with conn.transaction():
                conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                return store.read(conn, prime, cutoff, revision), store.attempt(conn, prime, cutoff)


def register(app, get_reader, document_response):
    @app.get("/v1/monitoring/{prime}/at/{cutoff}", tags=["monitoring"])
    def monitoring(
        request: Request,
        prime: str,
        cutoff: date,
        section: Section,
        revision: str | None = Query(None, pattern=r"^[a-f0-9]{64}$"),
        offset: int = Query(0, ge=0),
        limit: int = Query(100, ge=1, le=1000),
        reader=Depends(get_reader),  # noqa: B008
    ):
        if prime not in PRIMES:
            raise HTTPException(404, "Unknown prime")
        if cutoff >= revenue.today():
            raise HTTPException(422, "Select a completed UTC day")
        try:
            row, attempt = reader.monitoring_bundle(prime, cutoff, revision)
        except Exception:
            raise HTTPException(
                503, "Monitoring store unavailable", headers={"Cache-Control": "no-store"}
            ) from None
        if row is None:
            raise HTTPException(
                404,
                "No monitoring publication for this selection",
                headers={"Cache-Control": "no-store"},
            )
        doc = row["document"]
        selected = doc["sections"][section]
        rows = selected["rows"][offset : offset + limit]
        return document_response(
            request,
            {
                **{k: v for k, v in doc.items() if k != "sections"},
                "revision": row["revision"],
                "computed_at": row["computed_at"],
                "section": section,
                **{k: v for k, v in selected.items() if k != "rows"},
                "rows": rows,
                "offset": offset,
                "limit": limit,
                "next_offset": offset + len(rows)
                if offset + len(rows) < len(selected["rows"])
                else None,
                "latest_attempt": attempt,
            },
            max_age=30,
        )
