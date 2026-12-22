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
V4 = {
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

# The Sheet's 31 December 2025 equity at accounting-reference 505f039, from v4 (afd038b).
# Spark joins on 31 May 2025, with its operating wallets and its allocation system on
# their own Opening balance lines (D-101 to D-106, D-088, D-103). Each movement is
# named by the decision behind it. Total equity moves by -39,739.66: Lido wstETH
# leaves Non-stable assets (D-249), and accrued expenses rise by 114,800.43
# (D-168, D-270, D-040; spark_payables v2).
RESTATEMENT = {
    "operating_wallets": {
        "remeasured_at_30_june_D104": "8399.70",
        "joined_at_31_may_D102_D104": "355148.86",
    },
    "allocation_system": {"joined_at_30_june_D088_D103": "-1341568.07"},
    "opening_earnings": {
        "31_may_allocation_deficit_to_opening_balance_D088_D221": "657749.48",
        "lido_wsteth_reward_tokens_off_statements_D249": "-247032.21",
        "june_allocation_system_off_income_D089": "684183.55",
        "unidentified_receipts_D259": "396889.55",
        "other_interest_income_D028": "31225.02",
        "nonstable_gains_and_stablecoin_swaps_D007_D157_D284": "22.20",
        "eth_and_gas_paid_out_D007": "-81526.22",
        "own_tokens_to_unidentified_payee_D052": "-195250.89",
        "june_devco_operating_expenses_D102_D134": "-381020.20",
        "june_tokens_paid_out_D102_D007": "-246202.63",
        "june_wallet_gains_and_interest_D102_D007_D028": "107255.46",
        "curve_susds_usdt_sky_charge_D061_D303": "8573.39",
        "base_rate_nov_dec_D253": "8233.83",
        "stablecoin_swap_and_other_interest_D284_D028": "-71.39",
        "rounding_in_the_sheet_2025_lines": "0.02",
    },
    "token_awards": {"own_tokens_to_unidentified_payee_D052": "195250.89"},
}


def _moved(value, key):
    return str(Decimal(value) + sum(map(Decimal, RESTATEMENT[key].values())))


OPENING_PARTS = {
    "operating_wallets": _moved(V4["opening_capital"], "operating_wallets"),
    "allocation_system": _moved("0", "allocation_system"),
}
POLICY = {
    **V4,
    "version": "spark-opening-equity.2025-restatement.v5",
    "source": "https://github.com/soterlabs/accounting-reference/compare/afd038b...505f039",
    "basis": "Provisional 2025 restatement to the Sheet of 22 Dec 2026, from a 31 May 2025 start",
    "restatement": RESTATEMENT,
    "opening_parts": OPENING_PARTS,
    "opening_capital": str(sum(map(Decimal, OPENING_PARTS.values()))),
    "opening_earnings": _moved(V4["opening_earnings"], "opening_earnings"),
    "token_awards": _moved(V4["token_awards"], "token_awards"),
}


def validate(policy):
    if policy not in (POLICY, V4, V3) and digest(policy) not in (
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
        elif policy == V4:
            result.update(
                basis=policy["basis"],
                source_paths=[V3["source"], policy["approval"], policy["source"]],
            )
        elif policy == POLICY:
            result.update(
                basis=policy["basis"],
                source_paths=[V3["source"], policy["approval"], V4["source"], policy["source"]],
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
    parts = {
        "opening_capital." + key: estimate(value)
        for key, value in policy.get("opening_parts", {}).items()
    }
    return {
        "opening_earnings": estimate(policy.get("opening_earnings")),
        "opening_capital": estimate(policy.get("opening_capital")),
        **parts,
        "token_awards": total(awards),
        "buybacks_equity": total(buybacks),
    }
