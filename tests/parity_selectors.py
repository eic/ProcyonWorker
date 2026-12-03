#!/usr/bin/env python3
"""Selector parity harness.

Checks the selectors that are pure over the PR list — the ones that don't depend on the per-PR
scoreboard ledger — by running an independent jq statement of each against a snapshot of
`gh pr list` and comparing to procyon's Python classifications. (Upstream, the jq strings were the
ones of the shell script the worker was ported from; the build signal's here is rewritten for the
checks Procyon's CI reports, see tests/build_status_rollup.py.) Ledger-dependent kinds (review/fix)
are not covered; this harness covers the mechanical list filtering.

Usage:
  tests/parity_selectors.py            # live-fetch a snapshot from GitHub, compare
  tests/parity_selectors.py FIXTURE    # compare against a saved `gh pr list ... --json ...` JSON file

Exit 0 = all selectors agree; 1 = a mismatch (prints the diff).
"""

import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent

# Load the `procyon` single-file program as a module (no .py extension; main() is guarded).
sys.path.insert(0, str(REPO))
import procyon_worker as tc

FIELDS = [
    "number",
    "headRefOid",
    "headRefName",
    "headRepositoryOwner",
    "headRepository",
    "isDraft",
    "statusCheckRollup",
    "author",
    "mergeable",
]
try:
    ME = tc.me()
except tc.Die:
    # This harness compares jq-vs-Python agreement, not specific PRs, so it holds for any login.
    # When `gh` isn't authenticated (e.g. in CI), fall back to a placeholder so it still runs; the
    # bot/fork/bump partitions of the fixture are exercised regardless of who ME is.
    ME = "procyon-ci-placeholder"
PROCYON = tc.PROCYON

# jq mirror of PRInfo.from_json's build signal, written independently of survey.build_signal: the
# gating checks of the head (`build`, `analyses`, `reproduce` and `reproduce (...)`), a check run read
# by its conclusion (none yet = PENDING) and a commit status by its state. Binds $b to the list of
# {n: name, s: state}; callers append the predicate.
BUILD_STATES = (
    "([.statusCheckRollup[]? | objects"
    ' | (if .__typename=="StatusContext" or (.__typename==null and .context!=null)'
    '     then {n:.context, s:(.state // "PENDING")}'
    '     else {n:.name, s:(if (.conclusion // "")=="" then "PENDING" else .conclusion end)} end)'
    ' | select(.n=="build" or .n=="analyses" or .n=="reproduce" or ((.n // "")|startswith("reproduce (")))'
    " ]) as $b "
)
# Green: a `build` entry exists, every `build` entry is SUCCESS, and every other gating entry is
# SUCCESS or was not run.
GREEN = '(any($b[]; .n=="build") and all($b[]; .s=="SUCCESS" or (.n!="build" and (.s=="SKIPPED" or .s=="NEUTRAL"))))'


def jq(data, expr, args=None):
    cmd = ["jq", "-c"] + (args or []) + [expr]
    p = subprocess.run(cmd, input=json.dumps(data), text=True, capture_output=True)
    if p.returncode != 0:
        raise SystemExit(f"jq failed: {p.stderr}")
    return [json.loads(line) for line in p.stdout.splitlines() if line.strip()]


def fetch_live():
    p = subprocess.run(
        ["gh", "pr", "list", "--repo", PROCYON, "--state", "open", "--limit", "200", "--json", ",".join(FIELDS)],
        text=True,
        capture_output=True,
    )
    if p.returncode != 0:
        raise SystemExit(f"gh failed: {p.stderr}")
    return json.loads(p.stdout)


def run_checks(data, label):
    """Run every selector both ways (independent jq vs Python from_json) over `data`; return the
    mismatch count. Compares agreement, not specific PR numbers, so it is valid for any login/snapshot."""
    print(f"--- {label} ({len(data)} PRs) ---")
    prs = [tc.PRInfo.from_json(d) for d in data]
    fails = 0

    def check(name, jq_expr, py_set, jq_args=None):
        nonlocal fails
        ref = sorted(r["number"] for r in jq(data, jq_expr, jq_args))
        got = sorted(py_set)
        ok = ref == got
        print(f"[{'OK ' if ok else 'XX '}] {name:14} jq={ref} py={got}")
        if not ok:
            fails += 1

    # n_reviewable: non-draft AND the head is green.
    check(
        "reviewable*",
        ".[] | select(.isDraft|not) | select(%s | %s)" % (BUILD_STATES, GREEN),
        [p.number for p in prs if not p.is_draft and p.build_success],
    )

    # tended = a PR the maintenance stages act on: ours OR a FIRST-PARTY bot PR (bot-authored with its
    # head branch in the base repo — the review bot's bump PRs; a fork/external bot is excluded).
    OWNER = tc.PROCYON_OWNER
    tended = '(.author.login=="%s" or (.author.is_bot and .headRepositoryOwner.login=="%s"))' % (ME, OWNER)

    def is_tended(p):
        return p.author == ME or (p.author_is_bot and p.head_owner == OWNER)

    # rebaseable: tended, non-draft, CONFLICTING.
    check(
        "rebaseable",
        '.[] | select(.isDraft|not) | select(%s) | select(.mergeable=="CONFLICTING")' % tended,
        [p.number for p in prs if not p.is_draft and is_tended(p) and p.mergeable == "CONFLICTING"],
    )

    # fix-ci: tended, a gating check FAILED-ish, but NOT a bump PR (those go to bump).
    fail_set = '"FAILURE","ERROR","TIMED_OUT","CANCELLED","STARTUP_FAILURE","ACTION_REQUIRED"'
    check(
        "fix-ci",
        '.[] | select(%s) | select(.headRefName|startswith("bump-plans/")|not) '
        "| select(%s | any($b[]; .s | IN(%s)))" % (tended, BUILD_STATES, fail_set),
        [p.number for p in prs if is_tended(p) and p.build_failed and not p.head_ref.startswith("bump-plans/")],
    )

    # bump: a bump-plans PR whose head is red.
    check(
        "bump (bump-plans)",
        '.[] | select(.headRefName|startswith("bump-plans/")) '
        "| select(%s | any($b[]; .s | IN(%s)))" % (BUILD_STATES, fail_set),
        [p.number for p in prs if p.head_ref.startswith("bump-plans/") and p.build_failed],
    )

    # Green and red never overlap, in either implementation.
    check(
        "green and red",
        ".[] | select(%s | %s and any($b[]; .s | IN(%s)))" % (BUILD_STATES, GREEN, fail_set),
        [p.number for p in prs if p.build_success and p.build_failed],
    )

    return fails


def main():
    fails = 0
    # Always run the committed fixture: it exercises the first-party-bot / fork / human / bump-partition
    # cases that live data may not currently contain.
    fixture = HERE / "fixtures" / "pr_selectors.json"
    if fixture.exists():
        fails += run_checks(json.loads(fixture.read_text()), f"fixture {fixture.name}")
    # Then a saved snapshot (arg) or a live snapshot — a smoke check against real data.
    if len(sys.argv) > 1:
        fails += run_checks(json.loads(Path(sys.argv[1]).read_text()), sys.argv[1])
    else:
        fails += run_checks(fetch_live(), "live")
    print(f"\n{'PASS' if not fails else 'FAIL'}: {fails} selector mismatch(es)")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
