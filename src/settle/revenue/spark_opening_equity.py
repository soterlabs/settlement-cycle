"""Source-bound opening equity; legacy selections remain read-only reproducible.

New publications use the approved provisional inputs until an independent replay
supersedes them. No generated statement or assets-minus-debt residual is read.
"""

from decimal import Decimal

from .cash_flow.model import metric, total
from .verification import digest

# These hashes identify the two older policies in retained documents.
LEGACY_POLICY_HASH = "fe5bb40dc3dbec2d90c9eefa9d380b73d9041333cc7f2d15ec225437bce112b9"
UNRECONSTRUCTED_POLICY_HASH = "0f3a531d577067aa52ad18b8590c39bba484ee7fe8a867a7b430357a99db7777"

V3 = {
    "version": "spark-opening-equity.approved-provisional.v3",
    "source": "https://github.com/soterlabs/settlement-cycle/pull/324#issuecomment-7586779399",
    "approval": "https://github.com/soterlabs/settlement-cycle/pull/298",
    "as_of": "2025-12-31",
    "opening_earnings": "-61828587.67",
    "token_awards": "81612739.67",
    "opening_capital": "1628504.60",
    "opening_buybacks": "0",
    "cash_awards": {"2026-07": "1260870.02"},
    "basis": "authored_provisional_opening_pending_independent_replay",
    "superseded_by": "independent opening equity and cash-award replay",
}


# December 2025 movements only. The campaigns are an expense and an equal
# equity credit, so only the other four items change total opening equity.
CAMPAIGNS = {"user_incentives": "1361872.30", "listing": "3230334.21"}
MOVEMENTS = {
    "prelaunch_net_assets_D221": "-372870.55",
    "grove_usde_share": "-1735329.00",
    "funding_cost": "-710076.78",
    "sparklend_weth": "103750.71",
}
awards = sum(map(Decimal, CAMPAIGNS.values()))
POLICY = {
    **V3,
    "version": "spark-opening-equity.2025-restatement.v4",
    "source": "https://github.com/soterlabs/accounting-reference/compare/abce5e9...6806b3b",
    "approval": V3["approval"],
    "basis": "Provisional December 2025 restatement, including D-221 and D-256",
    "campaigns": CAMPAIGNS,
    "movements": MOVEMENTS,
    "opening_earnings": str(
        Decimal(V3["opening_earnings"]) + sum(map(Decimal, MOVEMENTS.values())) - awards
    ),
    "token_awards": str(Decimal(V3["token_awards"]) + awards),
}


def validate(policy):
    if policy not in (POLICY, V3) and digest(policy) not in (
        LEGACY_POLICY_HASH,
        UNRECONSTRUCTED_POLICY_HASH,
    ):
        raise ValueError("Unreviewed opening equity")
    return policy


def project(month, periods, cash_lines, policy=None):
    policy = validate(POLICY if policy is None else policy)
    unreconstructed = policy["version"] == "spark-opening-equity.native-evidence.v2"

    def estimate(value):
        result = metric(
            value,
            recognition="closing_balance",
            quality="estimate",
            reason=policy["basis"],
            refs=[policy["source"]],
        )
        if policy == V3:
            result.update(
                basis=policy["basis"],
                reason="User-approved provisional opening (2026-12-05); independent replay pending",
                source_paths=[policy["approval"], policy["source"]],
            )
        elif policy == POLICY:
            result.update(
                basis=policy["basis"],
                source_paths=[V3["source"], policy["approval"], policy["source"]],
            )
        return result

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
        if unreconstructed:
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
