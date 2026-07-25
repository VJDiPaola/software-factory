"""Builders and the advisory reviewer.

Two modes. `seeded` replays recorded output and calls nothing, which is the
default and costs $0. `live` calls a model and requires two separate opt-ins, so
a stray API key in the environment can never cause spend on its own.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from pathlib import Path

from .seeded import specimen_for
from .spec import WorkUnit

SEEDED = "seeded"
LIVE = "live"


class LiveModeError(RuntimeError):
    """Raised when live mode is requested but not fully enabled."""


@dataclass
class BuildOutput:
    written: list[str] = field(default_factory=list)
    model: str = "seeded"
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    duration_ms: int = 0


def resolve_mode(requested: str) -> str:
    """Decide the real mode, and say so honestly.

    Live generation requires BOTH an API key and an explicit FACTORY_LIVE=1.
    A key alone is never sufficient. This mirrors the cost boundary that makes
    the whole thing safe to hand to a stranger.
    """
    if requested != LIVE:
        return SEEDED
    has_key = bool(os.environ.get("OPENAI_API_KEY") or os.environ.get("ANTHROPIC_API_KEY"))
    enabled = os.environ.get("FACTORY_LIVE") == "1"
    if not has_key:
        raise LiveModeError(
            "live mode needs OPENAI_API_KEY or ANTHROPIC_API_KEY in the environment"
        )
    if not enabled:
        raise LiveModeError(
            "live mode needs FACTORY_LIVE=1. A key alone never triggers spend."
        )
    return LIVE


def _write(workspace: Path, files: dict[str, str]) -> list[str]:
    written: list[str] = []
    for rel, content in files.items():
        target = workspace / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8", newline="\n")
        written.append(rel)
    return sorted(written)


def build(unit: WorkUnit, workspace: Path, *, attempt: int = 1,
          mode: str = SEEDED, failure_evidence: str | None = None) -> BuildOutput:
    """Produce the files for one work unit.

    `failure_evidence` is the gate's machine-readable output from the previous
    attempt. On a repair it is passed through verbatim rather than summarized.
    """
    started = time.perf_counter()
    if mode == SEEDED:
        files = specimen_for(unit.id, attempt)
        written = _write(workspace, files)
        return BuildOutput(
            written=written,
            model=f"seeded:{unit.id}@{attempt}",
            duration_ms=int((time.perf_counter() - started) * 1000),
        )
    return _build_live(unit, workspace, attempt, failure_evidence, started)


def _build_live(unit: WorkUnit, workspace: Path, attempt: int,
                failure_evidence: str | None, started: float) -> BuildOutput:
    """Live generation.

    Intentionally unimplemented in this repository. The seeded path exercises
    every downstream stage (gate, repair, review, yield, release) identically,
    so the demo is complete without a provider dependency. Wiring a provider in
    means returning `{path: content}` from here and nothing else changes.
    """
    raise LiveModeError(
        "live builder is not wired up in this repository. The seeded path "
        "exercises every downstream stage. To add a provider, return a "
        "{path: content} mapping from _build_live and write it with _write()."
    )


# --- advisory reviewer -------------------------------------------------------

@dataclass
class Review:
    """Model judgment about quality. Advisory, never authoritative.

    The reviewer can turn a green run amber. It cannot turn a blocked unit into
    a releasable one, and `apply_review` has no code path that would let it.
    """

    score: float          # 0.0 - 1.0
    notes: str
    model: str = "seeded"


def review(unit: WorkUnit, workspace: Path, *, mode: str = SEEDED) -> Review:
    if mode == SEEDED:
        return Review(
            score=0.82,
            notes=(
                "Reasonable decomposition and clear naming. Jitter defaults differ "
                "between compute_delay (True) and retry (False), which is defensible "
                "but worth a docstring note."
            ),
            model=f"seeded:review:{unit.id}",
        )
    raise LiveModeError("live reviewer is not wired up in this repository")
