#!/usr/bin/env python3
"""When the `bump` stage opens a pull request that moves `plans.lock`, and when it must not.

`plans.lock` on main of the code repository pins the commit of the plans repository the analyses
implement. Nothing but a pull request moves it, and no analysis can be implemented before the pin
reaches a commit at which its plan is active, so the worker opens that pull request. The rule:

    open one when the pin is strictly behind main of the plans repository
    and no open pull request has a head branch starting with `bump-plans/`.

A bump opened on a wrong reading is a pull request on a public repository that a human has to close,
so the cases this suite holds are the ones where the answer must be "no":

  - the pin is level;
  - a bump PR is already open, of anyone's, draft or not (then the pin is not even read);
  - the pin is not an ancestor of plans main (it moves forward only; that needs a human);
  - any read of GitHub fails, at any of the three steps, or returns something unexpected. A failed
    read is never taken as "behind".

and the one where it is "yes": behind, nothing open. It also holds the plumbing around the rule: the
`plans.lock` format, the branch name, the cache the survey reads through and the fresh read a round
makes before it spends anything, the survey's pr=0 candidate and its budget, and that a round asked
to open a bump declines, without touching anything, when the live reads no longer support it.

Dependency-free; no network. Exit 0 = all cases agree; 1 = a mismatch.
"""

import base64
import importlib
import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import procyon_worker as tc

pp = importlib.import_module("procyon_worker.plans_pin")
survey_mod = importlib.import_module("procyon_worker.survey")
wu = importlib.import_module("procyon_worker.work_units")

fails = 0


def check(name, got, want=True):
    global fails
    ok = got == want
    fails += not ok
    print(f"[{'OK ' if ok else 'XX '}] {name}" + ("" if ok else f": got {got!r} want {want!r}"))


OLD = "a" * 40
NEW = "0123456789ab" + "c" * 28
LOCK = f'# The plans this repository implements.\nrepository = "{tc.PLANS}"\ncommit = "{OLD}"\n'


def raises(fn, *args):
    try:
        fn(*args)
    except pp.PlansPinError as e:
        return str(e)
    return None


class FakeGH:
    """The three reads behind the pin's state, each individually breakable, with a call log."""

    def __init__(self, *, lock=LOCK, head=NEW, compare=("ahead", 3), fail=()):
        self.lock, self.head, self.compare, self.fail = lock, head, compare, set(fail)
        self.calls = []
        self.heads = []  # (number, head branch) of the open PRs, for pr_list

    def api_jq(self, path, jq):
        self.calls.append(path)
        if "/contents/plans.lock" in path:
            if "lock" in self.fail:
                return None
            check(
                "the pin is read from main of the code repository",
                path,
                f"repos/{tc.PROCYON}/contents/plans.lock?ref=main",
            )
            return base64.encodebytes(self.lock.encode()).decode()  # GitHub wraps base64 in newlines
        if "/commits/" in path:
            if "head" in self.fail:
                return None
            check("the plans head is read from main of the plans repository", path, f"repos/{tc.PLANS}/commits/main")
            return self.head
        if "/compare/" in path:
            if "compare" in self.fail:
                return None
            check("the comparison has the pin as its base", path, f"repos/{tc.PLANS}/compare/{OLD}...{self.head}")
            return self.compare if isinstance(self.compare, str) else json.dumps(list(self.compare))
        raise AssertionError(f"unexpected read: {path}")

    def pr_list(self, fields):
        return [{"number": n, "headRefName": ref} for n, ref in self.heads]


# --- the plans.lock format ---------------------------------------------------------------------
check("a well-formed plans.lock gives its commit", pp.parse_plans_lock(LOCK), OLD)
check(
    "the repository is compared without regard to case",
    pp.parse_plans_lock(f'repository = "{tc.PLANS.upper()}"\ncommit = "{OLD}"\n'),
    OLD,
)
check("not TOML is an error", "not valid TOML" in (raises(pp.parse_plans_lock, "commit: abc") or ""))
check(
    "an extra key is an error",
    "exactly" in (raises(pp.parse_plans_lock, LOCK + 'branch = "main"\n') or ""),
)
check("a missing key is an error", "exactly" in (raises(pp.parse_plans_lock, f'commit = "{OLD}"\n') or ""))
check(
    "a pin on another repository is an error, not a reason to bump",
    "this worker reads plans from" in (raises(pp.parse_plans_lock, f'repository = "x/y"\ncommit = "{OLD}"\n') or ""),
)
for bad, why in (
    (OLD[:12], "abbreviated"),
    (OLD.upper(), "upper-case"),
    ("main", "a branch name"),
    (OLD + "0", "41 digits"),
):
    check(
        f"a commit that is {why} is an error",
        "full lowercase commit id"
        in (raises(pp.parse_plans_lock, f'repository = "{tc.PLANS}"\ncommit = "{bad}"\n') or ""),
    )
check(
    "a commit that is not a string is an error",
    raises(pp.parse_plans_lock, f'repository = "{tc.PLANS}"\ncommit = 123\n') is not None,
)

# --- the branch name and what counts as an open bump PR -----------------------------------------
check("the bump branch is bump-plans/<12 chars>-<worker id>", pp.bump_branch(NEW, "w7"), "bump-plans/0123456789ab-w7")
check("the prefix is the constant every reader shares", tc.BUMP_HEAD_PREFIX, "bump-plans/")
check(
    "only a head that starts with the prefix is a bump PR",
    pp.open_bump_prs(
        [(4, "analysis/x-w1"), (9, "bump-plans/abc-w2"), (2, "bump-plans/def-w1"), (5, "my-bump-plans/x"), (6, "")]
    ),
    [2, 9],
)

# --- the decision, pure ---------------------------------------------------------------------------
behind = pp.PinState(OLD, NEW, "behind", 3)
d = pp.decide(behind, ())
check("behind, nothing open -> author", (d.author, d.pinned, d.target), (True, OLD, NEW))
check(
    "the reason names both commits and the distance",
    all(s in d.reason for s in (OLD[:12], NEW[:12], "3 commits behind")),
)
check("one commit is singular", "1 commit behind" in pp.decide(pp.PinState(OLD, NEW, "behind", 1), ()).reason)
d = pp.decide(pp.PinState(NEW, NEW, "level"), ())
check("level -> do not author", (d.author, d.target), (False, ""))
check("level says so", "is level with" in d.reason)
d = pp.decide(behind, [12])
check("behind but a bump PR is open -> do not author", (d.author, d.target), (False, ""))
check("and it names the open PR", "#12" in d.reason)
d = pp.decide(pp.PinState(OLD, NEW, "diverged"), ())
check("a pin off plans main -> do not author", (d.author, d.target), (False, ""))
check("and it asks for a human", "needs a human" in d.reason)
d = pp.decide(None, (), "gh said no")
check("no reading -> do not author", (d.author, d.target), (False, ""))
check("and it carries the failure", "could not tell" in d.reason and "gh said no" in d.reason)

# --- the reads ------------------------------------------------------------------------------------
gh = FakeGH()
check(
    "pin behind: the live read says behind by the commit count", pp.read_state(gh), pp.PinState(OLD, NEW, "behind", 3)
)
check("it took three reads", len(gh.calls), 3)
gh = FakeGH(head=OLD)
check("pin level: equal commits need no comparison", pp.read_state(gh), pp.PinState(OLD, OLD, "level"))
check("so two reads", len(gh.calls), 2)
check("an `identical` comparison is level too", pp.read_state(FakeGH(compare=("identical", 0))).relation, "level")
check("plans main behind the pin is not `behind`", pp.read_state(FakeGH(compare=("behind", 0))).relation, "diverged")
check("a diverged pin is diverged", pp.read_state(FakeGH(compare=("diverged", 2))).relation, "diverged")

API_FAILURES = {
    "plans.lock cannot be read": FakeGH(fail={"lock"}),
    "the plans head cannot be read": FakeGH(fail={"head"}),
    "the plans head is not a commit id": FakeGH(head="main"),
    "the comparison cannot be read": FakeGH(fail={"compare"}),
    "the comparison is not JSON": FakeGH(compare="<html>rate limited</html>"),
    "the comparison has an unknown status": FakeGH(compare=("sideways", 3)),
    "the comparison says ahead by nothing": FakeGH(compare=("ahead", 0)),
    "the comparison's count is not a number": FakeGH(compare=("ahead", "3")),
    "plans.lock is malformed": FakeGH(lock="commit = 1\n"),
    "plans.lock is not base64 of text": FakeGH(lock="\xff\xfe"),
}
API_FAILURES["plans.lock is not base64 of text"].api_jq = lambda path, jq: "!!!not base64!!!"
for why, gh in API_FAILURES.items():
    check(f"{why}: the read raises", raises(pp.read_state, gh) is not None)
    d = pp.bump_decision(gh, [])
    check(f"{why}: the decision is not to author", (d.author, d.target), (False, ""))
    check(f"{why}: and it says it could not tell", "could not tell" in d.reason)


class Exploding:
    def api_jq(self, path, jq):
        raise RuntimeError("socket closed")


d = pp.bump_decision(Exploding(), [])
check(
    "an unexpected exception in a read is also `do not author`", (d.author, "socket closed" in d.reason), (False, True)
)

gh = FakeGH()
d = pp.bump_decision(gh, [(7, "bump-plans/0123456789ab-other")])
check("an open bump PR settles it without reading the pin", (d.author, gh.calls), (False, []))
d = pp.bump_decision(FakeGH(), [(7, "analysis/x-w1")])
check("an unrelated open PR does not stop a due bump", (d.author, d.target), (True, NEW))
check("level through the reads -> do not author", pp.bump_decision(FakeGH(head=OLD), []).author, False)

# --- the cache: the survey reads through it; a round reads fresh -----------------------------------
with tempfile.TemporaryDirectory() as tmp:
    cache = Path(tmp) / "cache"  # does not exist yet: the first write creates it
    gh = FakeGH()
    first = pp.read_state(gh, cache, now=1000.0)
    check("the first read goes to GitHub", len(gh.calls), 3)
    check(
        "a second read inside the TTL does not",
        (pp.read_state(gh, cache, now=1000.0 + pp.PLANS_PIN_TTL - 1), len(gh.calls)),
        (first, 3),
    )
    gh.head, gh.compare = "d" * 40, ("ahead", 5)
    check("which is why it can be stale", pp.read_state(gh, cache, now=1001.0).head, NEW)
    check("fresh=True reads GitHub regardless", pp.read_state(gh, cache, fresh=True, now=1002.0).head, "d" * 40)
    check("and refreshes the cache", pp.read_state(gh, cache, now=1003.0).head, "d" * 40)
    n = len(gh.calls)
    pp.read_state(gh, cache, now=1002.0 + pp.PLANS_PIN_TTL)
    check("an expired entry is read again", len(gh.calls) > n)
    check("a clock that went backwards does not trust the entry", pp.read_state(gh, cache, now=5.0).head, "d" * 40)
    (cache / pp.CACHE_NAME).write_text('{"pinned": "x"')
    check("a torn cache file is ignored", pp.read_state(FakeGH(), cache, now=1.0).head, NEW)
    (cache / pp.CACHE_NAME).write_text(json.dumps({"checked_at": 1.0, "unknown_field": 1}))
    check("a cache from another version is ignored", pp.read_state(FakeGH(), cache, now=1.0).head, NEW)

    cache2 = Path(tmp) / "cache2"
    check("a failed read raises", raises(pp.read_state, FakeGH(fail={"head"}), cache2) is not None)
    check("and is not cached", (cache2 / pp.CACHE_NAME).exists(), False)
    good = FakeGH()
    pp.read_state(good, cache2, now=10.0)
    broken = FakeGH(fail={"lock"})
    check(
        "a failing fresh read does not fall back to the cache",
        raises(lambda: pp.read_state(broken, cache2, fresh=True, now=11.0)) is not None,
    )


# --- the survey: a pr=0 candidate, budgeted --------------------------------------------------------
def pr_json(number, head, author="me"):
    return {
        "number": number,
        "headRefOid": f"head-{number}",
        "headRefName": head,
        "headRepositoryOwner": {"login": "me"},
        "headRepository": {"name": "Procyon"},
        "statusCheckRollup": [],
        "author": {"login": author, "is_bot": False},
        "mergeable": "MERGEABLE",
    }


class Counters:
    def __init__(self, values=None):
        self.values = values or {}

    def read(self, name):
        return self.values.get(name, 0)


def run_survey(gh, raw, counters=None, cache=None):
    saved_me, saved_can_push = survey_mod.me, survey_mod.can_push
    survey_mod.me, survey_mod.can_push = (lambda: "me"), (lambda _repo: False)
    gh.open_prs = lambda: raw
    try:
        return survey_mod.survey(
            SimpleNamespace(wid="w1", quota_cache=cache), gh, None, counters or Counters(), deep=False
        )
    finally:
        survey_mod.me, survey_mod.can_push = saved_me, saved_can_push


sv = run_survey(FakeGH(), [pr_json(4, "analysis/x-w1")])
check("survey, pin behind: one bump candidate", len(sv.bump.actionable), 1)
c = sv.bump.actionable[0]
check("it names no PR and carries the commit to pin", (c.pr, c.head), (0, NEW))
check("with a budget", (c.attempts, c.budget), (0, tc.MAX_BUMP_AUTHOR_ERRORS))
check("and bump is the next stage when nothing ranks above it", sv.next_auto_stage, "bump")
check("the dashboard note is the reason", sv.bump_note, c.reason)

sv = run_survey(FakeGH(head=OLD), [])
check("survey, pin level: no bump candidate", (sv.bump.actionable, sv.bump.suppressed), ([], []))
check("and the note says level", "is level with" in sv.bump_note)

gh = FakeGH()
sv = run_survey(gh, [pr_json(9, "bump-plans/0123456789ab-w2", author="peer")])
check("survey, a peer's bump PR open: no bump candidate", (sv.bump.actionable, sv.bump.suppressed), ([], []))
check("and the pin was not read", gh.calls, [])
check("the note names the PR", "#9" in sv.bump_note)

draft = pr_json(9, "bump-plans/0123456789ab-w2", author="peer")
draft["isDraft"] = True
sv = run_survey(FakeGH(), [draft])
check("survey, a DRAFT bump PR open: still no second bump", (sv.bump.actionable, sv.bump.suppressed), ([], []))

sv = run_survey(FakeGH(fail={"compare"}), [])
check("survey, API failure: no bump candidate", (sv.bump.actionable, sv.bump.suppressed), ([], []))
check("and the note says why", "could not tell" in sv.bump_note)
check("a failed pin read does not fail the survey", sv.github_failed, False)

sv = run_survey(FakeGH(), [], Counters({f"bump-open-{NEW[:12]}": tc.MAX_BUMP_AUTHOR_ERRORS}))
check(
    "survey, budget spent for this commit: suppressed, not offered",
    (len(sv.bump.actionable), len(sv.bump.suppressed)),
    (0, 1),
)
check("and it asks for a human", "needs a human" in sv.bump_note)
sv = run_survey(FakeGH(head="d" * 40, compare=("ahead", 9)), [], Counters({f"bump-open-{NEW[:12]}": 99}))
check("the budget is per target commit: a newer plans head is offered again", len(sv.bump.actionable), 1)

with tempfile.TemporaryDirectory() as tmp:
    gh = FakeGH()
    run_survey(gh, [], cache=Path(tmp))
    run_survey(gh, [], cache=Path(tmp))
    check("two surveys in a row read the pin once", len(gh.calls), 3)


# --- the round: everything is read again, live, and a doubt declines -------------------------------
class Tripwire:
    """Stands for everything a bump-opening round would touch after it decided to go ahead."""

    def __getattr__(self, name):
        raise AssertionError(f"the round went past its checks: touched {name}")


def open_round(gh, cache):
    w = SimpleNamespace(gh=gh, cfg=SimpleNamespace(quota_cache=cache, wid="w1"), claims=Tripwire(), counters=Tripwire())
    return wu.do_bump_open(w, None, tc.Candidate(0, NEW, "plans.lock is behind"), SimpleNamespace(), False)


with tempfile.TemporaryDirectory() as tmp:
    cache = Path(tmp)
    stale = FakeGH()
    pp.read_state(stale, cache)  # the survey's reading: behind

    gh = FakeGH(head=OLD)
    check("the pin caught up since the survey: the round declines", open_round(gh, cache), None)
    check("having read GitHub, not the cache", len(gh.calls), 2)

    gh = FakeGH()
    gh.heads = [(31, "bump-plans/0123456789ab-w9")]
    check("a bump PR appeared since the survey: the round declines", open_round(gh, cache), None)
    check("without reading the pin", gh.calls, [])

    for step in ("lock", "head", "compare"):
        check(
            f"the `{step}` read fails in the round: it declines rather than author",
            open_round(FakeGH(fail={step}), cache),
            None,
        )

    gh = FakeGH()

    def no_list(fields):
        raise tc.GitHubError("gh pr list failed: HTTP 502")

    gh.pr_list = no_list
    check("the open PRs cannot be listed: the round declines", open_round(gh, cache), None)
    check("and reads nothing further", gh.calls, [])

    try:
        open_round(FakeGH(), cache)
        check("pin behind, nothing open, reads fine: the round goes ahead to the claim", False)
    except AssertionError as e:
        check("pin behind, nothing open, reads fine: the round goes ahead to the claim", "begin_keyed_work" in str(e))

    w = SimpleNamespace(gh=Tripwire(), cfg=Tripwire(), claims=Tripwire(), counters=Tripwire())
    try:
        wu.do_bump_open(w, None, tc.Candidate(0, NEW, ""), SimpleNamespace(), True)
        check("a bubble round is refused before any read", False)
    except tc.Die as e:
        check("a bubble round is refused before any read", "bubble sandbox is not available" in str(e))

# do_bump routes a pr=0 candidate to the opener and a numbered one to the repair.
seen = []
saved_open, saved_fix = wu.do_bump_open, wu._do_fixlike
wu.do_bump_open = lambda w, sv, c, opts, bubble: seen.append(("open", c.pr)) or 0
wu._do_fixlike = lambda w, sv, c, opts, bubble, **kw: seen.append(("repair", c.pr, kw["prompt_file"])) or 0
try:
    counters = SimpleNamespace(incr=lambda key: seen.append(("incr", key)))
    wu.do_bump(SimpleNamespace(counters=counters), None, tc.Candidate(0, NEW, ""), None, False)
    wu.do_bump(SimpleNamespace(counters=counters), None, tc.Candidate(8, "f" * 40, ""), None, False)
finally:
    wu.do_bump_open, wu._do_fixlike = saved_open, saved_fix
check(
    "do_bump: pr=0 opens, a numbered PR is repaired with bump.md under its own counters",
    seen,
    [("open", 0), ("incr", f"bump-8-{'f' * 12}"), ("incr", "bump-pr-8"), ("repair", 8, "bump.md")],
)


# --- the areas an authoring round may work in --------------------------------------------------
# Only a plan that is `active` at the pinned commit may be implemented. An area directory with no
# plan in it, or with drafts only, has nothing to author; a round sent there costs an agent launch
# that can only report so. A failed read must never be taken as "no active plan".
def plan(status):
    return f"schema_version: 1\nid: x\nstatus: {status}\ntargets:\n  - status: active\n"


class PlansGH:
    """The pin, the tree of the plans repository at the pin, and the plans' own files."""

    def __init__(self, plans, *, extra=(), fail=()):
        self.plans, self.extra, self.fail, self.calls = plans, list(extra), set(fail), []

    def api_jq(self, path, jq):
        self.calls.append(path)
        if "/contents/plans.lock" in path:
            return None if "lock" in self.fail else base64.encodebytes(LOCK.encode()).decode()
        if "/git/trees/" in path:
            check("the plans are listed at the pinned commit", path, f"repos/{tc.PLANS}/git/trees/{OLD}?recursive=1")
            check("a truncated listing is an error, not a short list", ".truncated" in jq)
            if "tree" in self.fail:
                return None
            return "\n".join([*(f"ProcyonAnalyses/{name}/analysis.yaml" for name in self.plans), *self.extra])
        prefix, suffix = f"repos/{tc.PLANS}/contents/ProcyonAnalyses/", f"/analysis.yaml?ref={OLD}"
        if path.startswith(prefix) and path.endswith(suffix):
            name = path[len(prefix) : -len(suffix)]
            if name in self.fail:
                return None
            return base64.encodebytes(self.plans[name].encode()).decode()
        raise AssertionError(f"unexpected read: {path}")


AREA_FILES = ["ProcyonAnalyses/Electroweak/README.md", "ProcyonAnalyses/README.md", "Template/analysis.yaml"]
check(
    "an area counts when one of its plans is active; a bare area, a draft and the template do not",
    pp.active_areas(
        PlansGH(
            {"Inclusive/NC": plan("active"), "Inclusive/CC": plan("draft"), "Jets/Dijet": plan("draft")},
            extra=AREA_FILES,
        )
    ),
    ["Inclusive"],
)
check(
    "quotes and a trailing comment do not hide the status",
    pp.active_areas(PlansGH({"A/One": plan("'active'  # approved"), "B/Two": plan('"active"')})),
    ["A", "B"],
)
check(
    "a status that only begins with the word, or a target's own status, is not the plan's",
    pp.active_areas(PlansGH({"A/One": plan("activated"), "B/Two": plan("completed")})),
    [],
)
check("no plan at all is an empty list", pp.active_areas(PlansGH({}, extra=AREA_FILES)), [])
gh = PlansGH({"A/One": plan("active"), "A/Two": plan("active")})
check("an area already known to be active is not read again", (pp.active_areas(gh), len(gh.calls)), (["A"], 3))
for broken in ("lock", "tree", "A/One"):
    check(
        f"an unreadable {broken} is unknown, never 'no active plan'",
        pp.active_areas(PlansGH({"A/One": plan("active"), "B/Two": plan("active")}, fail=[broken])),
        None,
    )


def analysis_declines(active, only):
    """What do_analysis raises before it touches anything, for these active areas and this area."""
    saved = wu.active_areas
    wu.active_areas = lambda gh: active
    try:
        wu.do_analysis(SimpleNamespace(gh=Tripwire(), cfg=Tripwire()), None, tc.Candidate(0, "", only), None, False)
    except tc.NoProgress as e:
        return str(e)
    finally:
        wu.active_areas = saved
    return None


for only in ("auto", "any", "Inclusive"):
    check(
        f"no active plan at the pin: an authoring round for {only!r} declines before any launch",
        "no plan is active" in (analysis_declines([], only) or ""),
    )
declined = analysis_declines(["Inclusive"], "Electroweak") or ""
check("a pinned area without an active plan declines", "area Electroweak has no active plan" in declined)
check("and the message names the areas that have one", "Inclusive" in declined)

print(f"\n{'PASS' if not fails else 'FAIL'}: {fails} mismatch(es)")
sys.exit(1 if fails else 0)
