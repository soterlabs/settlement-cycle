"""Read retained entity bundles; no provider calls or recomputation on requests."""

from datetime import date, timedelta

from fastapi import HTTPException
from psycopg.errors import UndefinedTable

from ..revenue.entity import store
from ..revenue.entity.project import annual, decode
from . import revenue


class EntityReaderMixin:
    def entity_year(self, prime, year, as_of, revisions=None, *, balance=False):
        with self._pool.connection() as conn:
            try:
                with conn.transaction():
                    conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                    return store.year_rows(conn, prime, year, as_of, revisions, balance=balance)
            except UndefinedTable:
                # Before the first entity publisher creates its append-only
                # store, preserve legacy income and return missing for new tabs.
                # Other database/provider failures must still surface as errors.
                return []

    def entity_evidence(
        self, prime, month, revision, line=None, offset=0, limit=100, balances=False
    ):
        from ..revenue.verification import digest

        with self._pool.connection() as conn:
            rows = store.year_rows(
                conn,
                prime,
                int(month[:4]),
                date.fromisoformat(month + "-01").replace(
                    day=__import__("calendar").monthrange(int(month[:4]), int(month[5:]))[1]
                ),
                [revision],
                evidence=True,
            )
        if len(rows) != 1 or rows[0]["cutoff"][:7] != month:
            raise LookupError("Entity evidence revision not found")
        item = rows[0]
        doc = item["document"]
        if digest(doc) != item["document_hash"]:
            raise ValueError("Stored entity evidence changed")
        if doc.get("accounting_reference"):
            raise HTTPException(409, detail={
                "message": "Approved reference-backed revision; raw chain evidence is not published by this revision",
                "source": doc["accounting_reference"],
            })
        if balances:
            return dict(
                schema_version="cash-flow-balances.v1",
                prime=prime,
                month=month,
                revision_id=revision,
                cutoff=item["cutoff"],
                chains=doc["cash_evidence"]["chains"],
                coverage=doc["coverage"],
            )
        events = [e for e in doc["events"] if not line or e["line_id"] == line]
        return dict(
            schema_version="cash-flow-events.v1",
            prime=prime,
            month=month,
            revision_id=revision,
            count=len(events),
            offset=offset,
            limit=limit,
            events=events[offset : offset + limit],
            next_offset=offset + limit if offset + limit < len(events) else None,
        )


def report(reader, prime, year, cutoff, revision, kind):
    if year != 2026:
        raise HTTPException(404, "Entity reporting currently supports 2026")
    if cutoff and revision:
        raise HTTPException(422, "Choose cutoff or immutable selection")
    selection = None
    if revision:
        try:
            selection = decode(revision, prime, year, kind)
            cutoff = date.fromisoformat(selection["as_of"])
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
    as_of = cutoff or min(revenue.today() - timedelta(days=1), date(year, 12, 31))
    if as_of.year != year or as_of >= revenue.today():
        raise HTTPException(422, "Completed UTC cutoff required")
    try:
        rows = reader.entity_year(
            prime,
            year,
            as_of,
            [r for r in selection["revisions"] if r] if selection else None,
            **({"balance": True} if kind == "balance" else {}),
        )
        return annual(prime, year, as_of, rows, kind, selection)
    except LookupError as exc:
        raise HTTPException(404, str(exc), headers={"Cache-Control": "no-store"}) from None
    except Exception:
        raise HTTPException(
            503, "Entity reporting store unavailable", headers={"Cache-Control": "no-store"}
        ) from None
