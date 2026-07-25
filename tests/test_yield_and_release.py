"""Yield accounting and the release decision.

First-pass yield is the number a factory is most tempted to inflate, so these
tests pin the unflattering definition: repaired and human-edited units do not
count, no matter how good the final artifact is.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from factory.manifest import Attempt, RunManifest, UnitRecord, new_run
from factory.pipeline import plan_waves, release, run
from factory.spec import load_spec

SPEC = Path(__file__).resolve().parents[1] / "specs" / "retry-helper.yaml"


def _rec(uid: str, *attempts: tuple[str, bool], human_edited: bool = False):
    r = UnitRecord(unit_id=uid, goal="g", owns=[f"{uid}.py"], human_edited=human_edited)
    for i, (stage, eligible) in enumerate(attempts, start=1):
        r.attempts.append(Attempt(number=i, stage=stage, model="seeded",
                                  gate_status="green" if eligible else "blocked",
                                  release_eligible=eligible))
    return r


def test_clean_first_attempt_counts_as_first_pass():
    assert _rec("a", ("build", True)).first_pass is True


def test_repaired_unit_does_not_count_as_first_pass():
    r = _rec("a", ("build", False), ("repair", True))
    assert r.final_eligible is True
    assert r.first_pass is False
    assert r.repaired is True


def test_human_edited_unit_does_not_count_as_first_pass():
    r = _rec("a", ("build", True), human_edited=True)
    assert r.final_eligible is True
    assert r.first_pass is False


def test_yield_math():
    m = RunManifest(run_id="r", spec_name="s", started_at="t", mode="seeded")
    m.units = [
        _rec("a", ("build", True)),
        _rec("b", ("build", False), ("repair", True)),
        _rec("c", ("build", True)),
    ]
    assert m.first_pass_yield == pytest.approx(2 / 3)
    assert m.final_yield == pytest.approx(1.0)
    assert m.repair_rate == pytest.approx(1 / 3)
    assert m.releasable is True


def test_one_permanently_blocked_unit_blocks_the_run():
    m = RunManifest(run_id="r", spec_name="s", started_at="t", mode="seeded")
    m.units = [_rec("a", ("build", True)),
               _rec("b", ("build", False), ("repair", False))]
    assert m.releasable is False
    assert m.final_yield == pytest.approx(0.5)


def test_empty_run_is_not_releasable():
    assert new_run("s", "seeded").releasable is False


# --- planning ---------------------------------------------------------------

def test_waves_respect_dependencies():
    spec = load_spec(SPEC)
    waves = plan_waves(spec)
    seen: set[str] = set()
    for wave in waves:
        for u in wave:
            assert set(u.depends_on) <= seen, f"{u.id} scheduled before its deps"
        seen |= {u.id for u in wave}
    assert sum(len(w) for w in waves) == len(spec.units)


# --- end to end -------------------------------------------------------------

def test_seeded_run_reproduces_the_documented_yield(tmp_path):
    """The demo's headline numbers, asserted so they cannot drift silently."""
    spec = load_spec(SPEC)
    result = run(spec, tmp_path / "ws", mode="seeded")
    m = result.manifest

    assert m.total_units == 3
    assert m.first_pass_yield == pytest.approx(2 / 3)
    assert m.final_yield == pytest.approx(1.0)
    assert m.total_cost_usd == 0.0

    blocked_then_fixed = next(u for u in m.units if u.unit_id == "retry-decorator")
    assert blocked_then_fixed.repaired is True
    assert blocked_then_fixed.first_pass is False
    assert "pattern.base-exception" in blocked_then_fixed.attempts[0].error_check_ids
    assert blocked_then_fixed.attempts[-1].release_eligible is True


def test_repair_is_bounded_to_one_attempt(tmp_path):
    spec = load_spec(SPEC)
    m = run(spec, tmp_path / "ws", mode="seeded").manifest
    for u in m.units:
        assert len(u.attempts) <= 2, f"{u.unit_id} exceeded one repair"
        assert sum(1 for a in u.attempts if a.stage == "repair") <= 1


def test_approval_is_refused_when_run_is_ineligible(tmp_path):
    """A human cannot approve past a gate failure."""
    spec = load_spec(SPEC)
    result = run(spec, tmp_path / "ws", mode="seeded")
    # Force ineligibility the way a real re-check would discover it.
    result.manifest.units[0].attempts[-1].release_eligible = False

    released = release(result, decision="approve", note="ship it")
    assert released is False
    assert result.manifest.released is False
    assert result.manifest.release_decision == "rejected-ineligible"


def test_approval_succeeds_on_a_clean_run(tmp_path):
    spec = load_spec(SPEC)
    result = run(spec, tmp_path / "ws", mode="seeded")
    if not result.integration.release_eligible:
        pytest.skip("integration gate skipped in this environment")
    assert release(result, decision="approve", note="looks good") is True
    assert result.manifest.released is True
    assert result.manifest.released_by == "human"


def test_manifest_round_trips_to_json(tmp_path):
    import json
    spec = load_spec(SPEC)
    result = run(spec, tmp_path / "ws", mode="seeded")
    p = result.manifest.write(tmp_path / "m.json")
    data = json.loads(p.read_text(encoding="utf-8"))
    assert data["metrics"]["total_units"] == 3
    assert data["metrics"]["first_pass_yield"] == pytest.approx(0.6667, abs=1e-4)
    assert data["mode"] == "seeded"


# --- cost boundary ----------------------------------------------------------

def test_live_mode_needs_both_key_and_explicit_flag(monkeypatch):
    """A stray API key must never be sufficient to cause spend."""
    from factory.builder import LiveModeError, resolve_mode

    monkeypatch.delenv("FACTORY_LIVE", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    with pytest.raises(LiveModeError, match="FACTORY_LIVE=1"):
        resolve_mode("live")

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("FACTORY_LIVE", "1")
    with pytest.raises(LiveModeError, match="API_KEY"):
        resolve_mode("live")


def test_seeded_mode_ignores_environment(monkeypatch):
    from factory.builder import resolve_mode
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setenv("FACTORY_LIVE", "1")
    assert resolve_mode("seeded") == "seeded"
