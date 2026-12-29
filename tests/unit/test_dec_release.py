"""December replays must preserve intervening corrections."""

import pytest

from scripts import dec_release, dec_spark


def test_replay_checks_all_views_of_target_prime(monkeypatch):
    st = dec_release.st
    root = st.approved.ROOT
    entries = [
        (dict(m), (root / "statements" / f"{m['revision']}.json").read_bytes())
        for m in st.approved.release_manifest(root, dec_spark.PREDECESSOR)["statements"]
    ]
    monkeypatch.setattr(st, "retained_statements", lambda *_: entries)
    writes = []
    monkeypatch.setattr(st, "write_release", lambda _, updated, *args: writes.append(updated))

    def replay():
        dec_release.stage_prime("spark", dec_spark.BASE, dec_spark.amend, "main",
                                replay_from=dec_spark.PREDECESSOR)

    other = next(m for m, _ in entries if m["prime"] == "grove")
    other["revision"] = "a" * 64
    replay()
    assert any(m == other for m, _ in writes[0])
    entries[:] = writes[0]
    replay()  # Identical output is safe and requires no new release.
    assert len(writes) == 1

    changed = next(m for m, _ in entries if m["prime"] == "spark" and m["view"] == "income")
    changed["revision"] = "b" * 64
    with pytest.raises(ValueError, match="Recheck changed spark"):
        replay()
    assert len(writes) == 1
