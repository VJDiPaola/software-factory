# software-factory

**Spec in, gated and reviewed code out, with a yield metric that refuses to flatter itself.**

Most agent coding demos show generation. This one shows inspection. Parallel builders produce code, a deterministic gate decides whether it is allowed to ship, one bounded repair gets a second try, and a human makes the release call. The run reports **first-pass yield**, which counts only the units that were clean on attempt 1, so a factory that repairs everything cannot report 100%.

[![ci](https://github.com/VJDiPaola/software-factory/actions/workflows/ci.yml/badge.svg)](https://github.com/VJDiPaola/software-factory/actions/workflows/ci.yml)

📋 **[Read the case study](./CASE-STUDY.md)** for the design decisions, measured results, and what I would improve.

---

## Run it

Zero setup, zero API keys, zero spend:

```bash
pip install -e ".[dev]"
python -m factory run --spec specs/retry-helper.yaml
```

The demo spec asks for a small retry library. One of the three work units ships a planted defect, so you can watch the gate hard-stop it:

```
  backoff  first-pass
    attempt 1 (build) -> green

  retry-decorator  repaired
    attempt 1 (build) -> blocked  pattern.base-exception
    attempt 2 (repair) -> green

  tests  first-pass
    attempt 1 (build) -> green

  integration
    [pass] tests.pytest: 6 passed
    [skip] lint.ruff: lint skipped  [ruff not installed]

  metrics
    first-pass yield : 66.7%  (2/3 units clean on attempt 1)
    final yield      : 100.0%
    repair rate      : 33.3%
    cost             : $0.0000

  awaiting human release decision
```

The planted defect is `except BaseException`, which swallows `KeyboardInterrupt` and turns a retry helper into something you cannot interrupt. It reads fine. It behaves badly.

**Two independent checks catch it.** `pattern.base-exception` finds it by walking the AST. `test_retry_does_not_swallow_keyboard_interrupt` finds it by observing that an interrupted call runs three times instead of once. A single check can be satisfied by a builder that learns the rule; two checks reading different evidence is harder to game by accident.

## Architecture

```mermaid
flowchart TD
    S[spec.yaml<br/>units with disjoint file ownership] --> P[Planner<br/>topological waves]
    P --> B1[Builder: backoff]
    P --> B2[Builder: retry-decorator]
    P --> B3[Builder: tests]

    B1 --> UG[Unit gate<br/>scope · syntax · forbidden patterns]
    B2 --> UG
    B3 --> UG

    UG -->|blocked| R[One bounded repair<br/>fed the gate's own JSON evidence]
    R --> UG2[Unit gate again]
    UG2 --> IG
    UG -->|eligible| IG[Integration gate<br/>pytest · lint]

    IG --> RV[Reviewer<br/>advisory score, cannot override]
    RV --> H{Human release decision}
    H -->|approve| REL[Released]
    H -->|reject| BLK[Not released]

    UG -.-> M[(Run manifest<br/>yield · cost · gate results)]
    IG -.-> M
    RV -.-> M
    H -.-> M
```

The ordering rule that matters: **the deterministic gate runs before the reviewer, and no arithmetic anywhere lets a good review offset a gate failure.** A model can slow a release down. It can never authorize one. There is a test asserting the absence of an override path.

## The pieces

| Module | Responsibility |
|---|---|
| `factory/spec.py` | Parse and validate. Rejects overlapping file ownership, dependency cycles, and paths that could escape the workspace. |
| `factory/pipeline.py` | Schedule units into dependency waves, run each wave in parallel, gate, repair once, assemble. |
| `factory/gate.py` | Every deterministic check. No model calls. |
| `factory/builder.py` | Builders and the advisory reviewer. Seeded and live modes. |
| `factory/manifest.py` | Yield accounting and the run manifest. |
| `factory/seeded.py` | Recorded outputs, including the planted defect. |

## File ownership is the parallelism contract

Every work unit declares the files it owns, and ownership must be disjoint across the whole spec. That is validated before any builder runs.

```yaml
units:
  - id: backoff
    goal: Delay calculation with geometric growth, a ceiling, and optional jitter.
    owns: [retrylib/__init__.py, retrylib/backoff.py]

  - id: retry-decorator
    goal: Decorator that retries a callable, sleeping by the computed backoff.
    owns: [retrylib/decorator.py]
    depends_on: [backoff]
```

A builder that writes outside its lane fails `scope.ownership` even if the code is perfect, because it has already broken the invariant that lets the other builders run concurrently. This is the lesson from [running four coding agents in parallel](https://teamvince.com/blog/parallel-coding-agents) encoded as a check instead of a habit.

## Yield

```python
first_pass_yield = units clean on attempt 1, unrepaired and unedited / total units
final_yield      = units eligible after the bounded repair / total units
```

`final_yield` will always be at least `first_pass_yield`. Reporting only the second one is how a factory hides that its builders are unreliable and its repair loop is doing the work. Both are in every manifest.

A unit stops counting toward first-pass yield if a human touched it. That is deliberate: the metric measures what the machine produced, not what the machine plus a person produced.

## Cost boundary

The default path makes no model call and costs nothing. Live generation requires **both** an API key and an explicit `FACTORY_LIVE=1`:

```bash
export OPENAI_API_KEY=...      # not sufficient on its own
export FACTORY_LIVE=1          # required as a second, separate opt-in
python -m factory run --mode live
```

A key sitting in your environment can never cause spend by itself. There is a test for that.

The live builder is intentionally not wired to a provider in this repository. The seeded path exercises every downstream stage identically, so the demo is complete without a provider dependency. Adding one means returning a `{path: content}` mapping from `_build_live` and changing nothing else.

## Tests

```bash
pytest -q
```

52 tests. The load-bearing ones:

- `test_review_cannot_clear_a_gate_failure` asserts there is no override path.
- `test_repaired_unit_does_not_count_as_first_pass` pins the unflattering yield definition.
- `test_approval_is_refused_when_run_is_ineligible` asserts a human cannot approve past a gate failure.
- `test_live_mode_needs_both_key_and_explicit_flag` asserts the cost boundary.
- `test_unsafe_path_detection_is_platform_independent` exists because the first version used `Path.is_absolute()`, which returns `False` for `/etc/passwd` on Windows. A spec rejected on Linux would have been accepted on Windows.

CI runs the suite on Linux and Windows across two Python versions, then runs the factory itself and fails if first-pass yield drifts from the documented 66.7%.

## License

MIT.
