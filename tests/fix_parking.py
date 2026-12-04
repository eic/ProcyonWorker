#!/usr/bin/env python3
"""A PR whose open findings are not its author's to fix, and whose matter is filed, gets no fix round.

A review finding can need something a pull request may not change: a plan amendment, a capability of
the shared EIC software, a dataset, the environment, a human-owned part of Procyon. The review engine
says so per finding, and the scoreboard meta carries it per rubric as `needs`. A fixer sent at such a
finding can only burn the per-head budget or, worse, settle the open question itself. So the fix stage
parks the PR when BOTH hold:

  - every rubric holding an adverse verdict names only owners other than the author (the reviewers'
    word, so an author cannot park a PR by filing an issue), and
  - the PR description links an OPEN issue of the tracker with a `procyon-blocked-on` marker (so a PR
    whose matter is not filed yet still gets the one round that files it).

Dependency-free; the GitHub read is a stub. Exit 0 = all cases agree; 1 = a mismatch.
"""

import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import procyon_worker as tc

HEAD = "a7952da7d6c21accf63db1163faa24a04c0c57e8"
TRACKER = "eic/ProcyonTracker"
os.environ.pop("PROCYON_TRACKER_REPO", None)

fails = 0


def check(name, got, want=True):
    global fails
    ok = got == want
    fails += not ok
    print(f"[{'OK ' if ok else 'XX '}] {name}" + ("" if ok else f": got {got!r} want {want!r}"))


def marker(issue):
    return f'<!--procyon-blocked-on:v1 {{"issue":"{issue}"}}-->'


def meta(states, needs=None):
    data = {"head_sha": HEAD, "states": states}
    if needs is not None:
        data["needs"] = needs
    return tc.Meta(data, "fresh")


class Tracker:
    """The one read parked_reason makes: the state of an issue. Records what was asked."""

    def __init__(self, states):
        self.states, self.asked = states, []

    def issue_state(self, repo, number):
        self.asked.append((repo, number))
        return self.states.get((repo, number))


# --- the marker in a PR description ---------------------------------------------------------------
body = f"Implements T0.2.\n\n{marker(TRACKER + '#7')}\n{marker(TRACKER + '#7')}\n{marker('alice/Notes#12')}\n"
check(
    "issues are read from the markers, once each, in order",
    tc.blocked_on_refs(body),
    ((TRACKER, 7), ("alice/Notes", 12)),
)
check("no marker, no issue", tc.blocked_on_refs("Implements T0.2.\n"), ())
check("an empty or missing body", (tc.blocked_on_refs(""), tc.blocked_on_refs(None)), ((), ()))
for bad in (
    '{"issue":"eic/ProcyonTracker#0"}',
    '{"issue":"#7"}',
    '{"issue":7}',
    '{"number":7}',
    "{not json}",
    '{"issue":"eic/ProcyonTracker#7 and more"}',
):
    check(f"a malformed marker names nothing: {bad}", tc.blocked_on_refs(f"<!--procyon-blocked-on:v1 {bad}-->"), ())
info = tc.PRInfo.from_json({"number": 1, "body": body})
check("PRInfo carries them", info.blocked_on, ((TRACKER, 7), ("alice/Notes", 12)))

# --- whom the open findings need ------------------------------------------------------------------
BLOCKED = {"bias": "blocking_request", "scope": "green"}
check("one adverse rubric that needs a plan amendment", tc.findings_need(meta(BLOCKED, {"bias": ["plan"]})), ["plan"])
check(
    "several owners, in a fixed order",
    tc.findings_need(
        meta(
            {"bias": "blocking_block", "reuse": "blocking_request"}, {"reuse": ["stack", "framework"], "bias": ["plan"]}
        )
    ),
    ["plan", "stack", "framework"],
)
check(
    "an author-owned finding keeps the PR the author's",
    tc.findings_need(meta(BLOCKED, {"bias": ["author", "plan"]})),
    [],
)
check(
    "a second adverse rubric that is the author's does too",
    tc.findings_need(
        meta({"bias": "blocking_request", "reuse": "blocking_request"}, {"bias": ["plan"], "reuse": ["author"]})
    ),
    [],
)
check(
    "an adverse rubric with no entry is the author's",
    tc.findings_need(meta({"bias": "blocking_request", "reuse": "blocking_request"}, {"bias": ["plan"]})),
    [],
)
check("a scoreboard from an engine that writes no needs", tc.findings_need(meta(BLOCKED)), [])
check("an owner the worker does not know", tc.findings_need(meta(BLOCKED, {"bias": ["someone"]})), [])
check("a malformed needs map", tc.findings_need(meta(BLOCKED, ["plan"])), [])
check(
    "errored and unrun rubrics are not findings",
    tc.findings_need(meta({"bias": "error", "scope": "absent"}, {"bias": ["plan"]})),
    [],
)
check(
    "an errored rubric beside a plan finding does not make it the author's",
    tc.findings_need(meta({"bias": "blocking_request", "scope": "error"}, {"bias": ["plan"]})),
    ["plan"],
)

# --- parked or not --------------------------------------------------------------------------------
PLAN = meta(BLOCKED, {"bias": ["plan"]})
REFS = ((TRACKER, 7),)
gh = Tracker({(TRACKER, 7): "open"})
reason = tc.parked_reason(gh, REFS, PLAN)
check(
    "needs a plan amendment + an open tracker issue: parked",
    reason.startswith(f"every open finding needs plan, not the author; blocked on {TRACKER}#7"),
)
check("the reason says what ends it", "until the head changes or the issue closes" in reason)
check("nothing filed yet: the fixer gets the round that files it", tc.parked_reason(Tracker({}), (), PLAN), "")
gh = Tracker({(TRACKER, 7): "open"})
check(
    "the author can still fix something: not parked, and the tracker is not even asked",
    (tc.parked_reason(gh, REFS, meta(BLOCKED, {"bias": ["author", "plan"]})), gh.asked),
    ("", []),
)
check("the issue closed: not parked", tc.parked_reason(Tracker({(TRACKER, 7): "closed"}), REFS, PLAN), "")
check(
    "one of two issues still open: parked on that one",
    f"blocked on {TRACKER}#9 "
    in tc.parked_reason(Tracker({(TRACKER, 7): "closed", (TRACKER, 9): "open"}), ((TRACKER, 7), (TRACKER, 9)), PLAN),
)
check(
    "an issue that cannot be read parks this round only",
    "will retry next round" in tc.parked_reason(Tracker({}), REFS, PLAN),
)
gh = Tracker({("alice/Notes", 12): "open"})
check(
    "an issue outside the tracker parks nothing, and is not read",
    (tc.parked_reason(gh, (("alice/Notes", 12),), PLAN), gh.asked),
    ("", []),
)
check(
    "the tracker's name is matched without regard to case",
    bool(tc.parked_reason(Tracker({("EIC/procyontracker", 7): "open"}), (("EIC/procyontracker", 7),), PLAN)),
)
os.environ["PROCYON_TRACKER_REPO"] = "alice/Tracker"
check(
    "$PROCYON_TRACKER_REPO names another tracker",
    (
        tc.tracker_repo(),
        bool(tc.parked_reason(Tracker({("alice/Tracker", 3): "open"}), (("alice/Tracker", 3),), PLAN)),
        tc.parked_reason(Tracker({(TRACKER, 7): "open"}), REFS, PLAN),
    ),
    ("alice/Tracker", True, ""),
)
del os.environ["PROCYON_TRACKER_REPO"]
check("the default tracker", tc.tracker_repo(), TRACKER)

# --- the disposition ------------------------------------------------------------------------------
check(
    "parked is a wait, with its reason",
    tc.fix_disposition(PLAN, HEAD, True, True, 0, parked="parked: why"),
    ("waiting", "parked: why"),
)
check("not parked: actionable as before", tc.fix_disposition(PLAN, HEAD, True, True, 0), ("actionable", ""))
check(
    "parked wins over a spent budget (no 'needs a human' issue for a PR that waits on a plan)",
    tc.fix_disposition(PLAN, HEAD, True, True, tc.MAX_FIX_ATTEMPTS, parked="parked: why")[0],
    "waiting",
)
check(
    "a pending contest is still reported first",
    tc.fix_disposition(PLAN, HEAD, True, True, 0, pending_contest=True, parked="parked: why"),
    ("waiting", "author contest awaiting re-review"),
)
check(
    "a head the review has not reached is not parked on an old review",
    "awaiting re-review" in tc.fix_disposition(PLAN, "b" * 40, True, True, 0, parked="parked: why")[1],
)


# --- GitHub.issue_state ---------------------------------------------------------------------------
class Done:
    def __init__(self, returncode, stdout):
        self.returncode, self.stdout, self.stderr = returncode, stdout, ""


def issue_state(returncode, stdout):
    gh = tc.GitHub.__new__(tc.GitHub)
    gh._gh = lambda args: Done(returncode, stdout)
    return gh.issue_state(TRACKER, 7)


check("an open issue", issue_state(0, "open\tfalse\n"), "open")
check("a closed issue", issue_state(0, "closed\tfalse\n"), "closed")
check("a pull request is not an issue", issue_state(0, "open\ttrue\n"), None)
check("a failed read", issue_state(1, ""), None)
check("an unexpected answer", issue_state(0, "weird\n"), None)

print("PASS" if not fails else f"FAIL ({fails})")
sys.exit(1 if fails else 0)
