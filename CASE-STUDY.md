# Case Study: software-factory

An engineering report on building a spec-to-shipped-code pipeline that refuses to flatter its own output quality.

**Status:** working prototype. The pipeline, gate, repair loop, yield accounting, and release decision are real and tested. The builders replay recorded output rather than calling a model, which is a deliberate scope choice explained in section 4.

---

## 1. The business problem

Teams adopting agent-written code hit the same wall in the same order. First the demo is thrilling. Then someone asks how much of it was right the first time, and nobody knows. Then a subtle defect ships, and the response is to put a human in front of every diff, which erases the speed that justified the project.

The missing artifact is a number. Not "the agent wrote 4,000 lines this week," which measures volume, and not "all tests pass," which measures the state after however many rounds of fixing. The number that decides whether agent-written code is worth adopting is: **of the work the machine produced, how much was good enough to ship without anyone touching it?**

That number is uncomfortable, which is why nothing reports it. A tool that says "100% of units passed" after silently repairing two thirds of them is measuring its repair loop. Everyone involved is incentivized not to look too closely.

The business case for looking: first-pass yield is what tells you whether to expand scope or pull back. A pipeline at 85% first-pass yield can take on more surface area. A pipeline at 30% is a human review queue wearing a trench coat, and expanding it makes things worse. Without the metric, that call gets made on vibes.

## 2. Constraints

- **Runs for $0 by default.** Anyone should be able to clone and watch the whole loop without an API key. This is not just courtesy; it also makes the demo deterministic, which makes the yield number assertable in CI.
- **The gate cannot depend on a model.** If model judgment can clear a gate, the gate is advice.
- **Cross-platform.** Windows is the primary environment, Linux is where CI runs.
- **No hidden state.** A run has to be fully reconstructable from its manifest.

## 3. Approach

A spec declares work units, each owning a disjoint set of files. The planner sorts them into dependency waves. Builders in a wave run concurrently. Each unit is gated, gets at most one repair, and the assembled workspace is gated again before a human decides.

```mermaid
flowchart LR
    S[spec.yaml] --> P[Planner<br/>waves]
    P --> B[Builders<br/>parallel per wave]
    B --> UG[Unit gate<br/>scope · syntax · patterns]
    UG -->|blocked| R[One repair<br/>+ gate JSON]
    R --> UG
    UG --> IG[Integration gate<br/>pytest · lint]
    IG --> RV[Reviewer<br/>advisory]
    RV --> H{Human}
    H --> M[(Manifest<br/>yield · cost)]
```

## 4. Design decisions

**The gate is split into unit-level and integration-level.**
Scope, syntax, and forbidden-pattern checks run per unit. Tests and lint run once on the assembled workspace.
*Alternatives:* run the full test suite per unit.
*Why:* running the whole suite per unit means any single broken unit fails every unit, so first-pass yield would measure the worst unit in the run rather than a per-unit fact. The three unit-level checks only read files that unit wrote, so a failure is unambiguously attributable. Integration failures are attributed to the run, not to a unit, because at that point the fault could belong to any unit or to the seam between them.

**Advisory review is structurally incapable of clearing a gate failure.**
`GateResult.release_eligible` reads the error list and nothing else. The reviewer writes to a separate field on the manifest.
*Alternatives:* a combined score where a strong review offsets a weak gate.
*Why:* the moment those two numbers get added together, the gate becomes negotiable, and a sufficiently confident model can talk its way past a real defect. Keeping them in separate fields means the question "can a model authorize a release" has a structural answer rather than a policy answer. `test_review_cannot_clear_a_gate_failure` asserts the absence of the override path.

**Exactly one repair, fed the gate's raw JSON.**
*Alternatives:* repair until green, or no repair.
*Why:* unbounded repair loops turn a yield problem into a cost problem and hide the signal completely, since everything eventually goes green. One repair keeps the loop useful for transient mistakes while leaving a persistent defect visible as a blocked unit. The repairer receives `gate.failure_evidence()` verbatim, not a paraphrase, because paraphrasing is where the detail that would have fixed the bug goes to die.

**File ownership is validated before any builder runs.**
Overlapping ownership is a spec error, not a runtime collision.
*Alternatives:* let builders write and detect conflicts afterward, or serialize everything.
*Why:* this encodes the lesson from running four coding agents in parallel: parallelism works when boundaries are clear and corrupts the repo when they are not. Making ownership declared and disjoint turns "be careful" into a precondition the scheduler can rely on. A builder writing outside its lane fails `scope.ownership` even if its code is flawless.

**First-pass yield excludes repaired and human-edited units.**
*Alternatives:* report only final yield, which is the flattering number.
*Why:* the metric exists to answer "how good is the machine's output," and both a repair and a human edit mean the answer for that unit is "not good enough." Both numbers are in every manifest so the gap between them is visible. That gap is the interesting part: it is the size of the repair loop's contribution.

**Live mode requires two independent opt-ins.**
An API key alone does nothing. `FACTORY_LIVE=1` is also required.
*Alternatives:* infer live mode from key presence.
*Why:* keys leak into environments by accident constantly. Inferring intent from their presence means someone clones a demo, has a key exported from another project, and gets a bill. Two opt-ins makes spend an explicit act.

**The builders are seeded rather than model-backed.**
*Alternatives:* wire a provider and demo real generation.
*Why:* this is the decision most worth arguing with, so here is the reasoning plainly. Everything downstream of the builder (gate, repair, yield, review, release, manifest) behaves identically whether the code came from a model or from a recording. What a live builder would add is a demo that is non-deterministic, costs money, and cannot have its yield asserted in CI. What it would not add is any exercise of the machinery this project exists to demonstrate. Seeding also lets the demo plant a specific, instructive defect rather than hoping a model produces an interesting one. The tradeoff is real: this repo does not prove I can prompt a model into writing good code. It proves I can build the thing that decides whether the code is good, which is the harder and rarer half.

**Where the human stays in the loop.**
A human makes the release decision and nothing else. Humans do not approve individual gate results, do not review passing units, and cannot approve past a failure (`release()` re-checks eligibility and records `rejected-ineligible` if someone tries). The design principle: put the human at the one point where judgment is actually required, and refuse to put them anywhere a mechanical check already has an answer. Approval fatigue is what happens when you do the opposite.

## 5. Results

**Measured on the demo spec, reproducibly, at $0:**

| | |
|---|---|
| Work units | 3 |
| First-pass yield | 66.7% (2 of 3 clean on attempt 1) |
| Final yield | 100% |
| Repair rate | 33.3% |
| Cost | $0.00 |
| Factory test suite | 52 passing |
| CI matrix | Linux + Windows, Python 3.11 and 3.12 |

The planted defect (`except BaseException`) was caught by two independent checks: an AST walk and a behavioral test asserting that an interrupted call runs once rather than three times. With the AST check bypassed, the test suite still fails with `assert 3 == 1`. That redundancy was verified, not assumed.

**CI asserts the yield number.** A job runs the factory and fails if first-pass yield drifts from 66.7%, if the seeded run costs anything, or if final yield regresses. A silent change to output quality breaks the build, which means someone has to say out loud that it changed.

**The gate caught a bug in its own author's code.** The first version of the workspace-escape check used `Path(p).is_absolute()`. On Windows that returns `False` for `/etc/passwd`, so a spec correctly rejected on Linux would have been accepted on Windows. `test_unsafe_path_detection_is_platform_independent` failed, and the check was rewritten against both path flavours. This is the most useful thing that happened during the build, and it is exactly the class of defect the project argues machines and humans both miss: it reads correctly, it passes review, and it is wrong on one platform.

**What is not measured:** whether a real model-backed builder would achieve anything like 66.7% on real specs. The demo's yield is a property of the recording, not evidence about model quality. Nothing here claims otherwise, and the number's job is to demonstrate that the accounting is honest, not to advertise a capability.

## 6. What I would improve

**Wire a real builder and publish yield across a spec suite.** The single most valuable next step, and the one that makes the metric mean something. Ten specs, a real provider, yield reported per spec and in aggregate, with the cost per shipped unit alongside it. That converts this from a demonstration of accounting into evidence about model reliability.

**Attribute integration failures to units.** Right now a failing test blocks the run without pointing at a culprit. Mapping test failures back through import graphs to owning units would let the repair loop target the right builder instead of requiring a human to read the traceback.

**Make the repair budget adaptive.** One repair is the right default and the wrong policy for every case. A unit that failed on a formatting nit and a unit that failed on a logic error deserve different budgets. Classifying failures by check id would allow that without reopening the unbounded-loop problem.

**Add a cost ceiling per run.** Live mode has an on/off switch and no budget. A real deployment wants a dollar cap that aborts the run, not just an opt-in that permits it.

**Track yield over time.** A single run's yield is a data point. The useful artifact is the trend, which needs runs persisted somewhere other than `runs/latest.json` and a way to correlate a yield drop with the model version or prompt change that caused it. This is the same instinct as the regression datasets in [earned-autonomy](https://github.com/VJDiPaola/earned-autonomy): a failure should become a permanent test, not a one-off incident.

---

## Related

- [Running Four Coding Agents in Parallel](https://teamvince.com/blog/parallel-coding-agents), where the file-ownership lesson comes from
- [earned-autonomy](https://github.com/VJDiPaola/earned-autonomy), the same gate-and-measure pattern applied to tool permissions
- [Every Approval Prompt Was Making You a Worse Operator](https://teamvince.com/blog/approval-fatigue-fake-control), the argument behind putting the human at exactly one decision point
