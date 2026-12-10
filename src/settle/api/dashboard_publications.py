"""Read-only delivery of the published dashboard projections."""

import gzip
import re
from typing import Literal

from fastapi import Depends, HTTPException, Request, Response
from psycopg.errors import UndefinedTable

from ..revenue import dashboard_publications as publications
from ..revenue.verification import PRIMES

View = Literal["income", "cash-flow", "balance-sheet"]


class DashboardPublicationReaderMixin:
    def dashboard_publication(self, prime, year, view, revision):
        with self._pool.connection() as conn:
            return publications.read(conn, prime, year, view, revision)


def register(app, get_reader, document_response):
    def lookup(reader, prime, year, view, revision=None):
        if prime not in PRIMES or year != publications.YEAR:
            raise HTTPException(404, "Unsupported dashboard scope")
        try:
            row = reader.dashboard_publication(prime, year, view, revision)
        except UndefinedTable:
            row = None
        if row is None:
            raise HTTPException(
                404, "Dashboard publication unavailable", headers={"Cache-Control": "no-store"}
            )
        return row

    @app.get("/v3/reporting/dashboard/{prime}/{year}/{view}/latest")
    def latest(request: Request, prime: str, year: int, view: View, reader=Depends(get_reader)):  # noqa: B008
        row = lookup(reader, prime, year, view)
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
        reader=Depends(get_reader),  # noqa: B008
    ):
        if not re.fullmatch(r"[a-f0-9]{64}", revision):
            raise HTTPException(404, "Unknown dashboard revision")
        row = lookup(reader, prime, year, view, revision)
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
