"""November 2026 management estimates. Preserve the underlying October workbook."""

from decimal import Decimal

SOURCE = "soterlabs/accounting-reference@afd038b6f587adcb14bea10ae58c6d43a40cf3d4"
MONTH = "2026-11"


def supplement(data):
    prime = data["prime"]
    rows = {r["id"]: r["values"] for r in data["lines"]}
    if any(v[MONTH] is not None for v in rows.values()):
        raise ValueError("Reconcile November estimates with new actuals before publishing")
    data["operating_basis"][MONTH] = "Provisional October budget carried forward"
    data["source"]["november_2026"] = evidence = {
        "reference": SOURCE,
        "basis": data["operating_basis"][MONTH],
        "months": [MONTH],
        "incentives": "November incentives per reference, independent of October",
    }
    for values in rows.values():
        values[MONTH] = values["2026-10"]
    rows["expenses.prime_token"][MONTH] = "0"
    rows["expenses.stablecoin"][MONTH] = "0"
    if prime == "spark":
        # D-145. Contributor SPK is added separately by reporting_expenses.monthly.
        rows["expenses.stablecoin"][MONTH] = "334983.59"
        evidence["classification"] = (
            "Estimated depositor incentive, Nov 19 CoW swap, income_inputs.py"
        )
    elif prime == "grove":
        # The entity grant engine adds GROVE separately from the staff budget.
        evidence["contributor_grant"] = "Excluded from budget, added by entity.grants"
    elif prime != "osero":
        raise ValueError("Unsupported expense estimate")
    rows["expenses.incentives"][MONTH] = rows["expenses.stablecoin"][MONTH]
    rows["expenses.total"][MONTH] = str(
        sum(
            Decimal(rows["expenses." + k][MONTH])
            for k in ("operating", "incentives", "distribution", "other")
        )
    )
    return data
