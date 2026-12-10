"""Read-only delivery of the published dashboard projections."""

import gzip
import json
import re
from typing import Literal

from fastapi import HTTPException, Request, Response
from psycopg.errors import UndefinedTable

from ..revenue import approved_dashboard
from ..revenue import dashboard_publications as publications
from ..revenue.verification import PRIMES

View = Literal["income", "cash-flow", "balance-sheet"]


class DashboardPublicationReaderMixin:
    def dashboard_publication(self, prime, year, view, revision):
        with self._pool.connection() as conn:
            return publications.read(conn, prime, year, view, revision)


async def guard_dashboard_fallbacks(request, call_next):
    # The current dashboard falls back to the legacy live endpoints when a
    # compact read fails. Never let a transport failure reveal a candidate.
    path = request.url.path.rstrip("/")
    views = {
        "/v3/reporting/statements": "income",
        "/v3/reporting/cash-flow": "cash-flow",
        "/v3/reporting/balance-sheet": "balance-sheet",
    }
    if path not in {*views, "/v3/reporting/expenses", "/v3/reporting/margins"}:
        return await call_next(request)
    params = request.query_params
    try:
        year = int(params.get("year", publications.YEAR))
    except ValueError:
        return Response(status_code=422)
    if year != publications.YEAR:
        return await call_next(request)
    approved = request.app.state.approved_dashboard
    prime = params.get("prime", "spark")
    view = views.get(path)
    row = approved.read(prime, view, None)
    if row and not params.get("cutoff"):
        report = json.loads(gzip.decompress(row["body_gzip"]))["report"]
        selection = params.get("revision")
        expense = params.get("expense_revision")
        if (selection is None or selection == report.get("selection")) and (
            expense is None
            or expense == (report.get("shared_expense_input") or {}).get("revision_id")
        ):
            return Response(
                json.dumps(report, separators=(",", ":"), ensure_ascii=False),
                media_type="application/json",
                headers={"Cache-Control": "no-store"},
            )
    return Response(
        '{"detail":"No approved dashboard publication for this selection"}',
        status_code=404,
        media_type="application/json",
        headers={"Cache-Control": "no-store"},
    )


def register(app, require_reader, document_response):
    def lookup(request, prime, year, view, revision=None):
        if prime not in PRIMES or year != publications.YEAR:
            raise HTTPException(404, "Unsupported dashboard scope")
        release = getattr(request.app.state, "approved_dashboard", None)
        row = release.read(prime, view, revision) if release else None
        if row is None and (
            (revision is None and release is None)
            or (revision is not None and approved_dashboard.DIGEST.fullmatch(revision))
        ):
            try:
                row = require_reader().dashboard_publication(prime, year, view, revision)
                if row and release and not release.allow_historical(prime, view, row):
                    row = None
            except UndefinedTable:
                row = None
        if row is None:
            raise HTTPException(
                404, "Dashboard publication unavailable", headers={"Cache-Control": "no-store"}
            )
        return row

    @app.get("/v3/reporting/dashboard/{prime}/{year}/{view}/latest")
    def latest(request: Request, prime: str, year: int, view: View):
        row = lookup(request, prime, year, view)
        # No statement payload is loaded for this request.
        return document_response(
            request,
            dict(
                prime=prime,
                year=year,
                view=view,
                revision=row["revision"],
                as_of=row["as_of"],
                published_at=row["published_at"],
                **(
                    {"release_revision": row["release_revision"]}
                    if "release_revision" in row
                    else {}
                ),
            ),
            max_age=0,
        )

    @app.get("/v3/reporting/dashboard/{prime}/{year}/{view}/{revision}")
    def report(
        request: Request,
        prime: str,
        year: int,
        view: View,
        revision: str,
    ):
        if not (
            approved_dashboard.DIGEST.fullmatch(revision)
            or approved_dashboard.COMMIT.fullmatch(revision)
        ):
            raise HTTPException(404, "Unknown dashboard revision")
        row = lookup(request, prime, year, view, revision)
        headers = {
            "Cache-Control": "public, max-age=31536000, immutable",
            "Vary": "Accept-Encoding",
            "ETag": f'W/"{revision}"',
        }
        supplied = request.headers.get("if-none-match", "")
        if any(
            tag.strip().removeprefix("W/") in {"*", f'"{revision}"'} for tag in supplied.split(",")
        ):
            return Response(status_code=304, headers=headers)
        body = bytes(row["body_gzip"])
        encodings = request.headers.get("accept-encoding", "").lower()
        gzip_accepted = any(
            re.fullmatch(r"gzip(?:\s*;\s*q=(?:1(?:\.0+)?|0\.\d*[1-9]\d*))?", item.strip())
            for item in encodings.split(",")
        )
        if gzip_accepted:
            headers["Content-Encoding"] = "gzip"
        else:
            body = gzip.decompress(body)
        return Response(body, media_type="application/json", headers=headers)
