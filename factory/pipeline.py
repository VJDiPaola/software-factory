"""The factory run.

Plan into dependency waves, build each wave in parallel, gate each unit, allow
exactly one repair per unit, assemble, run the integration gate, ask a human.

The ordering rule that matters: the deterministic gate runs before the reviewer,
and the reviewer's output is recorded next to the gate's rather than combined
with it. There is no arithmetic anywhere that lets a good review offset a gate
failure.
"""

from __future__ import annotations

import shutil
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from . import builder as builders
from .gate import GateResult, run_integration_gate, run_unit_gate
from .manifest import RunManifest, UnitRecord, new_run, record_gate
from .spec import Spec, WorkUnit

MAX_REPAIRS = 1  # bounded on purpose; see CASE-STUDY.md


def plan_waves(spec: Spec) -> list[list[WorkUnit]]:
    """Group units into waves where everything in a wave can run concurrently.

    A unit joins wave N when all of its dependencies landed in waves < N.
    """
    by_id = {u.id: u for u in spec.units}
    placed: dict[str, int] = {}
    waves: list[list[WorkUnit]] = []
    remaining = list(spec.units)

    while remaining:
        wave = [u for u in remaining if all(d in placed for d in u.depends_on)]
        if not wave:  # spec validation should have caught this
            raise RuntimeError(f"cannot schedule units: {[u.id for u in remaining]}")
        idx = len(waves)
        for u in wave:
            placed[u.id] = idx
        waves.append(wave)
        remaining = [u for u in remaining if u.id not in placed]
    return waves


@dataclass
class RunResult:
    manifest: RunManifest
    integration: GateResult | None
    workspace: Path


def run(spec: Spec, workspace: Path, *, mode: str = builders.SEEDED,
        clean: bool = True, max_workers: int = 4) -> RunResult:
    resolved = builders.resolve_mode(mode)

    if clean and workspace.exists():
        shutil.rmtree(workspace)
    workspace.mkdir(parents=True, exist_ok=True)

    manifest = new_run(spec.name, resolved)
    records: dict[str, UnitRecord] = {
        u.id: UnitRecord(unit_id=u.id, goal=u.goal, owns=list(u.owns))
        for u in spec.units
    }
    manifest.units = [records[u.id] for u in spec.units]

    for wave in plan_waves(spec):
        # Builders in a wave own disjoint files (enforced by spec validation),
        # so concurrent writes cannot collide.
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            outputs = list(pool.map(
                lambda u: (u, builders.build(u, workspace, attempt=1, mode=resolved)),
                wave,
            ))

        for unit, out in outputs:
            rec = records[unit.id]
            gate = run_unit_gate(unit, workspace, out.written)
            record_gate(rec, gate, stage="build", model=out.model,
                        duration_ms=out.duration_ms,
                        input_tokens=out.input_tokens,
                        output_tokens=out.output_tokens,
                        cost_usd=out.cost_usd)

            # One bounded repair, fed the gate's own machine-readable evidence.
            if not gate.release_eligible and MAX_REPAIRS:
                fixed = builders.build(
                    unit, workspace, attempt=2, mode=resolved,
                    failure_evidence=gate.failure_evidence(),
                )
                regate = run_unit_gate(unit, workspace, fixed.written)
                record_gate(rec, regate, stage="repair", model=fixed.model,
                            duration_ms=fixed.duration_ms,
                            input_tokens=fixed.input_tokens,
                            output_tokens=fixed.output_tokens,
                            cost_usd=fixed.cost_usd)

    integration = run_integration_gate(workspace)

    # Advisory review last, so it can never be mistaken for a gate input.
    for unit in spec.units:
        rec = records[unit.id]
        if rec.final_eligible:
            r = builders.review(unit, workspace, mode=resolved)
            rec.review_score = r.score
            rec.review_notes = r.notes

    from datetime import datetime, timezone
    manifest.finished_at = datetime.now(timezone.utc).isoformat()
    return RunResult(manifest=manifest, integration=integration, workspace=workspace)


def release(result: RunResult, *, decision: str, note: str | None = None,
            by: str = "human") -> bool:
    """Record the human release decision.

    Re-checks eligibility at release time rather than trusting the earlier
    result, because the workspace could have changed between the run and the
    decision. An approval on an ineligible run is recorded as rejected.
    """
    m = result.manifest
    integration_ok = result.integration is None or result.integration.release_eligible
    eligible = m.releasable and integration_ok

    if decision == "approve" and not eligible:
        m.release_decision = "rejected-ineligible"
        m.release_note = (
            "approval refused: run is not release-eligible at decision time"
        )
        m.released = False
        m.released_by = by
        return False

    m.release_decision = decision
    m.release_note = note
    m.released_by = by
    m.released = decision == "approve" and eligible
    return m.released
