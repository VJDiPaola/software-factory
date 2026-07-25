"""Gate behaviour.

The load-bearing assertion in this file is `test_review_cannot_clear_a_gate_failure`:
there must be no path by which model judgment authorizes a release.
"""

from __future__ import annotations

from factory.gate import (
    GateResult,
    Severity,
    check_forbidden_patterns,
    check_scope,
    check_syntax,
    run_unit_gate,
)
from factory.spec import WorkUnit

UNIT = WorkUnit(id="u", goal="g", owns=("pkg/mod.py",))


def _write(tmp_path, rel: str, body: str) -> str:
    p = tmp_path / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(body, encoding="utf-8")
    return rel


def test_scope_passes_when_inside_ownership():
    r = check_scope(UNIT, ["pkg/mod.py"])
    assert r.passed and r.severity is Severity.ERROR


def test_scope_fails_on_stray_write():
    r = check_scope(UNIT, ["pkg/mod.py", "pkg/other.py"])
    assert not r.passed
    assert r.pointer == "pkg/other.py"
    assert "outside its declared ownership" in r.summary


def test_syntax_error_is_reported_with_line(tmp_path):
    rel = _write(tmp_path, "pkg/mod.py", "def broken(:\n    pass\n")
    results = check_syntax(tmp_path, [rel])
    bad = [r for r in results if not r.passed]
    assert bad and bad[0].check_id == "syntax.parse"
    assert bad[0].pointer.startswith("pkg/mod.py:")


def test_missing_declared_file_is_an_error(tmp_path):
    results = check_syntax(tmp_path, ["pkg/never_written.py"])
    assert any(r.check_id == "syntax.missing" and not r.passed for r in results)


def test_bare_except_is_blocked(tmp_path):
    rel = _write(tmp_path, "pkg/mod.py", "try:\n    pass\nexcept:\n    pass\n")
    results = check_forbidden_patterns(tmp_path, [rel])
    assert any(r.check_id == "pattern.bare-except" and not r.passed for r in results)


def test_base_exception_is_blocked(tmp_path):
    """The planted defect in the demo. Swallows KeyboardInterrupt."""
    rel = _write(tmp_path, "pkg/mod.py",
                 "try:\n    pass\nexcept BaseException:\n    pass\n")
    results = check_forbidden_patterns(tmp_path, [rel])
    hit = [r for r in results if r.check_id == "pattern.base-exception"]
    assert hit and not hit[0].passed
    assert "KeyboardInterrupt" in hit[0].summary


def test_catching_plain_exception_is_allowed(tmp_path):
    rel = _write(tmp_path, "pkg/mod.py",
                 "try:\n    pass\nexcept Exception:\n    pass\n")
    results = check_forbidden_patterns(tmp_path, [rel])
    assert all(r.passed for r in results)


def test_dynamic_exec_is_blocked(tmp_path):
    rel = _write(tmp_path, "pkg/mod.py", "x = eval('1+1')\n")
    results = check_forbidden_patterns(tmp_path, [rel])
    assert any(r.check_id == "pattern.dynamic-exec" and not r.passed for r in results)


def test_unit_gate_runs_every_check_not_just_the_first(tmp_path):
    """One repair pass should see the complete failure set."""
    _write(tmp_path, "pkg/mod.py", "try:\n    pass\nexcept BaseException:\n    pass\n")
    g = run_unit_gate(UNIT, tmp_path, ["pkg/mod.py", "pkg/stray.py"])
    ids = {c.check_id for c in g.errors}
    assert "scope.ownership" in ids
    assert "pattern.base-exception" in ids


def test_failure_evidence_is_machine_readable(tmp_path):
    import json
    _write(tmp_path, "pkg/mod.py", "try:\n    pass\nexcept BaseException:\n    pass\n")
    g = run_unit_gate(UNIT, tmp_path, ["pkg/mod.py"])
    payload = json.loads(g.failure_evidence())
    assert isinstance(payload, list) and payload
    assert {"check_id", "summary", "pointer", "evidence"} <= set(payload[0])


def test_review_cannot_clear_a_gate_failure():
    """There is no override. Release eligibility reads errors and nothing else."""
    g = GateResult(unit_id="u")
    g.checks.append(check_scope(UNIT, ["pkg/mod.py", "pkg/stray.py"]))
    assert not g.release_eligible
    assert g.status == "blocked"
    # A GateResult exposes no setter, no score, and no advisory input.
    assert not hasattr(g, "override")
    assert not hasattr(g, "review_score")


def test_warnings_produce_amber_not_blocked():
    from factory.gate import CheckResult
    g = GateResult(unit_id="u")
    g.checks.append(CheckResult("x.warn", Severity.WARNING, passed=False, summary="s"))
    assert g.release_eligible
    assert g.status == "amber"


def test_skipped_checks_do_not_block():
    from factory.gate import CheckResult
    g = GateResult(unit_id="u")
    g.checks.append(CheckResult("t", Severity.ERROR, passed=False, summary="s",
                                skipped=True, skip_reason="not installed"))
    assert g.release_eligible
    assert g.status == "green"
