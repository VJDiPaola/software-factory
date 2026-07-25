"""CLI: python -m factory run --spec specs/retry-helper.yaml"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import builder as builders
from .gate import GateResult
from .pipeline import release, run
from .spec import SpecError, load_spec

GREEN, RED, YELLOW, DIM, BOLD, OFF = (
    "\033[32m", "\033[31m", "\033[33m", "\033[2m", "\033[1m", "\033[0m"
)


def _c(text: str, color: str, enabled: bool) -> str:
    return f"{color}{text}{OFF}" if enabled else text


def _print_gate(g: GateResult, color: bool, indent: str = "    ") -> None:
    for chk in g.checks:
        if chk.skipped:
            mark, col = "skip", DIM
        elif chk.passed:
            mark, col = "pass", GREEN
        elif chk.severity.value == "error":
            mark, col = "FAIL", RED
        else:
            mark, col = "warn", YELLOW
        line = f"{indent}[{mark}] {chk.check_id}: {chk.summary}"
        if chk.pointer:
            line += f"  ({chk.pointer})"
        if chk.skipped and chk.skip_reason:
            line += f"  [{chk.skip_reason}]"
        print(_c(line, col, color))


def cmd_run(args: argparse.Namespace) -> int:
    color = sys.stdout.isatty() and not args.no_color
    try:
        spec = load_spec(args.spec)
    except SpecError as e:
        print(f"spec error: {e}", file=sys.stderr)
        return 2

    print(_c(f"\n{spec.name}", BOLD, color))
    print(f"{spec.goal}\n")

    try:
        result = run(spec, Path(args.workspace), mode=args.mode)
    except builders.LiveModeError as e:
        print(f"live mode unavailable: {e}", file=sys.stderr)
        return 2

    m = result.manifest
    print(_c(f"mode: {m.mode}   units: {m.total_units}", DIM, color))
    print()

    for rec in m.units:
        head = f"  {rec.unit_id}"
        if rec.first_pass:
            head += _c("  first-pass", GREEN, color)
        elif rec.repaired and rec.final_eligible:
            head += _c("  repaired", YELLOW, color)
        elif not rec.final_eligible:
            head += _c("  BLOCKED", RED, color)
        print(_c(head, BOLD, color))
        for att in rec.attempts:
            status = {"green": GREEN, "amber": YELLOW, "blocked": RED}[att.gate_status]
            print(f"    attempt {att.number} ({att.stage}) -> "
                  f"{_c(att.gate_status, status, color)}"
                  + (f"  {', '.join(att.error_check_ids)}" if att.error_check_ids else ""))
        if rec.review_score is not None:
            print(_c(f"    review {rec.review_score:.2f} (advisory): {rec.review_notes}",
                     DIM, color))
        print()

    print(_c("  integration", BOLD, color))
    _print_gate(result.integration, color)
    print()

    fpy = m.first_pass_yield
    print(_c("  metrics", BOLD, color))
    print(f"    first-pass yield : {fpy:.1%}  ({sum(1 for u in m.units if u.first_pass)}"
          f"/{m.total_units} units clean on attempt 1)")
    print(f"    final yield      : {m.final_yield:.1%}")
    print(f"    repair rate      : {m.repair_rate:.1%}")
    print(f"    cost             : ${m.total_cost_usd:.4f}")
    print()

    integration_ok = result.integration.release_eligible
    eligible = m.releasable and integration_ok

    if not eligible:
        print(_c("  RELEASE BLOCKED", RED, color))
        print("  A deterministic check failed. No review score can clear it.\n")
    elif args.approve:
        ok = release(result, decision="approve", note=args.note or None)
        print(_c("  RELEASED" if ok else "  RELEASE REFUSED", GREEN if ok else RED, color))
        print()
    else:
        print(_c("  awaiting human release decision", YELLOW, color))
        print(_c("  re-run with --approve to release\n", DIM, color))

    path = m.write(args.manifest)
    print(_c(f"  manifest: {path}", DIM, color))
    print()
    return 0 if eligible else 1


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="factory", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="run the factory against a spec")
    r.add_argument("--spec", default="specs/retry-helper.yaml")
    r.add_argument("--workspace", default=".work")
    r.add_argument("--mode", choices=[builders.SEEDED, builders.LIVE],
                   default=builders.SEEDED)
    r.add_argument("--manifest", default="runs/latest.json")
    r.add_argument("--approve", action="store_true",
                   help="record human approval if the run is eligible")
    r.add_argument("--note", default="", help="reviewer note recorded with the decision")
    r.add_argument("--no-color", action="store_true")
    r.set_defaults(func=cmd_run)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
