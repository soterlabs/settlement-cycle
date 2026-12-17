"""Append-only reporting components, isolated from MSC and native revenue."""

from copy import deepcopy
from datetime import date, timedelta
from decimal import Decimal, localcontext

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .financial import number
from .verification import canonical, digest


def validate_document(document):
    from .spark_morpho_review import blue_chip, base_income
    if "blue_chip_usdt" in document and document["blue_chip_usdt"] != blue_chip(document):
        raise ValueError("Invalid Blue Chip USDT evidence")
    if "base_merkl" in document and document["base_merkl"] != base_income(document["treasury"]):
        raise ValueError("Invalid Base MORPHO reward")
    if "reserve_replay" in document:
        from .spark_reserve_replay import monthly as reserve_month

        expected = reserve_month(document)
        if not expected or document["reserve_replay"] != expected:
            raise ValueError("Treasury remeasurement differs from the verified inventory")

    if "stable_scope" in document:
        from .spark_stable_scope import monthly as stable_month

        expected = stable_month(document["cutoff"])
        if not expected or document["stable_scope"] != expected:
            raise ValueError("Invalid reviewed Savings coverage")

    if "indexed_supply" in document:
        from .spark_indexed_replay import monthly

        expected = monthly(document["cutoff"])
        if not expected or document["indexed_supply"] != expected:
            raise ValueError("SparkLend evidence differs from the indexed replay")

    if "sky_funding_reconciliation_iv" in document:
        from .msc_gross_ledger import funding_correction

        expected = funding_correction(document["cutoff"])
        if expected is None or document["sky_funding_reconciliation_iv"] != expected:
            raise ValueError("Sky funding correction differs from the approved earning schedule")
    if "anchorage_receipt_interest" in document:
        from .spark_anchorage_receipt_interest import monthly as anchorage_month

        expected = anchorage_month(document["cutoff"])
        if expected is None or document["anchorage_receipt_interest"] != expected:
            raise ValueError("Reviewed Anchorage receipt interest differs")
    if "maple_direct_receipt" in document:
        from .spark_maple_direct import monthly as maple_month

        expected = maple_month(document["cutoff"])
        if expected is None or document["maple_direct_receipt"] != expected:
            raise ValueError("Reviewed direct Maple receipt differs")
    if "pau_susdc" in document:
        from .spark_autumn_yield import monthly as pau_month

        expected = pau_month(document["cutoff"])
        if expected is None or document["pau_susdc"] != expected:
            raise ValueError("Reviewed PAU sUSDC yield differs")
    if "pyusd_conversion" in document:
        from .spark_conversions import monthly as pyusd_month

        expected = pyusd_month(document["cutoff"])
        if expected is None or document["pyusd_conversion"] != expected:
            raise ValueError("Reviewed PYUSD conversion result differs")
    if "rlusd_conversion" in document:
        from .spark_rlusd_conversion import monthly as rlusd_month

        expected = rlusd_month(document["cutoff"])
        if expected is None or document["rlusd_conversion"] != expected:
            raise ValueError("Reviewed RLUSD conversion result differs")
    if "susds_evidence" in document:
        from .spark_susds_evidence import monthly as susds_month

        expected = susds_month(document["cutoff"])
        if expected is None or document["susds_evidence"] != expected:
            raise ValueError("Reviewed sUSDS result differs")
    if "launch_liquidity" in document:
        from .spark_launch_liquidity import monthly as launch_month
        saved_launch = document["launch_liquidity"]
        if saved_launch != launch_month(document["cutoff"], include_reviewed_returns=saved_launch.get("returns_policy") == 2):
            raise ValueError("Launch-liquidity evidence differs")
    from .spark_steakhouse import validate_document as validate_steakhouse
    validate_steakhouse(document)
    from .spark_sky_staking import validate_document as validate_staking
    validate_staking(document)
    if document.get("sde_cash") is not None:
        from .spark_sde_cash import validate_document as validate_sde
        validate_sde(document)
    if (
        document.get("schema_version") != "spark-onchain.v1"
        or document["period_start"] != document["cutoff"][:7] + "-01"
    ):
        raise ValueError("Invalid Spark component identity")
    date.fromisoformat(document["cutoff"])
    with localcontext() as ctx:
        ctx.prec = 60
        for family in ("savings_interest", "statement_allocations", "native_supplies"):
            for row in document.get(family, {}).values():
                proof = row.get("absence_proof")
                if proof and (
                    proof.get("opening_code") != "0x"
                    or proof.get("closing_code") != "0x"
                    or proof.get("event_count") != 0
                    or number(row["value"]) != 0
                ):
                    raise ValueError("Invalid undeployed-contract zero proof")
        for program, row in document.get("issuer_income", {}).items():
            if program not in ("rlusd", "pyusd", "usdg"):
                raise ValueError("Unknown monthly issuer program")
            if row.get("basis") == "issuer_observed_payment_period_daily_accrual.v1":
                from .issuer_periods import allocate
                expected = allocate(program, date.fromisoformat(document["period_start"]),
                                    date.fromisoformat(document["cutoff"]), row.get("payments", []),
                                    observed_through=date.fromisoformat(row["observed_through"]))
                if any(row.get(k) != v for k, v in expected.items()):
                    raise ValueError("Issuer payment-period reconstruction differs")
                continue
            if row.get("status") == "available":
                value = number(row["value"])
                if row.get("program") != program:
                    raise ValueError("Monthly issuer program identity differs")
                if program == "usdg" and value != number(row.get("period_receipts_usd", "0")):
                    raise ValueError("USDG income differs from verified receipts")
                if program != "usdg" and row.get("basis") != "issuer_program_not_started":
                    days = row.get("daily", [])
                    first, last = date.fromisoformat(document["period_start"]), date.fromisoformat(document["cutoff"])
                    expected = [str(first + timedelta(days=i)) for i in range((last - first).days + 1)]
                    if [d["date"] for d in days] != expected:
                        raise ValueError("Monthly issuer daily coverage is incomplete")
                    if sum((number(d["accrual"]) for d in days), Decimal(0)) != value:
                        raise ValueError("Monthly issuer accrual does not reconcile")
                    if any(sum((number(c["accrual"]) for c in d["components"]), Decimal(0)) != number(d["accrual"]) for d in days):
                        raise ValueError("Monthly issuer eligible components do not reconcile")
        for row in document.get("curator_fees", {}).values():
            if row.get("status") in ("available", "partial"):
                opening, earned, paid, closing = (
                    number(row[key])
                    for key in (
                        "opening_pending_usd",
                        "accrued_usd",
                        "received_usd",
                        "closing_pending_usd",
                    )
                )
                if min(opening, paid, closing) < 0 or opening + earned - paid != closing:
                    raise ValueError("Unreconciled curator fee ledger")
        for venue, row in document.get("curator_attribution", {}).items():
            from .spark_onchain import CURATORS
            spec = next((spec for spec in CURATORS if spec[0] == venue), None)
            attribution = row.get("attribution", {})
            if spec is None or (row.get("venue"), row.get("chain"), row.get("vault")) != spec[:3]:
                raise ValueError("Unexpected attributed curator identity")
            if attribution.get("status") != "available":
                raise ValueError("Incomplete curator attribution must remain in the error ledger")
            scope = attribution.get("ownership_scope", [])
            if (not scope or scope != sorted(set(scope)) or row["recipient_filter"] not in scope
                    or any(len(a) != 42 or not a.startswith("0x") for a in scope)):
                raise ValueError("Invalid curator ownership scope")
            for gross, own, external in (("accrued_usd", "self_rebate_accrued_usd", "external_accrued_usd"),
                                          ("received_usd", "self_received_usd", "external_received_usd")):
                if abs(number(row[gross]) - number(attribution[own]) - number(attribution[external])) > Decimal("1e-45"):
                    raise ValueError("Curator self/external split does not reproduce gross fees")
            for edge in ("opening", "closing"):
                if not 0 <= number(attribution[edge + "_owned_shares"]) <= number(row[edge + "_total_supply"]):
                    raise ValueError("Controlled shares exceed total vault supply")
        from .spark_savings import VAULTS

        expected_assets = dict(
            zip(VAULTS, ("USDC", "USDT", "WETH", "PYUSD", "USDC", "USDG"), strict=True)
        )
        for venue, row in document.get("savings_interest", {}).items():
            if venue not in expected_assets or row.get("venue") != venue:
                raise ValueError("Unexpected Savings identity")
            if row.get("status") in ("available", "partial"):
                if row.get("asset") != expected_assets[venue]:
                    raise ValueError("Savings underlying differs from reviewed identity")
                opening, closing, deposits, withdrawals, interest, rounding = (
                    number(row[key])
                    for key in (
                        "opening_claim_units",
                        "closing_claim_units",
                        "deposits_units",
                        "withdrawals_units",
                        "interest_units",
                        "share_rounding_units",
                    )
                )
                if (
                    min(opening, closing, deposits, withdrawals) < 0
                    or closing - opening - deposits + withdrawals != interest + rounding
                ):
                    raise ValueError("Unreconciled Savings capital/interest bridge")
                number(row["value"])
                if row["asset"] != "WETH" and number(row["value"]) != interest:
                    raise ValueError("Stablecoin interest must be valued at par")
                if row["asset"] == "WETH" and not row.get("absence_proof"):

                    prices = row["daily_translation"]
                    start = date.fromisoformat(document["period_start"])
                    end = date.fromisoformat(row.get("period_end", document["cutoff"]))
                    expected_days = [
                        str(start + timedelta(days=i)) for i in range((end - start).days + 1)
                    ]
                    if [p["date"] for p in prices] != expected_days or any(
                        number(p["usd_price"]) <= 0 for p in prices
                    ):
                        raise ValueError("ETH Savings translation days are incomplete or invalid")
                    units = sum((number(p["interest_units"]) for p in prices), Decimal(0))
                    usd = sum(
                        (number(p["interest_units"]) * number(p["usd_price"]) for p in prices),
                        Decimal(0),
                    )
                    if units != interest or usd != number(row["value"]):
                        raise ValueError("ETH Savings translation does not reconcile")
        for family in ("native_supplies", "statement_allocations"):
            for row in document.get(family, {}).values():
                proof = row.get("reconciliation")
                if proof and row.get("status") == "available":
                    opening, closing, capital, interest = (
                        number(proof[k])
                        for k in (
                            "opening_claim_units",
                            "closing_claim_units",
                            "net_capital_units",
                            "interest_units",
                        )
                    )
                    if min(opening, closing) < 0 or closing - opening - capital != interest:
                        raise ValueError("Unreconciled supply capital/interest bridge")
                    if row.get("translation_policy"):

                        start = date.fromisoformat(document["period_start"])
                        end = date.fromisoformat(document["cutoff"])
                        prices = row["daily_translation"]
                        if [p["date"] for p in prices] != [
                            str(start + timedelta(days=i)) for i in range((end - start).days + 1)
                        ]:
                            raise ValueError("Incomplete supply translation days")
                        if any(number(p["usd_price"]) <= 0 for p in prices):
                            raise ValueError("Invalid supply translation price")
                        if sum(
                            (number(p["interest_units"]) for p in prices), Decimal(0)
                        ) != interest or sum(
                            (number(p["interest_units"]) * number(p["usd_price"]) for p in prices),
                            Decimal(0),
                        ) != number(row["value"]):
                            raise ValueError("Unreconciled supply daily translation")
                    elif number(row["value"]) != interest:
                        raise ValueError("Supply revenue differs from reconciled interest")
        for row in document.get("amm_fees", {}).values():
            proof = row.get("capital_reconciliation", {})
            if proof.get("status") == "available" and number(
                proof["closing_position_usd"]
            ) - number(proof["opening_position_usd"]) - number(
                proof["net_capital_added_usd"]
            ) + number(row["value"]) != number(proof["gross_return_usd"]):
                raise ValueError("Unreconciled AMM capital/return bridge")
        for row in document.get("amm_fees", {}).values():
            if row.get("status") in ("available", "partial") and (
                number(row["collected_usd"])
                + number(row["closing_pending_usd"])
                - number(row["opening_pending_usd"])
                != number(row["value"])
            ):
                raise ValueError("Unreconciled AMM fee accrual")
        for row in document.get("gains", {}).values():
            if row.get("status") in ("available", "partial"):
                net = number(row["value"])
                if row.get("daily_revaluation"):

                    start = date.fromisoformat(document["period_start"])
                    end = date.fromisoformat(document["cutoff"])
                    entries = row["daily_revaluation"]
                    if [p["date"] for p in entries] != [
                        str(start + timedelta(days=i)) for i in range((end - start).days + 1)
                    ]:
                        raise ValueError("Net revaluation dates do not cover the period")
                    if [p["asset_bridge"] for p in entries] != document.get(
                        "statement_allocations", {}
                    ).get("sparklend.weth", {}).get("daily_translation") or [
                        p["liability_bridge"] for p in entries
                    ] != document.get("savings_interest", {}).get("S58", {}).get("daily_liability"):
                        raise ValueError("Net revaluation does not use the saved source claims")
                    previous = {}
                    previous_price = None
                    for entry in entries:
                        opening_price, closing_price = (
                            number(entry["opening_usd_price"]),
                            number(entry["closing_usd_price"]),
                        )
                        if min(opening_price, closing_price) <= 0 or (
                            previous_price is not None and opening_price != previous_price
                        ):
                            raise ValueError("Net revaluation closing quotes do not reconcile")
                        if number(entry["asset_price_gain_usd"]) != number(
                            entry["asset_bridge"]["opening_claim_units"]
                        ) * (closing_price - opening_price) or number(
                            entry["depositor_offset_usd"]
                        ) != number(entry["liability_bridge"]["opening_claim_units"]) * (
                            closing_price - opening_price
                        ):
                            raise ValueError(
                                "Net revaluation gain differs from the daily closing convention"
                            )
                        previous_price = closing_price
                        for family in ("asset_bridge", "liability_bridge"):
                            part = entry[family]
                            opening, closing, capital, earned = (
                                number(part[k])
                                for k in (
                                    "opening_claim_units",
                                    "closing_claim_units",
                                    "net_capital_units",
                                    "interest_units",
                                )
                            )
                            if closing - opening - capital != earned or (
                                family in previous and previous[family] != opening
                            ):
                                raise ValueError(
                                    "Net revaluation daily claim bridges do not reconcile"
                                )
                            previous[family] = closing
                    if sum(
                        (number(p["asset_price_gain_usd"]) for p in entries), Decimal(0)
                    ) != number(row["asset_price_gain_usd"]) or sum(
                        (number(p["depositor_offset_usd"]) for p in entries), Decimal(0)
                    ) != number(row["depositor_offset_usd"]):
                        raise ValueError("Net revaluation daily gains do not reconcile")
                if "asset_price_gain_usd" in row and abs(
                    number(row["asset_price_gain_usd"]) - number(row["depositor_offset_usd"]) - net
                ) > Decimal("1e-36"):
                    raise ValueError("Net gain does not offset depositor liabilities")


def publish(conn, document, *, code_version, configuration_version):
    if (
        document.get("schema_version") != "spark-onchain.v1"
        or document["period_start"] != document["cutoff"][:7] + "-01"
    ):
        raise ValueError("Invalid Spark reporting component period")
    validate_document(document)
    if not code_version or not configuration_version:
        raise ValueError("Missing Spark reporting component version")
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """SELECT * FROM reporting_spark_components WHERE cutoff BETWEEN %s AND %s
            ORDER BY cutoff DESC,publication_order DESC LIMIT 1""",
            (document["period_start"], document["cutoff"]),
        )
        previous = cur.fetchone()
    if previous:
        document = carry_forward(document, previous)
    validate_document(document)
    identity = {
        "document_hash": digest(document),
        "code_version": code_version,
        "configuration_version": configuration_version,
    }
    revision = digest(identity)
    conn.execute(
        """INSERT INTO reporting_spark_components
        (revision_id,cutoff,document,document_hash,code_version,configuration_version)
        VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
        (
            revision,
            document["cutoff"],
            Jsonb(document),
            identity["document_hash"],
            code_version,
            configuration_version,
        ),
    )
    return revision


def carry_forward(document, previous):
    """Retain known same-month amounts after a failed refresh, with old bounds."""
    result = deepcopy(document)
    if previous["document"]["period_start"] != document["period_start"]:
        return result

    def retained(new, old):
        if new.get("status") != "unavailable" or old.get("status") not in ("available", "partial"):
            return new
        return {
            **old,
            "status": "partial",
            "reason": "retained_after_refresh_failure",
            "period_end": old.get("period_end", str(previous["cutoff"])),
            "retained_source_revision": old.get(
                "retained_source_revision", previous["revision_id"]
            ),
        }

    result["reserve_fees"] = retained(
        result.get("reserve_fees", {}), previous["document"].get("reserve_fees", {})
    )
    if "steakhouse" in result:
        result["steakhouse"] = retained(
            result["steakhouse"], previous["document"].get("steakhouse", {}))
    if "sky_staking" in result:
        result["sky_staking"] = retained(
            result["sky_staking"], previous["document"].get("sky_staking", {}))
    for family in (
        "curator_fees",
        "gains",
        "native_supplies",
        "savings_interest",
        "statement_allocations",
        "amm_fees",
        "issuer_income",
    ):
        for key, value in result.get(family, {}).items():
            result[family][key] = retained(value, previous["document"].get(family, {}).get(key, {}))
    for root, families in (("treasury", ("fees", "rewards", "gains")), ("ownership", ("venues",))):
        for family in families:
            for key, value in result.get(root, {}).get(family, {}).items():
                result[root][family][key] = retained(value, previous["document"].get(root, {}).get(family, {}).get(key, {}))
    if "ownership" in result:
        result["ownership"]["funding_adjustment"] = retained(
            result["ownership"].get("funding_adjustment", {}),
            previous["document"].get("ownership", {}).get("funding_adjustment", {}))
    return result


def year_rows(conn, year, *, revisions=None):
    with conn.cursor(row_factory=dict_row) as cur:
        if revisions is not None:
            cur.execute(
                "SELECT * FROM reporting_spark_components WHERE revision_id = ANY(%s)", (revisions,)
            )
        else:
            cur.execute(
                """SELECT DISTINCT ON (cutoff) * FROM reporting_spark_components
                WHERE cutoff BETWEEN %s AND %s ORDER BY cutoff,publication_order DESC""",
                (f"{year}-01-01", f"{year}-12-31"),
            )
        rows = canonical(cur.fetchall())
    for row in rows:
        if digest(row["document"]) != row["document_hash"]:
            raise ValueError("Spark reporting component hash mismatch")
        validate_document(row["document"])
        row["source"] = {
            "kind": "spark_onchain_components",
            "revision_id": row["revision_id"],
            "cutoff": row["cutoff"],
            "result_hash": row["document_hash"],
            "currency": "USD",
            "code_version": row["code_version"],
            "configuration_version": row["configuration_version"],
            "opening_pins": row["document"].get("opening_pins", {}),
            "closing_pins": row["document"].get("closing_pins", {}),
        }
    return rows


def select(rows, year, as_of, selection=None):
    chosen = []
    for month in range(1, 13):
        key = f"{year}-{month:02}"
        if selection is not None:
            ref = selection["offchain_revisions"][month - 1]
            match = next((row for row in rows if row["revision_id"] == ref), None) if ref else None
            if ref and (not match or match["cutoff"][:7] != key or match["cutoff"] > str(as_of)):
                raise ValueError("Retained Spark component revision unavailable")
        else:
            matches = [
                row for row in rows if row["cutoff"][:7] == key and row["cutoff"] <= str(as_of)
            ]
            match = max(
                matches, key=lambda row: (row["cutoff"], row["publication_order"]), default=None
            )
        chosen.append(match)
    return chosen
