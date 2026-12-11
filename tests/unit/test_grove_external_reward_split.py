"""Grove reference-month Merkl reward split (grove-entity.events.v2)."""

from datetime import date
from decimal import Decimal

import pytest

from settle.revenue.entity import grove_external_rewards as split
from settle.revenue.entity.build import row
from settle.revenue.entity.project import annual, decode, encode, known
from settle.revenue.verification import digest

FEB_E1 = Decimal("911984.63")
FEB_E2 = Decimal("18595.61")
FEB_E3 = Decimal("3152882.99")
FEB_EXTERNAL_E1 = Decimal("821306.031708030049765073")
FEB_EXTERNAL_E3 = Decimal("2963561.635045723390973932")


def reference_document(cutoff, cells):
    income = [
        row("statement.investment_income", "Allocation revenue", known(cells["total"])),
        row("investment.aave.horizon_rlusd", "Aave Horizon RWA RLUSD", known(cells["E1"])),
        row("investment.aave.horizon_usdc", "Aave Horizon RWA USDC", known(cells["E2"])),
        row("investment.aave.eth_rlusd", "Aave v3 RLUSD (Ethereum)", known(cells["E3"])),
    ]
    return dict(
        schema_version="entity-month.v1",
        prime="grove",
        cutoff=cutoff,
        policy_version="grove-entity.events.v1",
        configuration_revision="c" * 64,
        accounting_reference="0fa4450dfabfe816147c463e9105f7be079f7765",
        income=income,
        cash=[],
        balance=[],
        events=[],
        event_digest=digest([]),
        cash_evidence={},
        coverage={},
        statement_rows=[
            dict(
                id="interest",
                label="Allocation revenue",
                parent=None,
                depth=1,
                kind=None,
                metric_id="interest",
            ),
            dict(
                id="investment.aave.eth_rlusd",
                label="Aave v3 RLUSD (Ethereum)",
                parent="interest",
                depth=2,
                kind=None,
                metric_id="investment.aave.eth_rlusd",
            ),
            dict(
                id="funding",
                label="Cost of capital",
                parent=None,
                depth=1,
                kind=None,
                metric_id="funding",
            ),
        ],
    )


def record(document, order):
    return dict(
        prime="grove",
        cutoff=document["cutoff"],
        policy_version="grove-entity.events.v1",
        document=document,
        document_hash=digest(document),
        revision_id=digest(document)[:64],
        publication_order=order,
        computed_at="2026-12-01T00:00:00Z",
        code_version="test",
    )


def february():
    return record(
        reference_document(
            "2026-02-28",
            {
                "total": str(FEB_E1 + FEB_E2 + FEB_E3),
                "E1": str(FEB_E1),
                "E2": str(FEB_E2),
                "E3": str(FEB_E3),
            },
        ),
        1,
    )


def january():
    return record(
        reference_document(
            "2026-01-31",
            {"total": "120000", "E1": "50000", "E2": "20000", "E3": "50000"},
        ),
        1,
    )


def lines_of(report):
    return {line["id"]: line for line in report["lines"]}


def test_split_moves_rewards_out_of_reference_allocation_revenue():
    result = annual("grove", 2026, date(2026, 2, 28), [february()], "income")
    assert result["policy_version"] == "grove-entity.events.v2"
    lines = lines_of(result)

    reward = lines["rewards.lending.aave.eth_rlusd"]["values"]["2026-02"]
    assert Decimal(reward["value"]) == FEB_EXTERNAL_E3
    assert reward["status"] == "available"
    assert reward["recognition"] == "receipt"
    assert reward["quality"] == "supported"
    assert reward["basis"] == "external_token_distributions_received"
    assert reward["source_ref"] == february()["revision_id"]

    horizon = lines["rewards.lending.aave.horizon_rlusd"]["values"]["2026-02"]
    assert Decimal(horizon["value"]) == FEB_EXTERNAL_E1
    assert Decimal(
        lines["rewards.lending.aave.horizon_usdc"]["values"]["2026-02"]["value"]
    ) == Decimal("0")

    investment = lines["investment.aave.eth_rlusd"]["values"]["2026-02"]
    assert Decimal(investment["value"]) == FEB_E3 - FEB_EXTERNAL_E3
    assert investment["status"] == "available"
    assert lines["investment.aave.horizon_rlusd"]["values"]["2026-02"]["value"] == str(
        FEB_E1 - FEB_EXTERNAL_E1
    )

    family = lines["statement.family.allocation_rewards"]["values"]["2026-02"]
    assert Decimal(family["value"]) == FEB_EXTERNAL_E1 + FEB_EXTERNAL_E3
    assert family["status"] == "available"
    assert [c["id"] for c in lines["statement.family.allocation_rewards"]["components"]] == [
        v["reward_row"] for v in split.VENUES.values()
    ]

    # Allocation revenue is conserved: the split is reclassification, not new income.
    assert lines["statement.investment_income"]["values"]["2026-02"]["value"] == str(
        FEB_E1 + FEB_E2 + FEB_E3
    )

    # Display rows are spliced under Allocation revenue, before Cost of capital.
    ids = [r["id"] for r in result["statement_rows"]]
    family_at = ids.index("statement.family.allocation_rewards")
    assert ids.index("interest") < family_at < ids.index("funding")
    for venue in split.VENUES.values():
        assert venue["reward_row"] in ids
    layout = {r["id"]: r for r in result["statement_rows"]}
    assert layout["statement.family.allocation_rewards"]["parent"] == "interest"
    assert layout["rewards.lending.aave.eth_rlusd"]["parent"] == (
        "statement.family.allocation_rewards"
    )


def test_zero_reference_months_book_supported_zero_rewards():
    result = annual("grove", 2026, date(2026, 1, 31), [january()], "income")
    lines = lines_of(result)
    for venue in ("horizon_rlusd", "horizon_usdc", "eth_rlusd"):
        cell = lines[f"rewards.lending.aave.{venue}"]["values"]["2026-01"]
        assert cell["value"] == "0" and cell["status"] == "available"
    assert lines["investment.aave.eth_rlusd"]["values"]["2026-01"]["value"] == "50000"
    assert lines["statement.family.allocation_rewards"]["values"]["2026-01"]["value"] == "0"


def test_v1_selection_replays_the_frozen_reference_without_the_split():
    v2 = annual("grove", 2026, date(2026, 2, 28), [february()], "income")
    selected = decode(v2["selection"], "grove", 2026, "income")
    v1_selection = decode(
        encode({**selected, "policy_version": "grove-entity.events.v1"}),
        "grove",
        2026,
        "income",
    )
    v1 = annual("grove", 2026, date(2026, 2, 28), [february()], "income", selection=v1_selection)
    assert v1["policy_version"] == "grove-entity.events.v1"
    lines = lines_of(v1)
    assert lines["investment.aave.eth_rlusd"]["values"]["2026-02"]["value"] == str(FEB_E3)
    # Without native months, v1 has no reward rows at all.
    assert not [k for k in lines if k.startswith("rewards.lending.")]
    assert "statement.family.allocation_rewards" not in lines
    assert all(
        r["id"] not in {v["reward_row"] for v in split.VENUES.values()}
        and r["id"] != split.FAMILY_ROW
        for r in v1["statement_rows"]
    )


def test_policy_tokens_are_prime_scoped():
    v2 = annual("grove", 2026, date(2026, 2, 28), [february()], "income")
    selected = decode(v2["selection"], "grove", 2026, "income")
    assert selected["policy_version"] == "grove-entity.events.v2"
    spark_token = encode({**selected, "prime": "spark", "policy_version": "spark-entity.events.v2"})
    with pytest.raises(ValueError):
        decode(spark_token, "spark", 2026, "income")
    with pytest.raises(ValueError):
        annual(
            "grove",
            2026,
            date(2026, 2, 28),
            [february()],
            "income",
            policy_version="grove-entity.events.v3",
        )


def test_split_fails_closed_without_the_reference_allocation_cell():
    document = reference_document(
        "2026-02-28",
        {"total": str(FEB_E3), "E1": "0", "E2": "0", "E3": str(FEB_E3)},
    )
    document["income"] = [r for r in document["income"] if r["id"] != "investment.aave.eth_rlusd"]
    document["statement_rows"] = [
        r for r in document["statement_rows"] if r["id"] != "investment.aave.eth_rlusd"
    ]
    with pytest.raises(ValueError, match="published allocation cell"):
        annual("grove", 2026, date(2026, 2, 28), [record(document, 1)], "income")


def test_native_months_are_not_overlaid():
    native = dict(
        schema_version="entity-month.v1",
        prime="grove",
        cutoff="2026-10-31",
        policy_version="grove-entity.events.v1",
        configuration_revision="c" * 64,
        income=[
            row("statement.investment_income", "Allocation revenue", known("10")),
            row(
                "rewards.lending.aave.eth_rlusd",
                "Aave Ethereum RLUSD external rewards received",
                known("0"),
            ),
        ],
        cash=[],
        balance=[],
        events=[],
        event_digest=digest([]),
        cash_evidence={},
        coverage={},
    )
    result = annual("grove", 2026, date(2026, 10, 31), [february(), record(native, 2)], "income")
    lines = lines_of(result)
    native_cell = lines["rewards.lending.aave.eth_rlusd"]["values"]["2026-10"]
    assert native_cell["value"] == "0"
    assert native_cell["source_ref"] == record(native, 2)["revision_id"]
    assert lines["investment.aave.eth_rlusd"]["values"]["2026-02"]["value"] == str(
        FEB_E3 - FEB_EXTERNAL_E3
    )
