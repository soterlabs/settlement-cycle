"""Read-only Sky Core statement endpoints; no provider calls or recomputation.

Routes (PRD §6.4) — no ``prime`` parameter anywhere, the perimeter is the
path. Cash flow 404s until the operator writes its sheet.
"""

from __future__ import annotations

from datetime import date, timedelta

from fastapi import Depends, HTTPException, Query, Request
from psycopg.errors import UndefinedTable

from ..revenue.sky_core import store
from ..revenue.sky_core.project import annual, decode
from . import revenue

KINDS = {"statements": "income", "balance-sheet": "balance", "cash-flow": "cash_flow"}
_MIN_YEAR = 2019


class SkyCoreReaderMixin:
    def sky_core_year(self, kind, year, as_of, revisions=None):
        with self._pool.connection() as conn:
            try:
                with conn.transaction():
                    conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                    return store.year_rows(conn, kind, year, revisions)
            except UndefinedTable:
                return []


def report(reader, kind, year, cutoff, revision):
    if year < _MIN_YEAR or year > date.today().year:
        raise HTTPException(404, f"Sky Core reporting starts in {_MIN_YEAR}")
    if cutoff and revision:
        raise HTTPException(422, "Choose cutoff or immutable selection")
    selection = None
    if revision:
        try:
            selection = decode(revision, year, kind)
            cutoff = date.fromisoformat(selection["as_of"])
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
    as_of = cutoff or min(revenue.today() - timedelta(days=1), date(year, 12, 31))
    if as_of.year != year or as_of >= revenue.today():
        raise HTTPException(422, "Completed UTC cutoff required")
    try:
        rows = reader.sky_core_year(kind, year, as_of, selection["revisions"] if selection else None)
        if not rows and kind == "cash_flow":
            raise LookupError("Sky Core cash flow statement not yet written (SC-001, SC-002)")
        if not rows:
            raise LookupError("No Sky Core months published for this year")
        return annual(kind, year, as_of, rows, selection)
    except LookupError as exc:
        raise HTTPException(404, str(exc), headers={"Cache-Control": "no-store"}) from None
    except ValueError as exc:
        raise HTTPException(422, str(exc), headers={"Cache-Control": "no-store"}) from None
    except Exception:
        raise HTTPException(
            503, "Sky Core reporting store unavailable", headers={"Cache-Control": "no-store"}
        ) from None


def register(app, get_reader, document_response):
    def make_endpoint(kind):

        def endpoint(request: Request, year: int = Query(ge=_MIN_YEAR, le=9998),
                     cutoff: date | None = None, revision: str | None = Query(None, max_length=8192),
                     r=Depends(get_reader)):  # noqa: B008
            return document_response(request, report(r, kind, year, cutoff, revision), max_age=3600)

        endpoint.__name__ = f"sky_core_{kind}"
        return endpoint

    for route, kind in KINDS.items():
        app.get(f"/v3/reporting/sky-core/{route}")(make_endpoint(kind))
