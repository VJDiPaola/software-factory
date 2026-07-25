"""Spec and work-unit models.

A spec describes a change to make. The planner turns it into work units, each
owning a disjoint set of files. File ownership is the contract that makes
parallel builders safe: a unit that writes outside its `owns` list has violated
the plan, and the gate treats that as a hard failure regardless of whether the
code is any good.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

import yaml


class SpecError(ValueError):
    """Raised when a spec is malformed. Fail loudly at parse time."""


def _is_unsafe_path(p: str) -> bool:
    """Reject anything that could escape the workspace.

    Deliberately not `Path(p).is_absolute()`. On Windows that returns False for
    a POSIX-absolute path like `/etc/passwd`, so a spec that would be rejected
    on Linux would sail through on Windows. Checked against both flavours plus
    a literal-separator scan, because the workspace boundary has to hold the
    same way on every platform.
    """
    if not p or p.strip() != p:
        return True
    if p.startswith("/") or p.startswith("\\"):
        return True
    if PureWindowsPath(p).is_absolute() or PurePosixPath(p).is_absolute():
        return True
    if PureWindowsPath(p).drive:
        return True
    parts = set(PurePosixPath(p).parts) | set(PureWindowsPath(p).parts)
    return ".." in parts


@dataclass(frozen=True)
class Acceptance:
    """One checkable statement about the finished work."""

    id: str
    description: str
    # Optional pytest node id proving this acceptance criterion.
    proven_by: str | None = None


@dataclass(frozen=True)
class WorkUnit:
    """A single builder's assignment.

    `owns` is exhaustive. The gate rejects any file written outside it, which is
    what keeps concurrent builders from overwriting each other.
    """

    id: str
    goal: str
    owns: tuple[str, ...]
    depends_on: tuple[str, ...] = ()
    acceptance: tuple[Acceptance, ...] = ()

    def __post_init__(self) -> None:
        if not self.owns:
            raise SpecError(f"work unit {self.id!r} owns no files")
        for p in self.owns:
            if _is_unsafe_path(p):
                raise SpecError(f"work unit {self.id!r} owns unsafe path {p!r}")


@dataclass(frozen=True)
class Spec:
    name: str
    goal: str
    language: str
    units: tuple[WorkUnit, ...] = field(default_factory=tuple)

    @property
    def unit_ids(self) -> set[str]:
        return {u.id for u in self.units}


_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")


def _require(d: dict[str, Any], key: str, where: str) -> Any:
    if key not in d:
        raise SpecError(f"{where}: missing required key {key!r}")
    return d[key]


def load_spec(path: str | Path) -> Spec:
    """Parse and validate a spec file.

    Validation is strict on purpose. A spec that reaches the builders with
    overlapping file ownership or a dependency cycle produces failures that are
    tedious to attribute after the fact.
    """
    p = Path(path)
    if not p.exists():
        raise SpecError(f"spec not found: {p}")
    raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise SpecError("spec must be a YAML mapping")

    name = str(_require(raw, "name", "spec"))
    goal = str(_require(raw, "goal", "spec"))
    language = str(raw.get("language", "python"))

    units: list[WorkUnit] = []
    for i, u in enumerate(raw.get("units") or []):
        where = f"spec.units[{i}]"
        if not isinstance(u, dict):
            raise SpecError(f"{where}: must be a mapping")
        uid = str(_require(u, "id", where))
        if not _ID_RE.match(uid):
            raise SpecError(f"{where}: id {uid!r} must be lowercase kebab-case")
        owns = tuple(str(x) for x in (_require(u, "owns", where) or []))
        acceptance = tuple(
            Acceptance(
                id=str(_require(a, "id", f"{where}.acceptance")),
                description=str(_require(a, "description", f"{where}.acceptance")),
                proven_by=(str(a["proven_by"]) if a.get("proven_by") else None),
            )
            for a in (u.get("acceptance") or [])
        )
        units.append(
            WorkUnit(
                id=uid,
                goal=str(_require(u, "goal", where)),
                owns=owns,
                depends_on=tuple(str(x) for x in (u.get("depends_on") or [])),
                acceptance=acceptance,
            )
        )

    spec = Spec(name=name, goal=goal, language=language, units=tuple(units))
    _validate(spec)
    return spec


def _validate(spec: Spec) -> None:
    ids = [u.id for u in spec.units]
    dupes = {i for i in ids if ids.count(i) > 1}
    if dupes:
        raise SpecError(f"duplicate unit ids: {sorted(dupes)}")

    # Disjoint ownership. This is the invariant the whole parallel model rests on.
    seen: dict[str, str] = {}
    for u in spec.units:
        for f in u.owns:
            if f in seen:
                raise SpecError(
                    f"file {f!r} is owned by both {seen[f]!r} and {u.id!r}; "
                    "ownership must be disjoint"
                )
            seen[f] = u.id

    known = spec.unit_ids
    for u in spec.units:
        for dep in u.depends_on:
            if dep not in known:
                raise SpecError(f"unit {u.id!r} depends on unknown unit {dep!r}")
            if dep == u.id:
                raise SpecError(f"unit {u.id!r} depends on itself")

    _detect_cycle(spec)


def _detect_cycle(spec: Spec) -> None:
    graph = {u.id: set(u.depends_on) for u in spec.units}
    # Kahn's algorithm; whatever is left over is in a cycle.
    pending = {k: set(v) for k, v in graph.items()}
    ready = [k for k, v in pending.items() if not v]
    resolved: list[str] = []
    while ready:
        node = ready.pop()
        resolved.append(node)
        for k, deps in pending.items():
            if node in deps:
                deps.discard(node)
                if not deps and k not in resolved and k not in ready:
                    ready.append(k)
    if len(resolved) != len(graph):
        stuck = sorted(set(graph) - set(resolved))
        raise SpecError(f"dependency cycle among units: {stuck}")
