"""Extract original expense records for independent opening-earnings calculations.

This accepts the authored expense-input workbook, never a financial statement.
No database writes or statement amounts are accepted. Values stay provisional.
"""

import argparse
import hashlib
import json
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import openpyxl


def extract(path):
    root = Path(__file__).resolve().parents[1] / "src/settle/revenue"
    data = dict(
        schema_version="authored-prior-expenses.v1",
        source=dict(file=path.name, sha256=hashlib.sha256(path.read_bytes()).hexdigest()),
        quality="estimate",
        primes={},
    )
    book = openpyxl.load_workbook(path, data_only=True, read_only=True)
    try:
        for prime in ("spark", "grove", "skybase", "osero", "keel", "obex"):
            raw = json.loads(
                (
                    root
                    / (
                        "spark_expenses_2026.v1.json"
                        if prime == "spark"
                        else f"entity/{prime}-expenses-2026.v1.json"
                    )
                ).read_text()
            )
            rows = list(book[prime.capitalize()].values)
            if "estimated expenses" not in str(rows[0][0]).lower() or rows[3][0] != "Line item":
                raise ValueError("Expected the original expense-input workbook")
            columns = {}
            for i, v in enumerate(rows[3]):
                try:
                    month = datetime.strptime(str(v), "%b %Y").strftime("%Y-%m")
                except ValueError:
                    continue
                if month < "2026-01":
                    columns[month] = i
            records = []
            for spec in raw["lines"]:
                for month, column in sorted(columns.items()):
                    value = rows[spec["source_row"] - 1][column]
                    if value is not None and (
                        not isinstance(value, (int, float)) or not Decimal(str(value)).is_finite()
                    ):
                        raise ValueError("Invalid authored expense input")
                    records.append(
                        dict(
                            month=month,
                            line=spec["id"],
                            source_row=spec["source_row"],
                            amount=None if value is None else str(value),
                            operating_basis=rows[4][column],
                        )
                    )
            data["primes"][prime] = records
    finally:
        book.close()
    return data


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--workbook", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    a.output.write_text(json.dumps(extract(a.workbook), indent=2) + "\n")
