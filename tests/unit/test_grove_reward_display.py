"""Grove allocation-linked reward rows must render in the income statement."""

from datetime import date
from decimal import Decimal

from settle.revenue.entity.build import row
from settle.revenue.entity.project import annual, known
from settle.revenue.verification import digest

FEB_REWARD = Decimal("2963561.635045723390973932")
FEB_INCOME = Decimal("189321.353836988556975493")


def reference_document(cutoff, statement_rows):
    income = [
        row("statement.investment_income", "Allocation revenue", known("150000")),
        row("investment.aave.eth_rlusd", "Aave v3 RLUSD (Ethereum)", known("100000")),
        row("investment.aave.horizon_rlusd", "Aave Horizon RWA RLUSD", known("50000")),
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
        statement_rows=statement_rows,
    )


LAYOUT = [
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
        id="funding", label="Cost of capital", parent=None, depth=1, kind=None, metric_id="funding"
    ),
]


def native_document(cutoff):
    """A replayed native month: investment rows net of rewards, reward rows filled."""
    income = [
        row(
            "statement.investment_income", "Allocation revenue", known(str(FEB_INCOME + FEB_REWARD))
        ),
        row("investment.aave.eth_rlusd", "Aave v3 RLUSD (Ethereum)", known(str(FEB_INCOME))),
        row("investment.aave.horizon_rlusd", "Aave Horizon RWA RLUSD", known("50000")),
        row(
            "rewards.lending.aave.eth_rlusd",
            "Aave Ethereum RLUSD external rewards received",
            known(str(FEB_REWARD)),
        ),
        row("rewards.issuer.agora", "Agora incentive receipts", known("25")),
        row(
            "statement.family.allocation_rewards",
            "Allocation-linked incentives and rewards",
            known(str(FEB_REWARD + Decimal("25"))),
        ),
    ]
    return dict(
        schema_version="entity-month.v1",
        prime="grove",
        cutoff=cutoff,
        policy_version="grove-entity.events.v1",
        configuration_revision="c" * 64,
        income=income,
        cash=[],
        balance=[],
        events=[],
        event_digest=digest([]),
        cash_evidence={},
        coverage={},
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
        computed_at="2026-12-11T00:00:00Z",
        code_version="test",
    )


def rows_for(*documents):
    return [record(d, i) for i, d in enumerate(documents, 1)]


def test_reward_rows_render_under_allocation_revenue():
    result = annual(
        "grove",
        2026,
        date(2026, 2, 28),
        rows_for(reference_document("2026-01-31", LAYOUT), native_document("2026-02-28")),
        "income",
    )
    lines = {line["id"]: line for line in result["lines"]}

    # Display rows are spliced into the inherited layout, before Cost of capital.
    ids = [r["id"] for r in result["statement_rows"]]
    assert "statement.family.allocation_rewards" in ids
    assert "rewards.lending.aave.eth_rlusd" in ids
    assert "rewards.issuer.agora" in ids
    assert (
        ids.index("interest")
        < ids.index("statement.family.allocation_rewards")
        < ids.index("funding")
    )
    layout = {r["id"]: r for r in result["statement_rows"]}
    assert layout["statement.family.allocation_rewards"]["parent"] == "interest"
    assert layout["statement.family.allocation_rewards"]["depth"] == 2
    assert layout["rewards.lending.aave.eth_rlusd"]["parent"] == (
        "statement.family.allocation_rewards"
    )
    assert layout["rewards.lending.aave.eth_rlusd"]["depth"] == 3

    # Values are untouched: exactly what the month documents published.
    assert (
        Decimal(lines["rewards.lending.aave.eth_rlusd"]["values"]["2026-02"]["value"]) == FEB_REWARD
    )
    assert Decimal(lines["investment.aave.eth_rlusd"]["values"]["2026-02"]["value"]) == FEB_INCOME
    assert lines["rewards.lending.aave.eth_rlusd"]["values"]["2026-01"]["reason"] == (
        "Not part of this approved reference statement"
    )


def test_projection_is_deterministic():
    records = rows_for(reference_document("2026-01-31", LAYOUT), native_document("2026-02-28"))
    first = annual("grove", 2026, date(2026, 2, 28), records, "income")
    second = annual("grove", 2026, date(2026, 2, 28), records, "income")
    assert first == second


def test_selections_without_reward_rows_get_no_new_layout_rows():
    result = annual(
        "grove",
        2026,
        date(2026, 1, 31),
        rows_for(reference_document("2026-01-31", LAYOUT)),
        "income",
    )
    ids = {r["id"] for r in result["statement_rows"]}
    assert not [i for i in ids if i.startswith(("rewards.lending.", "rewards.issuer."))]
    assert "statement.family.allocation_rewards" not in ids
    assert not [k for k in {line["id"] for line in result["lines"]} if k.startswith("rewards.")]


def test_family_subtotal_derives_from_components_in_reference_months():
    """A subtotal missing from a reference month is still its components' sum."""
    from settle.revenue.entity.build import subtotal

    native = native_document("2026-04-30")
    subtotal(
        native["income"],
        "statement.family.aave_v3",
        "Aave v3",
        [("investment.aave.eth_rlusd", 1), ("investment.aave.horizon_rlusd", 1)],
    )
    result = annual(
        "grove",
        2026,
        date(2026, 5, 31),
        rows_for(reference_document("2026-05-31", LAYOUT), native),
        "income",
    )
    lines = {line["id"]: line for line in result["lines"]}
    family = lines["statement.family.aave_v3"]
    # April's cell is the native month's own subtotal.
    assert Decimal(family["values"]["2026-04"]["value"]) == FEB_INCOME + Decimal("50000")
    # May is still a reference import without the row; the projection must
    # derive it from the declared components instead of publishing a gap.
    may = family["values"]["2026-05"]
    assert may["status"] == "available" and Decimal(may["value"]) == Decimal("150000")
    assert [c["id"] for c in family["components"]] == [
        "investment.aave.eth_rlusd",
        "investment.aave.horizon_rlusd",
    ]


def test_published_native_allocation_total_wins_over_reference_components():
    native = native_document("2026-02-28")
    native["income"][0]["id"] = "statement.interest"
    reference = reference_document("2026-01-31", LAYOUT)
    reference["income"][0]["components"] = [
        {"id": "investment.aave.eth_rlusd", "sign": 1},
        {"id": "investment.aave.horizon_rlusd", "sign": 1},
    ]
    result = annual("grove", 2026, date(2026, 2, 28), rows_for(reference, native), "income")
    allocation = next(
        line for line in result["lines"] if line["id"] == "statement.investment_income"
    )
    assert Decimal(allocation["values"]["2026-02"]["value"]) == FEB_INCOME + FEB_REWARD


def test_pinned_grove_split_preserves_approved_income():
    import json
    from pathlib import Path

    from scripts.approved_dashboard_release import grove_income_with_merkl
    from settle.revenue.approved_dashboard import validate_statement

    root = Path(__file__).resolve().parents[2]
    base = root / "reporting-publications"
    original = "8c56d97c1e777b2035f1dc18dbc170389ec610950f82cf0ee55845023e7f9956"
    body = (base / "statements" / f"{original}.json").read_bytes()
    replay_path = "reconciliation/2026-01_to_2026-09/atoken-replay.json"
    replay = json.loads((root / replay_path).read_text())
    meta = {
        "prime": "grove",
        "year": 2026,
        "as_of": "2026-12-09",
        "view": "income",
        "revision": original,
        "published_at": "2026-12-10T13:28:38+00:00",
    }
    before = validate_statement(body, meta)
    rebased_meta, rebased_body = grove_income_with_merkl((meta, body), replay_path, replay)
    after = validate_statement(rebased_body, rebased_meta)
    old_lines = {line["id"]: line for line in before["lines"]}
    new_lines = {line["id"]: line for line in after["lines"]}
    reward = new_lines["statement.family.allocation_rewards"]
    aave = "reference.income.L7.fam.Aave v3"
    for month in ("2026-02", "2026-04", "2026-07"):
        assert Decimal(old_lines[aave]["values"][month]["value"]) == (
            Decimal(new_lines[aave]["values"][month]["value"])
            + Decimal(reward["values"][month]["value"])
        )
    assert Decimal(reward["total"]["known_value"]).quantize(Decimal("0.01")) == Decimal(
        "7643860.08"
    )
    for ident in ("statement.investment_income", "statement.net_income"):
        assert old_lines[ident] == new_lines[ident]
    assert before["periods"] == after["periods"]
    assert before["source_manifest"] == after["source_manifest"]
