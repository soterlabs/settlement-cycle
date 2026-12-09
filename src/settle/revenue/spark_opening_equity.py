"""Source-bound opening equity; legacy selections remain read-only reproducible.

New publications must not seed equity with generated reference statement totals.
Missing historical evidence remains missing, never an assets-minus-debt plug.
"""

from .cash_flow.model import metric, total
from .verification import digest

# Only identifies already stored historical documents. No generated financial
# amounts are shipped or made available to a new publisher.
LEGACY_POLICY_HASH = "fe5bb40dc3dbec2d90c9eefa9d380b73d9041333cc7f2d15ec225437bce112b9"

POLICY = {
    "version": "spark-opening-equity.native-evidence.v2",
    "source": "src/settle/revenue/NATIVE_ACCOUNTING_PORT.md#opening-evidence",
    "basis": "Independent opening replay pending; no generated statement totals permitted",
    "required_inputs": [
        "historical_income_and_expenses",
        "inception_contributions_and_distributions",
        "pre_2026_token_awards_at_grant_values",
        "pre_2026_buyback_cash_history",
        "cash_settled_contributor_awards",
    ],
}


def validate(policy):
    if policy != POLICY and digest(policy) != LEGACY_POLICY_HASH:
        raise ValueError("Unreviewed opening equity")
    return policy


def project(month, periods, cash_lines, policy=None):
    policy = validate(POLICY if policy is None else policy)
    native = policy["version"] == POLICY["version"]

    def estimate(value):
        return metric(
            value,
            recognition="closing_balance",
            quality="estimate",
            reason=policy["basis"],
            refs=[policy["source"]],
        )

    if not month.startswith("2026-"):
        raise ValueError("Opening equity is defined only for the 2026 roll-forward")
    awards = [("opening", 1, estimate(policy.get("token_awards")))]
    buybacks = [("opening", 1, estimate(policy.get("opening_buybacks")))]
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
        if native:
            awards.append(
                (
                    key + ":cash-awards",
                    -1,
                    metric(
                        reason="Independent cash-settled award history has not been reconstructed"
                    ),
                )
            )
        elif key in policy["cash_awards"]:
            # The approved input is monthly; do not pretend its payment day is known.
            from calendar import monthrange

            end = f"{key}-{monthrange(int(key[:4]), int(key[5:]))[1]:02}"
            actual_cutoff = p.get("actual_cutoff", end)
            deduction = (
                metric(reason="Cash-settled award payment day not supplied")
                if actual_cutoff is None or actual_cutoff < end
                else estimate(policy["cash_awards"][key])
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
        "opening_earnings": estimate(policy.get("opening_earnings")),
        "opening_capital": estimate(policy.get("opening_capital")),
        "token_awards": total(awards),
        "buybacks_equity": total(buybacks),
    }
