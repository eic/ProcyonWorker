#!/usr/bin/env python3
"""The open-PR survey pages, and every page is one bounded, retryable request.

`gh pr list --limit 200 --json ...,statusCheckRollup` did not scale in two separate ways: the request
grew with the project until GitHub's GraphQL gateway timed it out (~10s of work against ~11s of
patience at 100 open PRs), and `--limit` meant that past 200 PRs the survey would have started
silently dropping the rest. GitHub.open_prs pages a query that asks only for what PRInfo reads, so one
request costs the same at 100 open PRs as at 10,000, and a missing page is an error rather than a
short list. This harness pins the paging, the shape it hands PRInfo, and the refusal — no network.

Exit 0 = all cases agree; 1 = a mismatch.
"""

import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import procyon_worker as tc

fails = 0


def check(name, got, want):
    global fails
    ok = got == want
    fails += not ok
    print(f"[{'OK ' if ok else 'BAD'}] {name}: got {got!r} want {want!r}")


def check_run(name, conclusion, completed):
    status = "COMPLETED" if conclusion else "IN_PROGRESS"
    return {
        "__typename": "CheckRun",
        "name": name,
        "status": status,
        "conclusion": conclusion,
        "completedAt": completed,
    }


def node(
    number, *, build=None, extra=(), total=None, author="kim", bot=False, labels=("awaiting-review",), draft=False
):
    """One PR as the GraphQL query returns it. `build` is (conclusion, completedAt) for the head's
    `build` check run (conclusion None = still running), or None for a head with no check at all;
    `extra` is further rollup nodes, and `total` overrides the count GitHub says it holds."""
    contexts = ([] if build is None else [check_run("build", *build)]) + list(extra)
    rollup = {"contexts": {"totalCount": len(contexts) if total is None else total, "nodes": contexts}}
    return {
        "number": number,
        "title": f"PR {number}",
        "body": "",
        "isDraft": draft,
        "mergeable": "MERGEABLE",
        "headRefOid": f"head{number}",
        "headRefName": f"branch-{number}",
        "headRepositoryOwner": {"login": "kim"},
        "headRepository": {"name": "Procyon"},
        "updatedAt": "2026-09-17T01:00:00Z",
        "author": {"login": author, "__typename": "Bot" if bot else "User"},
        "labels": {"nodes": [{"name": n} for n in labels]},
        "commits": {"nodes": [{"commit": {"statusCheckRollup": rollup if contexts else None}}]},
    }


def page(nodes, *, more=False, cursor="CUR"):
    body = {
        "data": {
            "repository": {"pullRequests": {"pageInfo": {"hasNextPage": more, "endCursor": cursor}, "nodes": nodes}}
        }
    }
    return subprocess.CompletedProcess([], 0, stdout=json.dumps(body), stderr="")


class FakeGH(tc.GitHub):
    """A GitHub client whose `gh` calls replay scripted pages and record the argv they were asked for."""

    def __init__(self, pages):
        super().__init__("eic/Procyon")
        self.pages = list(pages)
        self.calls = []

    def _gh(self, args):
        self.calls.append(args)
        return self.pages.pop(0) if self.pages else page([])


# --- the shape PRInfo receives ---------------------------------------------
gh = FakeGH([page([node(1, build=("SUCCESS", "2026-09-09T02:34:16Z"), labels=("awaiting-review", "keep"))])])
raw = gh.open_prs()[0]
pr = tc.PRInfo.from_json(raw)
check("a green head reads as build_success", (pr.build_success, pr.build_failed), (True, False))
check("the build check's completion time survives", pr.build_status_at, 1788921256)
check("labels come out of their connection", pr.labels, ("awaiting-review", "keep"))
check(
    "a check run arrives in gh's --json shape",
    raw["statusCheckRollup"],
    [check_run("build", "SUCCESS", "2026-09-09T02:34:16Z")],
)
check("a complete list is not marked truncated", raw["checksTruncated"], False)
check(
    "the query asks for the head's checks, of both kinds",
    all(
        s in tc.github._OPEN_PRS_QUERY
        for s in (
            "statusCheckRollup{contexts(first:",
            "... on CheckRun{name status conclusion completedAt}",
            "... on StatusContext{context state createdAt}",
        )
    ),
    True,
)
# The freshness key ReviewState reads is carried by this query and nothing else: if it stops arriving,
# every per-PR comment read silently falls back to the plain TTL and the survey goes linear again.
check("the PR's updatedAt survives into PRInfo", pr.updated_at, "2026-09-17T01:00:00Z")
check(
    "head fields carry through",
    (pr.head_oid, pr.head_ref, pr.head_owner, pr.head_repo),
    ("head1", "branch-1", "kim", "Procyon"),
)

for state, want in (("FAILURE", (False, True)), ("TIMED_OUT", (False, True)), (None, (False, False))):
    gh = FakeGH([page([node(2, build=(state, "2026-09-09T02:34:16Z" if state else None))])])
    pr = tc.PRInfo.from_json(gh.open_prs()[0])
    check(f"a {state or 'running'} build reads as (success, failed)", (pr.build_success, pr.build_failed), want)

# A head with no check yet is PENDING, never failed — it is waiting for CI to report.
gh = FakeGH([page([node(3)])])
pr = tc.PRInfo.from_json(gh.open_prs()[0])
check(
    "no check yet is neither green nor red",
    (pr.build_success, pr.build_failed, pr.build_status_at),
    (False, False, None),
)

# The reproduce jobs travel with `build`, and a commit status keeps gh's spelling of its timestamp.
red = check_run("reproduce (Inclusive/NCDIS)", "FAILURE", "2026-09-09T02:40:00Z")
gh = FakeGH([page([node(5, build=("SUCCESS", "2026-09-09T02:34:16Z"), extra=[red])])])
pr = tc.PRInfo.from_json(gh.open_prs()[0])
check("a red reproduce job makes the head red", (pr.build_success, pr.build_failed), (False, True))
posted = {"__typename": "StatusContext", "context": "build", "state": "SUCCESS", "createdAt": "2026-09-09T02:34:16Z"}
gh = FakeGH([page([node(6, extra=[posted])])])
raw = gh.open_prs()[0]
check(
    "a commit status arrives in gh's --json shape",
    raw["statusCheckRollup"],
    [{"__typename": "StatusContext", "context": "build", "state": "SUCCESS", "startedAt": "2026-09-09T02:34:16Z"}],
)
check("and is read", tc.PRInfo.from_json(raw).build_status_at, 1788921256)

# A head holding more checks than one request fetched could be hiding the red one: it is marked,
# and never read as green.
gh = FakeGH([page([node(7, build=("SUCCESS", "2026-09-09T02:34:16Z"), total=tc.github.CHECKS_PER_PR + 1)])])
raw = gh.open_prs()[0]
pr = tc.PRInfo.from_json(raw)
check("a truncated check list is marked", raw["checksTruncated"], True)
check("and is neither green nor red", (pr.build_success, pr.build_failed), (False, False))

# gh spells a Bot author `app/<login>`; matching it keeps the two paths comparable field for field.
gh = FakeGH([page([node(4, author="procyon-review-bot", bot=True)])])
pr = tc.PRInfo.from_json(gh.open_prs()[0])
check("a bot author keeps gh's spelling", (pr.author, pr.author_is_bot), ("app/procyon-review-bot", True))

# --- paging ----------------------------------------------------------------
gh = FakeGH([page([node(1), node(2)], more=True, cursor="C1"), page([node(3)])])
check("every page's PRs are returned", [d["number"] for d in gh.open_prs()], [1, 2, 3])
check("two pages took two calls", len(gh.calls), 2)
check("the first page asks for no cursor", [a for a in gh.calls[0] if a.startswith("cursor=")], [])
check("the second page follows the first's cursor", [a for a in gh.calls[1] if a.startswith("cursor=")], ["cursor=C1"])

# A PR seen twice (a concurrent update reordering it across a boundary) is carried once, not twice.
gh = FakeGH([page([node(1), node(2)], more=True), page([node(2), node(3)])])
check("a PR repeated across pages appears once", [d["number"] for d in gh.open_prs()], [1, 2, 3])

# --- refusing to truncate ---------------------------------------------------
# The whole point of paging: a survey that cannot see every open PR must FAIL, because a short list
# reads exactly like a quiet project and would silently drop work.
gh = FakeGH([page([node(i)], more=True) for i in range(tc.OPEN_PR_MAX_PAGES + 5)])
try:
    gh.open_prs()
    check("running out of pages raises", False, True)
except tc.GitHubError as e:
    check("running out of pages raises rather than truncating", "exceeded" in str(e), True)
    check("...and stops at the page cap", len(gh.calls), tc.OPEN_PR_MAX_PAGES)

gh = FakeGH([subprocess.CompletedProcess([], 1, stdout="", stderr="HTTP 504: 504 Gateway Timeout\n")])
try:
    gh.open_prs()
    check("a failed page raises", False, True)
except tc.GitHubError as e:
    check("a failed page reports what gh said", "HTTP 504: 504 Gateway Timeout" in str(e), True)

gh = FakeGH([subprocess.CompletedProcess([], 0, stdout="{}", stderr="")])
try:
    gh.open_prs()
    check("an unreadable payload raises", False, True)
except tc.GitHubError as e:
    check("an unreadable payload is not an empty project", "no pull requests" in str(e), True)

# --- the page must be retryable --------------------------------------------
# gh_run only retries a transient failure of a READ, and every GraphQL call is a POST — so this query
# is retried only because it is classified by its document. If that ever stops holding, the survey
# silently loses its per-page safety net.
gh = FakeGH([page([node(1)])])
gh.open_prs()
check("the survey's own page is classified read-only", tc._gh_read_only(["gh", *gh.calls[0]]), True)

print(f"\n{'PASS' if not fails else 'FAIL'}: {fails} mismatch(es)")
sys.exit(1 if fails else 0)
