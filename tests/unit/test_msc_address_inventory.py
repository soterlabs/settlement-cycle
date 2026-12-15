"""Address classification and reproducibility for the monitoring export."""

import importlib.util
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "export_addresses", ROOT / "scripts/export_msc_addresses.py"
)
export = importlib.util.module_from_spec(spec)
spec.loader.exec_module(export)


def test_committed_export_is_current():
    assert (ROOT / "monitoring/msc_addresses.csv").read_text() == export.render(
        export.build_rows(ROOT / "config")
    )


def test_real_monitoring_boundaries_and_venue_context():
    rows = export.build_rows(ROOT / "config")
    assert {r["prime"] for r in rows} == {"spark", "grove", "obex", "osero", "keel", "skybase"}
    assert any(
        r["watch_alm"] == "true" and r["address"] == "0x0dcd9298e163dfd3c0b5b00f0d9093c36e40a153"
        for r in rows
    )
    assert all(r["watch_alm"] == "false" for r in rows if r["role"] == "subproxy")
    oracle = [
        r
        for r in rows
        if r["prime"] == "grove" and r["venue_id"] == "E20" and r["role"] == "oracle"
    ]
    assert oracle and all(r["chain"] == "ethereum" for r in oracle)
    assert any(
        r["venue_id"] == "E20" and r["role"] == "venue_token" and r["chain"] == "avalanche_c"
        for r in rows
    )
    assert any(
        r["venue_id"] == "S67" and r["msc_enabled"] == "false" and r["role"] == "payment_source"
        for r in rows
    )
    assert any(
        r["role"] == "external_yield_source" and r["start_date"] == "2026-09-01" for r in rows
    )
    assert any(r["role"] == "principal_return_override" for r in rows)
    assert any(
        r["source_file"] == "config/issuer_redemptions.yaml" and r["role"] == "redemption_payer"
        for r in rows
    )
    assert any(r["is_zero_address"] == "true" and r["watch_alm"] == "false" for r in rows)


def write_config(tmp_path, venue):
    doc = {
        "id": "test",
        "start_date": "2026-01-01",
        "addresses": {"ethereum": {"alm": "0x" + "aB" * 20}},
        "venues": [venue],
    }
    (tmp_path / "test.yaml").write_text(yaml.safe_dump(doc))


def test_legacy_disabled_flags_shared_addresses_and_embedded_hashes(tmp_path):
    address = "0x" + "aB" * 20
    venue = {
        "id": "V1",
        "label": "Example",
        "chain": "base",
        "display_only": True,
        "token": {"address": address, "symbol": "USDC"},
        "holder_override": address,
        "start_date": "2026-03-01",
        "end_date": "2026-09-30",
        "note": f"Ignore prose {address}",
        "transaction": "0x" + "ab" * 32,
        "new_route": address,
    }
    write_config(tmp_path, venue)
    rows = export.build_rows(tmp_path)
    assert len(rows) == 4  # preserve each role, ignore prose/transaction hashes
    assert {r["chain"] for r in rows} == {"ethereum", "base"}
    assert all(r["address"] == address.lower() for r in rows)
    assert all(
        r["msc_enabled"] == "false" and r["end_date"] == "2026-09-30" for r in rows if r["venue_id"]
    )
    assert any(r["role"] == "configured_address" for r in rows)  # unknown semantics stay visible


def test_ambiguous_chain_fails_instead_of_guessing_ethereum(tmp_path):
    write_config(tmp_path, {"id": "V1", "label": "Bad", "token": {"address": "0x" + "11" * 20}})
    with pytest.raises(ValueError, match="Unresolved chain"):
        export.build_rows(tmp_path)


def test_receipt_chain_overrides_venue_and_unknown_supplement_fails(tmp_path):
    write_config(
        tmp_path,
        {
            "id": "V1",
            "label": "Cross-chain",
            "chain": "base",
            "cash_distributions": [{"chain": "ethereum", "payer": "0x" + "22" * 20}],
        },
    )
    rows = export.build_rows(tmp_path)
    assert next(r for r in rows if r["role"] == "payment_source")["chain"] == "ethereum"
    (tmp_path / "redemptions.yaml").write_text(
        yaml.safe_dump({"venues": [{"prime": "test", "venue_id": "missing"}]})
    )
    with pytest.raises(ValueError, match="Unknown supplementary venue"):
        export.build_rows(tmp_path)


def test_payer_activation_uses_normalized_address(tmp_path):
    payer = "0x" + "AB" * 20
    doc = {
        "id": "test",
        "addresses": {},
        "start_date": "2026-01-01",
        "external_alm_sources": {"ethereum": [payer]},
        "external_alm_source_start_dates": {"ethereum": {payer.lower(): "2026-09-01"}},
    }
    (tmp_path / "test.yaml").write_text(yaml.safe_dump(doc))
    rows = export.build_rows(tmp_path)
    assert (
        next(r for r in rows if r["role"] == "external_yield_source")["start_date"] == "2026-09-01"
    )


@pytest.mark.parametrize("missing", [False, True])
def test_empty_or_missing_config_cannot_replace_inventory(tmp_path, missing):
    import subprocess
    import sys

    output = tmp_path / "inventory.csv"
    output.write_text("existing inventory\n")
    config = tmp_path / "missing" if missing else tmp_path
    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts/export_msc_addresses.py"),
            "--config-dir",
            str(config),
            "--output",
            str(output),
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert "No Prime configurations" in result.stderr
    assert output.read_text() == "existing inventory\n"


def test_supplement_inherits_parent_and_venue_date_bounds(tmp_path):
    write_config(
        tmp_path,
        {
            "id": "V1",
            "label": "Venue",
            "chain": "ethereum",
            "end_date": "2026-09-30",
            "token": {"address": "0x" + "11" * 20},
        },
    )
    (tmp_path / "redemptions.yaml").write_text(
        yaml.safe_dump(
            {
                "venues": [
                    {
                        "prime": "test",
                        "venue_id": "V1",
                        "cash_payer": "0x" + "22" * 20,
                        "start_date": "2025-01-01",
                        "end_date": "2026-12-31",
                    }
                ]
            }
        )
    )
    rows = export.build_rows(tmp_path)
    payer = next(r for r in rows if r["role"] == "redemption_payer")
    assert payer["start_date"] == "2026-01-01"
    assert payer["end_date"] == "2026-09-30"


@pytest.mark.parametrize("duplicate", ["Prime", "venue"])
def test_duplicate_ids_cannot_mislabel_supplementary_addresses(tmp_path, duplicate):
    venue = {
        "id": "V1",
        "label": "Original",
        "chain": "ethereum",
        "token": {"address": "0x" + "11" * 20},
    }
    write_config(tmp_path, venue)
    path = tmp_path / "test.yaml"
    doc = yaml.safe_load(path.read_text())
    if duplicate == "Prime":
        (tmp_path / "other.yaml").write_text(yaml.safe_dump(doc))
    else:
        doc["venues"].append({**venue, "chain": "base", "label": "Conflicting"})
        path.write_text(yaml.safe_dump(doc))
    with pytest.raises(ValueError, match=f"Duplicate {duplicate} ID"):
        export.build_rows(tmp_path)


def test_known_counterparties_and_code_defined_addresses_are_exported():
    rows = export.build_rows(ROOT / "config")
    known = {r["address"]: r for r in rows if r["role"] == "known_counterparty"}
    assert known["0xc6a7d3662e7d38f8e3a1e991116f6c3628bd7edf"]["label"].startswith("Agora AUSD instance: mint")
    assert known["0x1196f688c585d3e5c895ef8954ffb0dcdafc566a"]["prime"] == "spark"
    from settle.compute.grove_buidl_subscriptions import DEPOSIT_WALLET
    from settle.normalize.allocation_paxos import WALLET
    code = {r["address"]: r for r in rows if r["chain_basis"] == "code-defined"}
    assert code[DEPOSIT_WALLET.lower()]["role"] == "subscription_deposit"
    assert code[WALLET.lower()]["role"] == "bridge_entrypoint"


def test_reporting_only_robinhood_and_plasma_are_watched_from_december():
    rows = export.build_rows(ROOT / "config")
    alms = {r["chain"]: r for r in rows if r["prime"] == "grove" and r["role"] == "alm_proxy"}
    assert alms["plasma"]["chain_id"] == "9745" and alms["plasma"]["start_date"] == "2026-12-01"
    assert alms["robinhood"]["address"] == "0x29626c2d8ca49a51e4deceec5499e52983c42bd5"
    venues = {r["venue_id"] for r in rows if r["prime"] == "grove" and r["venue_id"] in {"E39", "E45", "E46"}}
    assert venues == {"E39", "E45", "E46"}
    assert all(r["msc_enabled"] == "false" for r in rows if r["venue_id"] in venues and r["prime"] == "grove")


def test_capital_exception_counterparties_are_exported():
    rows = export.build_rows(ROOT / "config")
    found = {r["address"]: r for r in rows if r["role"] == "capital_exception_counterparty"}
    back = found["0x69e1447d669f326cf2aa68e2c48c3514bb87234d"]
    assert (back["prime"], back["chain"], back["venue_id"]) == ("grove", "ethereum", "E42")
    assert back["label"].startswith("Capital exception inflow:")
    assert back["start_date"] == back["end_date"] == "2026-12-03"
    assert back["msc_enabled"] == "false" and back["watch_alm"] == "false"
    # Venue-level columns agree with the venue's other rows (E42 is skip: true).
    assert back["skip_position"] == "true"
    assert found["0x3e23311f9ff660e3c3d87e4b7c207b3c3d7e04f0"]["label"].startswith(
        "Capital exception outflow:"
    )


def test_capital_exception_for_unknown_venue_fails(tmp_path):
    write_config(
        tmp_path,
        {"id": "V1", "label": "Venue", "chain": "ethereum", "token": {"address": "0x" + "11" * 20}},
    )
    entry = {"id": "x", "venue": "V9", "date": "2026-12-01", "amount": "1",
             "counterparty": "0x" + "33" * 20}
    (tmp_path / "capital_exceptions.yaml").write_text(
        yaml.safe_dump({"2026-12": {"test": [entry]}})
    )
    with pytest.raises(ValueError, match="Unknown capital-exception venue"):
        export.build_rows(tmp_path)
    entry["venue"] = "V1"
    (tmp_path / "capital_exceptions.yaml").write_text(
        yaml.safe_dump({"2026-12": {"test": [entry]}})
    )
    row = next(r for r in export.build_rows(tmp_path) if r["role"] == "capital_exception_counterparty")
    assert row["address"] == "0x" + "33" * 20 and row["chain_id"] == "1"
    assert row["label"].startswith("Capital exception outflow:")
    entry["direction"] = "inbound"
    (tmp_path / "capital_exceptions.yaml").write_text(
        yaml.safe_dump({"2026-12": {"test": [entry], "other": None}, "2027-01": None})
    )
    with pytest.raises(ValueError, match="Invalid capital-exception direction"):
        export.build_rows(tmp_path)
