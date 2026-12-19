# Software Factory

**Three code changes passed. Only two worked on the first try.**

I built a Python pipeline to measure how much generated code a team can accept without repairs. A passing test suite at the end of a run can hide the work it took to get there.

The demo replays recorded code drafts for a retry library. It runs real checks on each draft, gives a blocked change one chance to recover, and records the result before a person decides whether to release it.

[Read the case study](CASE-STUDY.md) · [Inspect the checks](factory/gate.py) · [See the release tests](tests/test_yield_and_release.py)

## What the pipeline catches

One draft catches `BaseException`. That means pressing Ctrl+C can trigger another retry when the user meant to stop the program. A syntax-tree check catches the broad exception handler before integration. A separate behavioral test checks that an interrupted call runs only once.

| Work in the demo | First attempt | After repair |
| --- | --- | --- |
| Backoff calculation | Passed | Unchanged |
| Retry decorator | Blocked | Passed |
| Library tests | Passed | Unchanged |
| **Eligible changes** | **2 of 3 (66.7%)** | **3 of 3 (100%)** |

I planted the defect to make the recovery path reproducible. These numbers describe this example. They do not estimate the reliability of a particular model.

## Run it

Use Python 3.10 or newer in a virtual environment. The default example runs locally without model credentials.

```bash
git clone https://github.com/VJDiPaola/software-factory.git
cd software-factory
python -m pip install -e ".[dev]"
python -m factory run --spec specs/retry-helper.yaml
```

Look for `pattern.base-exception` on the first attempt, a passing repair and `awaiting human release decision`. The [sample specification](specs/retry-helper.yaml) defines the task. The run writes its decisions and metrics to `runs/latest.json`. If Ruff is available, the integration report also includes advisory lint findings. These warnings do not block release.

## Architecture

```mermaid
flowchart TD
    S["Validate spec and file ownership"] --> W["Schedule independent tasks in parallel"]
    W --> B["Replay recorded drafts"]
    B --> G{"Scope, syntax and code checks"}
    G -->|Pass| I["Assemble and run integration tests"]
    G -->|First failure| R["One repair using the failed checks"]
    R --> C{"Recheck the repair"}
    C -->|Pass| I
    C -->|Fail| X["Block release"]
    I -->|Failed checks| X
    I -->|Eligible| H["Human release decision"]
    G -.-> M["Run history and metrics"]
    C -.-> M
    I -.-> M
```

The reviewer can flag concerns, but a high review score cannot cancel a failed check. Even a human approval is refused if the run is ineligible. The [gate tests](tests/test_gate.py) and [release tests](tests/test_yield_and_release.py) cover these cases.

## How I kept parallel work separate

Each unit declares which files it can change and which other units it depends on. The planner rejects overlapping ownership and dependency cycles before work begins. A check then rejects any draft that writes outside its assigned files.

```yaml
units:
  - id: backoff
    goal: Calculate the delay between attempts.
    owns: [retrylib/__init__.py, retrylib/backoff.py]

  - id: retry-decorator
    goal: Retry a callable using the computed delay.
    owns: [retrylib/decorator.py]
    depends_on: [backoff]
```

This design grew out of [running four coding agents in parallel](https://teamvince.com/blog/parallel-coding-agents).

## Yield

- **First-pass yield** counts units that passed on the first attempt without a repair or human edit, divided by all units.
- **Final yield** counts units eligible after the repair opportunity, divided by all units.

The [manifest](factory/manifest.py) keeps both numbers. A repair can raise final yield without changing the first-pass result. Release eligibility also depends on the integration checks.

## Code guide

| Source | What to inspect |
| --- | --- |
| [Specification](factory/spec.py) | Path validation, ownership conflicts and dependency cycles |
| [Pipeline](factory/pipeline.py) | Scheduling, parallel execution, repairs and release decisions |
| [Checks](factory/gate.py) | Syntax trees, ownership and integration checks |
| [Builder and reviewer](factory/builder.py) | Mode selection and advisory feedback |
| [Recorded drafts](factory/seeded.py) | The faulty decorator and its correction |
| [Run manifest](factory/manifest.py) | Attempt history, first-pass yield and cost |

## Cost boundary

The demo replays both builder and reviewer output. The live mode checks for an explicit opt-in and a provider key, but this repository has no live generation adapter. The seeded run makes no model requests.

## Tests

```bash
python -m pytest -q
```

Run the suite in a shell without provider credentials. The live-mode test checks how the program behaves when no key is available. The [CI workflow](.github/workflows/ci.yml) covers Linux and Windows and checks that the recorded example retains its two-of-three first-pass result and zero model cost.

## License

[MIT](LICENSE).
