#!/usr/bin/env python3
"""The unrestricted work predictor and runtime follow the documented priority order."""

import sys
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import procyon_worker as tc


def check(name, got, want):
    ok = got == want
    print(f"[{'OK ' if ok else 'XX '}] {name}: got={got!r} want={want!r}")
    return ok


sv = tc.Survey(worker_id="test")
candidate = tc.Candidate(1, "deadbeef", "test")
sv.reviewable.actionable.append(candidate)
sv.needs_fix.actionable.append(candidate)

checks = [
    check("fix beats unrelated review", tc._next_auto_stage(sv), "fix"),
    check(
        "single shared auto order",
        tc.AUTO_STAGES,
        ("rebase", "bump", "fix-ci", "fix", "review"),
    ),
]
# Drive the real cascade as well as its status predictor. A future edit must not let their shared
# priority drift while leaving this display-only helper green.
saved_survey = tc.work_units.survey
saved_dispatch = tc.work_units.dispatch
seen = []
tc.work_units.survey = lambda *_a, **_k: sv
tc.work_units.dispatch = lambda stage, *_a, **_k: seen.append(stage) or 0
try:
    worker = SimpleNamespace(cfg=None, gh=None, rs=None, counters=None)
    tc.work_units.run_round(worker, SimpleNamespace(only=[], dry_run=True))
finally:
    tc.work_units.survey = saved_survey
    tc.work_units.dispatch = saved_dispatch
checks.append(check("runtime cascade agrees with predictor", seen, ["fix"]))

# Keeping the plans pin current and rebasing stay ahead of the unbounded PR queues, which could
# otherwise starve them.
busy = tc.Survey(worker_id="test")
busy.reviewable.actionable.append(candidate)
busy.red_ci.actionable.append(candidate)
checks.append(check("fix-ci beats review", tc._next_auto_stage(busy), "fix-ci"))
busy.bump.actionable.append(candidate)
checks.append(check("bump beats fix-ci and review", tc._next_auto_stage(busy), "bump"))

# A stage that declines its candidate at dispatch (returns None) lets the same round continue to the
# next actionable stage instead of backing off.
seen = []
tc.work_units.survey = lambda *_a, **_k: busy
tc.work_units.dispatch = lambda stage, *_a, **_k: seen.append(stage) or (None if stage == "bump" else 0)
try:
    tc.work_units.run_round(worker, SimpleNamespace(only=[], dry_run=True))
finally:
    tc.work_units.survey = saved_survey
    tc.work_units.dispatch = saved_dispatch
checks.append(check("a declined bump falls through to fix-ci", seen, ["bump", "fix-ci"]))

busy.rebaseable.actionable.append(candidate)
checks.append(check("rebase remains first", tc._next_auto_stage(busy), "rebase"))

# With every queue empty the fallback is analysis authoring.
idle = tc.Survey(worker_id="test")
checks.append(check("an empty queue falls back to analysis", tc._next_auto_stage(idle), "analysis"))

sv.red_ci.actionable.append(candidate)
checks.append(check("red CI beats review findings", tc._next_auto_stage(sv), "fix-ci"))

sv.rebaseable.actionable.append(candidate)
checks.append(check("conflict remains first", tc._next_auto_stage(sv), "rebase"))

sys.exit(0 if all(checks) else 1)
