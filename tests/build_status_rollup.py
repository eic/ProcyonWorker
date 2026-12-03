#!/usr/bin/env python3
"""Regression guard for PRInfo.from_json's build signal.

Whether a head is green decides two things: the review stage takes only green heads, and `fix-ci`
(or `bump`, for a bump PR) takes only red ones. The code repository's CI reports its results as the
check runs of one workflow and posts no commit status:

    build                               lint, the tests, the layout and the plans pin
    analyses                            which analyses exist
    reproduce (<Area>/<AnalysisName>)   one per implemented analysis: its `ci` target re-run in the
                                        plan's container and compared with reference/ci/
    reproduce                           a single skipped job when there is no analysis yet

`statusCheckRollup` mixes two node types: CheckRun (`name`, `conclusion`; no conclusion while it
runs) and StatusContext (`context`, `state`). Both are read, each by its own field, which is how the
review engine reads the same list. (The upstream worker read a `build` commit status only, because
its project posted one from a trusted workflow. Procyon has no such status, so that rule would leave
every head pending for ever.)

The rules this locks in:
  - only the gating checks above are read; any other check or status is ignored;
  - failed: any gating entry concluded in a failing state;
  - success: a `build` entry exists, every `build` entry is SUCCESS, and every other gating entry is
    SUCCESS or was not run (SKIPPED / NEUTRAL);
  - otherwise the head waits: success and failed are never both true, and a verdict is never
    invented from nothing, from a check that is still running, or from a list GitHub truncated.

Exit 0 = all cases classify correctly; 1 = a mismatch.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import procyon_worker as tc

SAME = tc.PROCYON_OWNER  # head in the base repo
FORK = "some-fork-owner"  # head in a fork


def checkrun(conclusion, name="build", completed=None):
    """A check run; conclusion None = still queued or running."""
    status = "COMPLETED" if conclusion else "IN_PROGRESS"
    return {
        "__typename": "CheckRun",
        "name": name,
        "status": status,
        "conclusion": conclusion,
        "completedAt": completed,
    }


def status(state, context="build", posted=None):
    return {"__typename": "StatusContext", "context": context, "state": state, "startedAt": posted}


def repro(conclusion, analysis="Inclusive/NCDIS", completed=None):
    return checkrun(conclusion, f"reproduce ({analysis})", completed)


def pr(rollup, owner=SAME, truncated=False):
    return tc.PRInfo.from_json(
        {
            "number": 1,
            "headRepositoryOwner": {"login": owner},
            "statusCheckRollup": rollup,
            "checksTruncated": truncated,
        }
    )


# (label, rollup, want_success, want_failed)
CASES = [
    # The `build` check run alone, as on a repository with no analysis and before `reproduce` reports.
    ("build SUCCESS", [checkrun("SUCCESS")], True, False),
    ("build FAILURE", [checkrun("FAILURE")], False, True),
    ("build still running", [checkrun(None)], False, False),
    ("build TIMED_OUT is failed", [checkrun("TIMED_OUT")], False, True),
    ("build CANCELLED is failed", [checkrun("CANCELLED")], False, True),
    ("build STARTUP_FAILURE is failed", [checkrun("STARTUP_FAILURE")], False, True),
    ("build ACTION_REQUIRED is failed", [checkrun("ACTION_REQUIRED")], False, True),
    # `build` is the required check: skipped or neutral is not a pass, and an unknown word is a wait.
    ("build SKIPPED is not green", [checkrun("SKIPPED")], False, False),
    ("build NEUTRAL is not green", [checkrun("NEUTRAL")], False, False),
    ("build STALE waits", [checkrun("STALE")], False, False),
    # A re-run leaves two entries of one name: failure wins, success needs unanimity.
    ("build SUCCESS + FAILURE → failed", [checkrun("SUCCESS"), checkrun("FAILURE")], False, True),
    ("build SUCCESS + running → wait", [checkrun("SUCCESS"), checkrun(None)], False, False),
    ("build SUCCESS twice → success", [checkrun("SUCCESS"), checkrun("SUCCESS")], True, False),
    # The whole workflow on a repository with no analysis: `reproduce` is one skipped job.
    (
        "build + analyses green, reproduce skipped → success",
        [checkrun("SUCCESS"), checkrun("SUCCESS", "analyses"), checkrun("SKIPPED", "reproduce")],
        True,
        False,
    ),
    # With analyses: every reproduce job has to pass.
    (
        "build + two reproduce green → success",
        [checkrun("SUCCESS"), checkrun("SUCCESS", "analyses"), repro("SUCCESS"), repro("SUCCESS", "Exclusive/DVCS")],
        True,
        False,
    ),
    (
        "one reproduce red → failed",
        [checkrun("SUCCESS"), checkrun("SUCCESS", "analyses"), repro("SUCCESS"), repro("FAILURE", "Exclusive/DVCS")],
        False,
        True,
    ),
    ("a reproduce still running → wait", [checkrun("SUCCESS"), repro(None)], False, False),
    ("a reproduce timed out → failed", [checkrun("SUCCESS"), repro("TIMED_OUT")], False, True),
    ("build running, a reproduce already red → failed", [checkrun(None), repro("FAILURE")], False, True),
    # `analyses` failing leaves `reproduce` skipped: the head is red, not green by omission.
    (
        "analyses red, reproduce skipped → failed",
        [checkrun("SUCCESS"), checkrun("FAILURE", "analyses"), checkrun("SKIPPED", "reproduce")],
        False,
        True,
    ),
    ("analyses still running → wait", [checkrun("SUCCESS"), checkrun(None, "analyses")], False, False),
    # No `build` at all: reproduce results alone never make a head green.
    ("reproduce green but no build → wait", [repro("SUCCESS")], False, False),
    ("reproduce red and no build → failed", [repro("FAILURE")], False, True),
    # Checks that are not gating are not read, whatever they say.
    ("an unrelated red check is ignored", [checkrun("SUCCESS"), checkrun("FAILURE", "probe")], True, False),
    ("an unrelated green check is not a build", [checkrun("SUCCESS", "label")], False, False),
    ("a name that merely starts with `build` is not it", [checkrun("SUCCESS", "build-docs")], False, False),
    ("`reproduced` is not a reproduce job", [checkrun("SUCCESS"), checkrun("FAILURE", "reproduced")], True, False),
    # A commit status of a gating name is read too, by its own vocabulary.
    ("status build SUCCESS", [status("SUCCESS")], True, False),
    ("status build FAILURE", [status("FAILURE")], False, True),
    ("status build ERROR is failed", [status("ERROR")], False, True),
    ("status build PENDING waits", [status("PENDING")], False, False),
    ("status build EXPECTED waits", [status("EXPECTED")], False, False),
    ("check run green + status red → failed", [checkrun("SUCCESS"), status("FAILURE")], False, True),
    ("check run red + status green → failed", [checkrun("FAILURE"), status("SUCCESS")], False, True),
    ("check run green + status pending → wait", [checkrun("SUCCESS"), status("PENDING")], False, False),
    ("a status of another context is ignored", [checkrun("SUCCESS"), status("FAILURE", "deploy")], True, False),
    # The two vocabularies never cross-read: a running check run that carries a stray `state`, and a
    # status that carries a stray `conclusion`, are read by their own field.
    (
        "a running check run's stray state is not a pass",
        [{"__typename": "CheckRun", "name": "build", "conclusion": None, "state": "SUCCESS"}],
        False,
        False,
    ),
    (
        "a pending status's stray conclusion is not a pass",
        [{"__typename": "StatusContext", "context": "build", "state": "PENDING", "conclusion": "SUCCESS"}],
        False,
        False,
    ),
    # An older gh omits __typename; the node types carry disjoint keys.
    ("untyped check run", [{"name": "build", "conclusion": "SUCCESS"}], True, False),
    ("untyped status", [{"context": "build", "state": "FAILURE"}], False, True),
    ("lower-case conclusions are read", [{"name": "build", "conclusion": "success"}], True, False),
    # Nothing at all, or junk.
    ("empty rollup", [], False, False),
    ("junk entries are skipped", [None, "build", {"name": None, "conclusion": "SUCCESS"}], False, False),
]


def main():
    fails = 0

    def expect(label, got, want):
        nonlocal fails
        ok = got == want
        fails += not ok
        print(f"[{'OK ' if ok else 'XX '}] {label:58} got={got!r}" + ("" if ok else f" want={want!r}"))

    for label, rollup, want_s, want_f in CASES:
        p = pr(rollup)
        expect(label, (p.build_success, p.build_failed), (want_s, want_f))
        # build_success and build_failed must never both be true.
        expect(f"{label}: not both", p.build_success and p.build_failed, False)
        # The signal does not depend on who owns the head branch.
        f = pr(rollup, FORK)
        expect(f"{label}: fork == same-repo", (f.build_success, f.build_failed), (p.build_success, p.build_failed))

    # A list GitHub truncated may hide the red check: never green, but a red one that was seen is red.
    green = [checkrun("SUCCESS"), repro("SUCCESS")]
    expect("a truncated list is never green", pr(green, truncated=True).build_success, False)
    expect("and is not red on that account", pr(green, truncated=True).build_failed, False)
    expect("a truncated list with a red check is red", pr([checkrun("FAILURE")], truncated=True).build_failed, True)

    # When the head became green: the latest completion among the gating entries.
    p = pr(
        [
            checkrun("SUCCESS", completed="2026-08-16T02:30:00Z"),
            repro("SUCCESS", completed="2026-08-16T02:41:00Z"),
            checkrun("SUCCESS", "probe", completed="2026-08-16T03:00:00Z"),  # not gating: not read
        ]
    )
    expect("the timestamp is the last gating completion", p.build_status_at, 1786848060)
    expect(
        "a status's posting time counts too",
        pr([status("SUCCESS", posted="2026-08-16T02:30:00Z")]).build_status_at,
        1786847400,
    )
    expect("no readable timestamp → None", pr([checkrun("SUCCESS")]).build_status_at, None)
    expect("no gating check → None", pr([checkrun("SUCCESS", "probe", "2026-08-16T03:00:00Z")]).build_status_at, None)

    for name, want in (
        ("build", True),
        ("analyses", True),
        ("reproduce", True),
        ("reproduce (Inclusive/NCDIS)", True),
        ("reproduce(Inclusive/NCDIS)", False),
        ("Build", False),
        ("sandboxed-build", False),
        ("", False),
    ):
        expect(f"gating_check({name!r})", tc.gating_check(name), want)

    print(f"\n{'PASS' if not fails else 'FAIL'}: {fails} case mismatch(es)")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
