"""Approved provisional Dec-2025 opening; roll forward from selected cash inputs.

Never infer equity from assets less liabilities. Reference values are authored
estimates, not on-chain proofs. Later earnings must come from our income report.
"""

from .cash_flow.model import metric, total

POLICY = {
    "version": "spark-opening-equity.2025-12.v1",
    "reference_commit": "abce5e97ac8fee1535eb62bd20041f340d173926",
    "source": "https://github.com/soterlabs/accounting-reference/tree/abce5e97ac8fee1535eb62bd20041f340d173926/Build/raw",
    "opening_earnings": "-61828587.67",
    "token_awards": "81612739.67",
    "opening_capital": "1628504.60",
    "opening_buybacks": "0",
    "cash_awards": {"2026-07": "1260870.02"},
    "basis": "User-approved provisional opening, 2026-12-05; includes pre-launch awards and their offsetting expenses",
}


def project(month, periods, cash_lines):
    def estimate(value):
        return metric(
            value,
            recognition="closing_balance",
            quality="estimate",
            reason=POLICY["basis"],
            refs=[POLICY["source"]],
        )

    if not month.startswith("2026-"):
        raise ValueError("Opening equity is defined only for the 2026 roll-forward")
    awards = [("opening", 1, estimate(POLICY["token_awards"]))]
    buybacks = [("opening", 1, estimate(POLICY["opening_buybacks"]))]
    for p in periods:
        key = p["key"]
        if key > month:
            continue
        for name in ("token-incentives", "contributor-spk"):
            awards.append(
                (
                    key + ":" + name,
                    1,
                    cash_lines.get(name, {})
                    .get("values", {})
                    .get(key, metric(reason="Missing token award expense")),
                )
            )
        if key in POLICY["cash_awards"]:
            # The approved input is monthly; do not pretend its payment day is known.
            from calendar import monthrange
            end = f"{key}-{monthrange(int(key[:4]), int(key[5:]))[1]:02}"
            actual_cutoff = p.get("actual_cutoff", end)
            deduction = (
                metric(reason="Cash-settled award payment day not supplied")
                if actual_cutoff is None or actual_cutoff < end
                else estimate(POLICY["cash_awards"][key])
            )
            awards.append((key + ":cash-awards", -1, deduction))
        buybacks.append(
            (
                key,
                1,
                cash_lines.get("buybacks", {})
                .get("values", {})
                .get(key, metric(reason="Missing buyback cash history")),
            )
        )
    return {
        "opening_earnings": estimate(POLICY["opening_earnings"]),
        "opening_capital": estimate(POLICY["opening_capital"]),
        "token_awards": total(awards),
        "buybacks_equity": total(buybacks),
    }
