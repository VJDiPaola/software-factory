"""Run manifest and yield metrics.

The manifest is the artifact that makes a run auditable after the fact: which
model ran each stage, what it cost, what the gate said, and how much of the
output was good on the first try.

First-pass yield is the number that matters and the number that is easiest to
inflate. The definition here is deliberately unflattering: a unit counts toward
first-pass yield only if it passed the gate on attempt 1 with no repair and no
human edit. A factory that repairs everything and reports 100% is measuring its
repair loop, not its output quality.
"""

from __future__ import annotations

import json
import platform
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .gate import GateResult


@dataclass
class Attempt:
    """One pass at building a unit. Attempt 1 is the builder; 2 is the repair."""

    number: int
    stage: str            # "build" | "repair"
    model: str            # "seeded:<specimen>" when no model was called
    gate_status: str      # green | amber | blocked
    release_eligible: bool
    error_check_ids: list[str] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    duration_ms: int = 0


@dataclass
class UnitRecord:
    unit_id: str
    goal: str
    owns: list[str]
    attempts: list[Attempt] = field(default_factory=list)
    human_edited: bool = False
    review_score: float | None = None   # advisory only
    review_notes: str | None = None

    @property
    def final_eligible(self) -> bool:
        return bool(self.attempts) and self.attempts[-1].release_eligible

    @property
    def first_pass(self) -> bool:
        """Passed the gate on attempt 1, unrepaired and untouched by a human."""
        if self.human_edited or len(self.attempts) != 1:
            return False
        return self.attempts[0].release_eligible

    @property
    def repaired(self) -> bool:
        return any(a.stage == "repair" for a in self.attempts)


@dataclass
class RunManifest:
    run_id: str
    spec_name: str
    started_at: str
    mode: str                         # "seeded" | "live"
    units: list[UnitRecord] = field(default_factory=list)
    finished_at: str | None = None
    released: bool = False
    release_decision: str | None = None   # approve | reject | pending
    release_note: str | None = None
    released_by: str | None = None

    # --- metrics ---

    @property
    def total_units(self) -> int:
        return len(self.units)

    @property
    def first_pass_yield(self) -> float:
        """Fraction of units good on the first attempt. Repairs do not count."""
        if not self.units:
            return 0.0
        return sum(1 for u in self.units if u.first_pass) / len(self.units)

    @property
    def final_yield(self) -> float:
        """Fraction eligible after the bounded repair. Always >= first_pass_yield."""
        if not self.units:
            return 0.0
        return sum(1 for u in self.units if u.final_eligible) / len(self.units)

    @property
    def repair_rate(self) -> float:
        if not self.units:
            return 0.0
        return sum(1 for u in self.units if u.repaired) / len(self.units)

    @property
    def total_cost_usd(self) -> float:
        return round(sum(a.cost_usd for u in self.units for a in u.attempts), 6)

    @property
    def total_tokens(self) -> tuple[int, int]:
        i = sum(a.input_tokens for u in self.units for a in u.attempts)
        o = sum(a.output_tokens for u in self.units for a in u.attempts)
        return i, o

    @property
    def releasable(self) -> bool:
        """Every unit must be gate-eligible. One blocked unit blocks the run."""
        return bool(self.units) and all(u.final_eligible for u in self.units)

    def to_dict(self) -> dict:
        i, o = self.total_tokens
        return {
            "run_id": self.run_id,
            "spec_name": self.spec_name,
            "mode": self.mode,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "environment": {
                "python": sys.version.split()[0],
                "platform": platform.system(),
            },
            "metrics": {
                "total_units": self.total_units,
                "first_pass_yield": round(self.first_pass_yield, 4),
                "final_yield": round(self.final_yield, 4),
                "repair_rate": round(self.repair_rate, 4),
                "input_tokens": i,
                "output_tokens": o,
                "cost_usd": self.total_cost_usd,
            },
            "release": {
                "releasable": self.releasable,
                "released": self.released,
                "decision": self.release_decision,
                "note": self.release_note,
                "by": self.released_by,
            },
            "units": [
                {
                    **{k: v for k, v in asdict(u).items() if k != "attempts"},
                    "first_pass": u.first_pass,
                    "repaired": u.repaired,
                    "final_eligible": u.final_eligible,
                    "attempts": [asdict(a) for a in u.attempts],
                }
                for u in self.units
            ],
        }

    def write(self, path: str | Path) -> Path:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(self.to_dict(), indent=2) + "\n", encoding="utf-8")
        return p


def new_run(spec_name: str, mode: str) -> RunManifest:
    now = datetime.now(timezone.utc)
    return RunManifest(
        run_id=now.strftime("%Y%m%dT%H%M%SZ"),
        spec_name=spec_name,
        started_at=now.isoformat(),
        mode=mode,
    )


def record_gate(record: UnitRecord, gate: GateResult, *, stage: str, model: str,
                duration_ms: int = 0, input_tokens: int = 0,
                output_tokens: int = 0, cost_usd: float = 0.0) -> Attempt:
    attempt = Attempt(
        number=len(record.attempts) + 1,
        stage=stage,
        model=model,
        gate_status=gate.status,
        release_eligible=gate.release_eligible,
        error_check_ids=[c.check_id for c in gate.errors],
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cost_usd=cost_usd,
        duration_ms=duration_ms,
    )
    record.attempts.append(attempt)
    return attempt
