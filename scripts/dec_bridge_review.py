"""Compare aggregate net bridge flows with authenticated cash stocks across 11 closes."""

import csv
from decimal import Decimal as D
from pathlib import Path
from sys import argv

from scripts.dec_spark import BASE, stage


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

    (original,) = [
        m
        for m in stage.approved.release_manifest(directory, BASE)["statements"]
        if m["prime"] == "spark" and m["view"] == "cash-flow"
    ]
    before = stage.by_id(
        stage.approved.validate_statement(
            (directory / "statements" / (original["revision"] + ".json")).read_bytes(), original
        )
    )

    def value(lines, key, m):
        c = lines[key]["values"][m]
        return D(c["value"] if c["value"] is not None else c["known_value"])

    previous_shift = D(0)
    for n in range(1, 12):
        m = f"2026-{n:02}"
        matched = value(before, "cash-in-transit", m)
        aggregate = value(cf, "cash-in-transit", m)
        shift = aggregate - matched
        change = shift - previous_shift
        gap = value(cf, "reconciliation-gap", m)
        yield [m, matched, aggregate, change, gap - change, gap]
        previous_shift = shift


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
