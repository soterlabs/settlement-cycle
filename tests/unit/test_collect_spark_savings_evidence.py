"""The Savings evidence collector rebuilds the committed August fixtures."""

import gzip
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


collector = _load("collect_spark_savings_evidence")


def _read(name):
    raw = (ROOT / "tests/fixtures" / name).read_bytes()
    return json.loads(gzip.decompress(raw) if name.endswith(".gz") else raw)


FIXTURES = {key: _read(name) for key, name in collector.FILES.items()}


def _matches(row, selection):
    if row["address"] not in selection["address"]:
        return False
    for i, wanted in enumerate(selection.get("topics", [])):
        if wanted and row[f"topic{i}"] not in wanted:
            return False
    return True


def _fake_chain():
    """Every logged row of the fixtures plus noise the selections must reject."""
    rows = {}
    for group in FIXTURES["liability"] + FIXTURES["rates"]:
        for r in group["rows"]:
            rows.setdefault(group["chain"], []).append(r)
    for group in FIXTURES["funding"]:
        rows.setdefault(group["chain"], []).extend(group["rows"])
    stranger = "0x" + "0" * 24 + "1" * 40
    transfer = next(r for r in FIXTURES["funding"][0]["rows"] if r["topic0"] == collector.TRANSFER)
    rows["ethereum"] += [
        # vault -> stranger and ALM -> stranger transfers of a vault's token
        {**transfer, "log_index": 99_990, "topic2": stranger},
        {**transfer, "log_index": 99_991, "topic1": transfer["topic2"], "topic2": stranger},
        # an ALM <-> vault transfer of an unrelated token
        {**transfer, "log_index": 99_992, "address": "0x" + "2" * 40},
    ]
    return rows


def test_build_reproduces_committed_fixtures_from_raw_logs():
    chain_rows = _fake_chain()
    specs = [{k: g[k] for k in ("venue", "chain", "vault", "underlying", "decimals", "alm")}
             for g in FIXTURES["liability"]]
    pins = {g["chain"]: g["pin"] for g in FIXTURES["liability"]}
    states = {g["venue"]: g["state"] for g in FIXTURES["liability"]}
    calls = []

    def logs(chain, selections, to_block):
        calls.append((chain, to_block))
        seen = {}
        for r in chain_rows[chain]:
            if r["block_number"] <= to_block and any(_matches(r, s) for s in selections):
                seen[(r["block_number"], r["log_index"])] = r
        return list(seen.values())

    built = collector.build(specs, pins, logs=logs, state=lambda spec, pin: states[spec["venue"]])
    assert built == FIXTURES
    assert all(to_block == pins[chain] for chain, to_block in calls)


def test_a_log_past_the_pin_is_rejected():
    import pytest

    specs = [{k: g[k] for k in ("venue", "chain", "vault", "underlying", "decimals", "alm")}
             for g in FIXTURES["liability"][:1]]
    pin = FIXTURES["liability"][0]["pin"]
    late = {**FIXTURES["liability"][0]["rows"][-1], "block_number": pin + 1}
    with pytest.raises(ValueError, match="past the pin"):
        collector.build(specs, {"ethereum": pin}, logs=lambda *a: [late], state=lambda *a: {})


def test_specs_come_from_the_spark_config():
    from settle.domain.config import load_prime_by_id

    specs = collector.vaults(load_prime_by_id("spark"))
    committed = [{k: g[k] for k in ("venue", "chain", "vault", "underlying", "decimals", "alm")}
                 for g in FIXTURES["liability"]]
    assert specs == committed


def test_written_files_are_byte_identical_to_the_fixtures(tmp_path):
    collector.write(FIXTURES, tmp_path)
    for name in collector.FILES.values():
        assert (tmp_path / name).read_bytes() == (ROOT / "tests/fixtures" / name).read_bytes()


def test_non_final_pins_are_refused():
    checked = []

    def final(chain, block):
        checked.append((chain, block))
        if chain == "avalanche_c":
            raise RuntimeError("not finalized")

    import pytest

    with pytest.raises(RuntimeError, match="not finalized"):
        collector.require_final({"ethereum": 1, "avalanche_c": 2}, {"ethereum", "avalanche_c"}, final=final)
    assert checked == [("avalanche_c", 2)]
    checked.clear()
    collector.require_final({"ethereum": 1}, {"ethereum"}, final=final)
    assert checked == [("ethereum", 1)]
