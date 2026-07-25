"""The deterministic gate.

Nothing here calls a model. Every check is mechanical, every failure carries a
stable id and a pointer to the thing that failed, and any error-severity failure
makes the unit ineligible for release.

That last rule is the whole point. A reviewer model can add an advisory opinion
(see `reviewer.py`) but it cannot clear a gate failure, and a passing gate plus a
negative review is amber rather than blocked. Model judgment is allowed to slow
a release down and never allowed to authorize one.
"""

from __future__ import annotations

import ast
import json
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path

from .spec import WorkUnit


class Severity(str, Enum):
    ERROR = "error"      # blocks release
    WARNING = "warning"  # advisory, surfaces as amber
    INFO = "info"


@dataclass
class CheckResult:
    check_id: str
    severity: Severity
    passed: bool
    summary: str
    pointer: str | None = None   # file:line or file path
    evidence: str | None = None  # machine-readable detail fed to the repair step
    skipped: bool = False
    skip_reason: str | None = None

    def to_dict(self) -> dict:
        d = asdict(self)
        d["severity"] = self.severity.value
        return d


@dataclass
class GateResult:
    unit_id: str
    checks: list[CheckResult] = field(default_factory=list)

    @property
    def errors(self) -> list[CheckResult]:
        return [c for c in self.checks
                if c.severity is Severity.ERROR and not c.passed and not c.skipped]

    @property
    def warnings(self) -> list[CheckResult]:
        return [c for c in self.checks
                if c.severity is Severity.WARNING and not c.passed and not c.skipped]

    @property
    def release_eligible(self) -> bool:
        """A single error-severity failure blocks release. No override exists."""
        return not self.errors

    @property
    def status(self) -> str:
        if self.errors:
            return "blocked"
        if self.warnings:
            return "amber"
        return "green"

    def failure_evidence(self) -> str:
        """Machine-readable failure summary handed to the repair step.

        The repairer sees exactly what the gate saw. It never gets a natural
        language paraphrase, because a paraphrase is where the detail that
        would have fixed the bug goes to die.
        """
        payload = [
            {
                "check_id": c.check_id,
                "summary": c.summary,
                "pointer": c.pointer,
                "evidence": c.evidence,
            }
            for c in self.errors
        ]
        return json.dumps(payload, indent=2)

    def to_dict(self) -> dict:
        return {
            "unit_id": self.unit_id,
            "status": self.status,
            "release_eligible": self.release_eligible,
            "checks": [c.to_dict() for c in self.checks],
        }


# --- individual checks -------------------------------------------------------

# Patterns that are always wrong in generated code. Kept deliberately short;
# a long list of style opinions belongs in a linter, not in a release gate.
_FORBIDDEN_CALLS = {"eval", "exec", "compile"}


def check_scope(unit: WorkUnit, written: list[str]) -> CheckResult:
    """Did the builder write only the files it declared it owns?

    This runs before anything reads the code, because a unit that wrote outside
    its lane has already broken the parallelism contract even if every line is
    perfect.
    """
    owned = set(unit.owns)
    stray = sorted(set(written) - owned)
    if stray:
        return CheckResult(
            check_id="scope.ownership",
            severity=Severity.ERROR,
            passed=False,
            summary=f"unit wrote {len(stray)} file(s) outside its declared ownership",
            pointer=stray[0],
            evidence=json.dumps({"owns": sorted(owned), "stray": stray}),
        )
    return CheckResult(
        check_id="scope.ownership",
        severity=Severity.ERROR,
        passed=True,
        summary=f"all {len(written)} written file(s) within declared ownership",
    )


def check_syntax(workspace: Path, written: list[str]) -> list[CheckResult]:
    results: list[CheckResult] = []
    for rel in written:
        if not rel.endswith(".py"):
            continue
        f = workspace / rel
        if not f.exists():
            results.append(CheckResult(
                check_id="syntax.missing",
                severity=Severity.ERROR,
                passed=False,
                summary=f"declared file was never written: {rel}",
                pointer=rel,
            ))
            continue
        try:
            ast.parse(f.read_text(encoding="utf-8"), filename=str(f))
        except SyntaxError as e:
            results.append(CheckResult(
                check_id="syntax.parse",
                severity=Severity.ERROR,
                passed=False,
                summary=f"{rel} does not parse: {e.msg}",
                pointer=f"{rel}:{e.lineno or 0}",
                evidence=json.dumps({"msg": e.msg, "line": e.lineno, "offset": e.offset}),
            ))
    if not results:
        return [CheckResult(
            check_id="syntax.parse",
            severity=Severity.ERROR,
            passed=True,
            summary="all written Python files parse",
        )]
    return results


def check_forbidden_patterns(workspace: Path, written: list[str]) -> list[CheckResult]:
    """AST-based scan for constructs that must never ship.

    Bare `except:` and `except BaseException:` are in here because they swallow
    KeyboardInterrupt and SystemExit, which turns a retry helper into something
    you cannot ctrl-C out of. That is exactly the class of bug that reads fine
    and behaves badly.
    """
    results: list[CheckResult] = []
    for rel in written:
        if not rel.endswith(".py"):
            continue
        f = workspace / rel
        if not f.exists():
            continue
        try:
            tree = ast.parse(f.read_text(encoding="utf-8"), filename=str(f))
        except SyntaxError:
            continue  # already reported by check_syntax

        for node in ast.walk(tree):
            if isinstance(node, ast.ExceptHandler):
                if node.type is None:
                    results.append(CheckResult(
                        check_id="pattern.bare-except",
                        severity=Severity.ERROR,
                        passed=False,
                        summary=f"bare `except:` swallows KeyboardInterrupt and SystemExit",
                        pointer=f"{rel}:{node.lineno}",
                        evidence=json.dumps({
                            "file": rel, "line": node.lineno,
                            "fix": "catch Exception, or the specific exception type",
                        }),
                    ))
                elif isinstance(node.type, ast.Name) and node.type.id == "BaseException":
                    results.append(CheckResult(
                        check_id="pattern.base-exception",
                        severity=Severity.ERROR,
                        passed=False,
                        summary="`except BaseException` swallows KeyboardInterrupt and SystemExit",
                        pointer=f"{rel}:{node.lineno}",
                        evidence=json.dumps({
                            "file": rel, "line": node.lineno,
                            "fix": "catch Exception, or the specific exception type",
                        }),
                    ))
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                if node.func.id in _FORBIDDEN_CALLS:
                    results.append(CheckResult(
                        check_id="pattern.dynamic-exec",
                        severity=Severity.ERROR,
                        passed=False,
                        summary=f"call to {node.func.id}() is not allowed in generated code",
                        pointer=f"{rel}:{node.lineno}",
                        evidence=json.dumps({"file": rel, "line": node.lineno,
                                             "call": node.func.id}),
                    ))
    if not results:
        return [CheckResult(
            check_id="pattern.scan",
            severity=Severity.ERROR,
            passed=True,
            summary="no forbidden patterns found",
        )]
    return results


def check_tests(workspace: Path) -> CheckResult:
    """Run pytest inside the workspace.

    Skipped rather than failed when pytest is unavailable, so a cold clone can
    still exercise the rest of the gate. The manifest records the skip, because
    a gate that silently downgrades itself is worse than one that fails.
    """
    if shutil.which("pytest") is None and not _module_available("pytest"):
        return CheckResult(
            check_id="tests.pytest",
            severity=Severity.ERROR,
            passed=False,
            skipped=True,
            skip_reason="pytest not installed",
            summary="test execution skipped",
        )
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "--no-header", "-p", "no:cacheprovider"],
        cwd=workspace, capture_output=True, text=True, timeout=300,
    )
    if proc.returncode == 0:
        return CheckResult(
            check_id="tests.pytest",
            severity=Severity.ERROR,
            passed=True,
            summary=_pytest_summary(proc.stdout),
        )
    return CheckResult(
        check_id="tests.pytest",
        severity=Severity.ERROR,
        passed=False,
        summary=_pytest_summary(proc.stdout) or "pytest failed",
        evidence=(proc.stdout or "")[-4000:] + (proc.stderr or "")[-1000:],
    )


def check_lint(workspace: Path) -> CheckResult:
    """Ruff if present. Advisory only: style should not block a release."""
    if shutil.which("ruff") is None:
        return CheckResult(
            check_id="lint.ruff",
            severity=Severity.WARNING,
            passed=False,
            skipped=True,
            skip_reason="ruff not installed",
            summary="lint skipped",
        )
    proc = subprocess.run(["ruff", "check", "."], cwd=workspace,
                          capture_output=True, text=True, timeout=120)
    return CheckResult(
        check_id="lint.ruff",
        severity=Severity.WARNING,
        passed=proc.returncode == 0,
        summary="ruff clean" if proc.returncode == 0 else "ruff reported findings",
        evidence=None if proc.returncode == 0 else (proc.stdout or "")[-2000:],
    )


def _module_available(name: str) -> bool:
    import importlib.util
    return importlib.util.find_spec(name) is not None


def _pytest_summary(stdout: str) -> str:
    for line in reversed((stdout or "").splitlines()):
        s = line.strip().strip("=").strip()
        if s and ("passed" in s or "failed" in s or "error" in s):
            return s
    return ""


# --- orchestration -----------------------------------------------------------

def run_unit_gate(unit: WorkUnit, workspace: Path, written: list[str]) -> GateResult:
    """Checks that can be attributed to exactly one unit.

    Split from the integration gate on purpose. Running the whole test suite
    per unit would fail every unit whenever any one of them is broken, which
    would make first-pass yield a measure of the worst unit in the run rather
    than a per-unit fact. These three checks only ever read files the unit
    itself wrote, so a failure here is unambiguously that unit's fault.

    All checks run even after the first failure, so one repair pass sees the
    complete failure set instead of peeling them off one at a time.
    """
    result = GateResult(unit_id=unit.id)
    result.checks.append(check_scope(unit, written))
    result.checks.extend(check_syntax(workspace, written))
    result.checks.extend(check_forbidden_patterns(workspace, written))
    return result


def run_integration_gate(workspace: Path) -> GateResult:
    """Checks that only mean anything once every unit is assembled.

    Attributed to the run, not to a unit. A failure here blocks the release
    without changing any unit's first-pass status, because at this point the
    fault could belong to any unit or to the seam between them.
    """
    result = GateResult(unit_id="__integration__")
    result.checks.append(check_tests(workspace))
    result.checks.append(check_lint(workspace))
    return result
