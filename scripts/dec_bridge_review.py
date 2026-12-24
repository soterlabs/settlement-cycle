"""Compare aggregate net bridge flows with authenticated cash stocks across 11 closes."""

import csv
from decimal import Decimal as D
from pathlib import Path
from sys import argv

from scripts.dec_spark import OBS, stage


def compare(directory):
    release = stage.approved.release_pointer(directory)[0]["release"]
    (meta,) = [
        m
        for m in stage.approved.release_manifest(directory, release)["statements"]
        if m["prime"] == "spark" and m["view"] == "cash-flow"
    ]
    cf = stage.by_id(
        stage.approved.validate_statement(
            (directory / "statements" / (meta["revision"] + ".json")).read_bytes(), meta
        )
    )

    def value(key, m):
        c = cf[key]["values"][m]
        return D(c["value"] if c["value"] is not None else c["known_value"])

    # Both series use the same December opening for the test. The first
    # difference includes any opening precision discrepancy.
    prev = running = D("388386.65")
    for n in range(1, 12):
        m = f"2026-{n:02}"
        moves = OBS["bridge"][m]
        delta = -sum(map(D, moves.values()), D(0))
        running += delta
        stock = value("cash-in-transit", m)
        gap = value("reconciliation-gap", m)
        change = delta - (stock - prev)
        yield [m, stock, running, change, gap, gap + change]
        prev = stock


if __name__ == "__main__":
    with Path(argv[2]).open("w") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(
            [
                "Month",
                "Matched close",
                "Aggregate close",
                "Difference in monthly flow",
                "Matched cash gap",
                "Aggregate cash gap",
            ]
        )
        writer.writerows(compare(Path(argv[1])))
