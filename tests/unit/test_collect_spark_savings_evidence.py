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
    noise = dict(FIXTURES["funding"][0]["rows"][-1])
    # A vault-to-stranger transfer of the same token, and a later in-range log.
    noise.update(log_index=99_999, topic2="0x" + "0" * 24 + "1" * 40)
    rows["ethereum"].append(noise)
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


def test_specs_come_from_the_spark_config():
    from settle.domain.config import load_prime_by_id

    specs = collector.vaults(load_prime_by_id("spark"))
    committed = [{k: g[k] for k in ("venue", "chain", "vault", "underlying", "decimals", "alm")}
                 for g in FIXTURES["liability"]]
    assert specs == committed


def test_written_files_round_trip_deterministically(tmp_path):
    collector.write(FIXTURES, tmp_path / "a")
    collector.write(FIXTURES, tmp_path / "b")
    for name in collector.FILES.values():
        assert (tmp_path / "a" / name).read_bytes() == (tmp_path / "b" / name).read_bytes()
        raw = (tmp_path / "a" / name).read_bytes()
        assert json.loads(gzip.decompress(raw) if name.endswith(".gz") else raw) == _read(name)
