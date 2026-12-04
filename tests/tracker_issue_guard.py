#!/usr/bin/env python3
"""The two tracker wrappers file and link only what the tracker's README defines.

scripts/gh-safe-issue-create is the only way a round files an issue, and it files in one place: the
Procyon tracker. Before `gh issue create` it requires the tracker marker, the class in the title and
the six sections, and it refuses to file a matter that is already filed.

scripts/gh-safe-pr-blocked-on appends the `procyon-blocked-on` marker to a pull request's
description, for an open issue of the tracker only, and never twice.

Both run here as a round would run them, with a stub `gh` first on PATH. No network.
Exit 0 = all cases agree; 1 = a mismatch.
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
CREATE = REPO / "scripts" / "gh-safe-issue-create"
BLOCK = REPO / "scripts" / "gh-safe-pr-blocked-on"
TRACKER = "eic/ProcyonTracker"

fails = 0


def check(name, got, want=True):
    global fails
    ok = got == want
    fails += not ok
    print(f"[{'OK ' if ok else 'XX '}] {name}" + ("" if ok else f": got {got!r} want {want!r}"))


# The stub answers `gh api <path>` from $GH_API (a JSON map path -> answer; a missing path fails, as
# an unreadable repository does) and records every other call in $GH_CALLED, with the file a
# --body-file names copied beside it.
STUB = r"""#!/usr/bin/env python3
import json, os, shutil, sys
args = sys.argv[1:]
if args[:1] == ["api"]:
    answers = json.loads(os.environ["GH_API"])
    if args[1] not in answers:
        sys.exit(1)
    print(json.dumps(answers[args[1]]))
    sys.exit(0)
with open(os.environ["GH_CALLED"], "w") as stream:
    json.dump(args, stream)
if "--body-file" in args:
    shutil.copy(args[args.index("--body-file") + 1], os.environ["GH_CALLED"] + ".body")
print("https://github.com/eic/ProcyonTracker/issues/99")
"""


def run(wrapper, args, api, *, env_extra=None, body=None):
    """(exit status, stdout, stderr, the gh call that was reached or None, the body it was handed)."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        stub = tmp / "bin" / "gh"
        stub.parent.mkdir()
        stub.write_text(STUB)
        stub.chmod(0o755)
        called = tmp / "called"
        env = {k: v for k, v in os.environ.items() if not k.startswith("PROCYON_")}
        env.update(PATH=f"{stub.parent}{os.pathsep}{env['PATH']}", GH_CALLED=str(called), GH_API=json.dumps(api))
        env.update(env_extra or {})
        if body is not None:
            (tmp / "body.md").write_text(body)
            args = [str(tmp / "body.md") if a == "BODY" else a for a in args]
        p = subprocess.run([str(wrapper), *args], env=env, capture_output=True, text=True)
        call = json.loads(called.read_text()) if called.exists() else None
        handed = Path(str(called) + ".body").read_text() if Path(str(called) + ".body").exists() else None
        return p.returncode, p.stdout.strip(), p.stderr, call, handed


# --- gh-safe-issue-create -------------------------------------------------------------------------
OPEN = f"repos/{TRACKER}/issues?state=open&per_page=100"
SECTIONS = (
    "Where it was met",
    "What cannot be resolved there",
    "Why the pull request cannot resolve it",
    "What has been seen",
    "Options",
    "Done when",
)
TITLE = "[plan] T0.2 does not say how the hard scattering is identified"


def marker(cls="plan", analysis="Inclusive/NCDIS", target="T0.2", key="hard-scattering-vertex"):
    return (
        "<!--procyon-tracker:v1 "
        + json.dumps({"class": cls, "analysis": analysis, "target": target, "key": key}, separators=(",", ":"))
        + "-->"
    )


def issue_body(mark=None, sections=SECTIONS, level="##"):
    return (
        (marker() if mark is None else mark)
        + "\n\n"
        + "\n\n".join(f"{level} {s}\n\ntext" for s in sections)
        + "\n\nPrepared by an agent\n"
    )


def issue(number, mark, title="[plan] another matter"):
    return {
        "number": number,
        "title": title,
        "body": issue_body(mark),
        "html_url": f"https://github.com/{TRACKER}/issues/{number}",
    }


def create(body=None, *, title=TITLE, existing=(), extra=(), api=None, env_extra=None):
    api = {OPEN: list(existing)} if api is None else api
    return run(
        CREATE, ["--title", title, "--body-file", "BODY", *extra], api, body=body or issue_body(), env_extra=env_extra
    )


code, out, err, call, handed = create()
check("a well-formed issue is filed", code, 0)
check(
    "in the tracker, with the title as given and nothing else",
    (call or [])[:7],
    ["issue", "create", "--repo", TRACKER, "--title", TITLE, "--body-file"],
)
check("no further argument reaches gh", len(call or []), 8)
check("the body is handed over unchanged", handed, issue_body())
check("the issue's URL is printed", out, "https://github.com/eic/ProcyonTracker/issues/99")
check("sections may be third-level headings", create(issue_body(level="###"))[3] is not None)
check(
    "analysis none and no target (a framework matter)",
    create(issue_body(marker("framework", "none", "", "reproduce-timeout")), title="[framework] reproduce times out")[3]
    is not None,
)
check("--repo naming the tracker is accepted", create(extra=["--repo", "EIC/procyontracker"])[3] is not None)
code, _, err, call, _ = create(extra=["--repo", "eic/ProcyonAnalyses"])
check(
    "--repo naming the plans repository is refused", (code, call, "only in eic/ProcyonTracker" in err), (1, None, True)
)
check("--repo naming an upstream project is refused", create(extra=["--repo", "eic/EICrecon"])[3], None)
code, _, _, call, _ = create(
    env_extra={"PROCYON_TRACKER_REPO": "alice/Tracker"}, api={"repos/alice/Tracker/issues?state=open&per_page=100": []}
)
check("$PROCYON_TRACKER_REPO names another tracker", (code, call and call[3]), (0, "alice/Tracker"))
check(
    "any other gh flag is refused (no --label, no --assignee: triage is a human's)",
    [create(extra=extra)[3] for extra in (["--label", "accepted"], ["--assignee", "@me"], ["--web"])],
    [None] * 3,
)

for name, bad in (
    ("no marker", issue_body("")),
    ("two markers", issue_body(marker() + "\n" + marker(key="another"))),
    ("a marker that does not parse", issue_body("<!--procyon-tracker:v1 {class: plan}-->")),
    (
        "a marker without a key",
        issue_body('<!--procyon-tracker:v1 {"class":"plan","analysis":"A/B","target":"T0.2"}-->'),
    ),
    (
        "a marker with an extra key",
        issue_body(
            '<!--procyon-tracker:v1 {"class":"plan","analysis":"A/B","target":"T0.2","key":"k","label":"accepted"}-->'
        ),
    ),
    ("a class the tracker does not have", issue_body(marker(cls="physics"))),
    ("an analysis that is not a plan id", issue_body(marker(analysis="NCDIS"))),
    ("a target that is not a target id", issue_body(marker(target="0.2"))),
    ("a key with spaces", issue_body(marker(key="hard scattering"))),
    ("a key with capitals", issue_body(marker(key="HardScattering"))),
    ("an empty key", issue_body(marker(key=""))),
    ("a key that is too long", issue_body(marker(key="a" * 65))),
    (
        "a number where a string belongs",
        issue_body('<!--procyon-tracker:v1 {"class":"plan","analysis":"A/B","target":2,"key":"k"}-->'),
    ),
    ("a missing section", issue_body(sections=SECTIONS[:3] + SECTIONS[4:])),
    ("a section named in the text but not as a heading", issue_body().replace("## Options", "Options:")),
):
    code, _, err, call, _ = create(bad)
    check(f"refused: {name}", (code, call, bool(err.strip())), (1, None, True))
check(
    "the missing section is named", "What has been seen" in create(issue_body(sections=SECTIONS[:3] + SECTIONS[4:]))[2]
)
for name, bad in (
    ("no class in the title", "T0.2 does not say"),
    ("another class in the title", "[stack] T0.2 does not say"),
    ("only the class", "[plan] "),
):
    check(f"refused: {name}", create(title=bad)[3], None)

# the same matter is filed once
same = issue(7, marker(), TITLE)
code, out, err, call, _ = create(existing=[same])
check("the same class, analysis, target and key: nothing created, exit 0", (code, call), (0, None))
check("its URL is printed instead", out, f"https://github.com/{TRACKER}/issues/7")
check("--new does not file the same key twice", create(existing=[same], extra=["--new"])[3], None)
other = issue(8, marker(key="photon-at-the-vertex"), "[plan] T0.2: a photon at the vertex")
code, out, err, call, _ = create(existing=[other])
check("another key on the same target: listed, exit 3, nothing created", (code, call, out), (3, None, ""))
check("the listing names the issue", "#8 [plan] T0.2: a photon at the vertex" in err and "--new" in err)
check("--new files beside it", create(existing=[other], extra=["--new"])[3] is not None)
for name, unrelated in (
    ("another target", issue(9, marker(target="T0.3"))),
    ("another analysis", issue(9, marker(analysis="Exclusive/DVCS"))),
    ("another class", issue(9, marker(cls="stack"))),
    ("an issue a human opened without a marker", {"number": 9, "title": "note", "body": "free text", "html_url": "u"}),
    ("an issue with no body", {"number": 9, "title": "note", "body": None, "html_url": "u"}),
    ("a pull request of the tracker", {**issue(9, marker()), "pull_request": {}}),
):
    check(f"not a duplicate: {name}", create(existing=[unrelated])[3] is not None)
code, _, err, call, _ = create(api={})
check(
    "an unreadable tracker: nothing filed, and the round is told to say so",
    (code, call, "do NOT file" in err),
    (1, None, True),
)
check(
    "no title or no body file",
    [run(CREATE, a, {OPEN: []})[0] for a in (["--title", TITLE], ["--body-file", "x"], [])],
    [1] * 3,
)
check(
    "a body file that does not exist",
    run(CREATE, ["--title", TITLE, "--body-file", "/nonexistent/body.md"], {OPEN: []})[0],
    1,
)

# --- gh-safe-pr-blocked-on ------------------------------------------------------------------------
MARK = f'<!--procyon-blocked-on:v1 {{"issue":"{TRACKER}#7"}}-->'
PR_BODY = "Implements T0.2.\n\nAnalysis: Inclusive/NCDIS\n"


def block(args=("12", "7"), *, state="open", body=PR_BODY, pull_request=False, api=None, env_extra=None):
    if api is None:
        found = {"number": 7, "state": state}
        if pull_request:
            found["pull_request"] = {}
        api = {f"repos/{TRACKER}/issues/7": found, "repos/eic/Procyon/pulls/12": {"number": 12, "body": body}}
    return run(BLOCK, list(args), api, env_extra=env_extra)


code, _, err, call, handed = block()
check(
    "an open tracker issue: the PR description is edited",
    (code, call and call[:5]),
    (0, ["pr", "edit", "12", "--repo", "eic/Procyon"]),
)
check("the marker is appended on a line of its own, the rest kept", handed, PR_BODY + "\n" + MARK + "\n")
check("the marker is the one the worker reads", MARK in (handed or ""))
check("a PR with no description", block(body=None)[4], "\n\n" + MARK + "\n")
code, _, err, call, _ = block(body=PR_BODY + "\n" + MARK + "\n")
check("a marker that is already there is not added twice", (code, call), (0, None))
code, _, err, call, _ = block(state="closed")
check("a closed issue links nothing", (code, call, "not an open issue" in err), (1, None, True))
check("a pull request of the tracker is not an issue", block(pull_request=True)[3], None)
check("an issue that cannot be read", block(api={"repos/eic/Procyon/pulls/12": {"body": PR_BODY}})[3], None)
check("a PR that cannot be read", block(api={f"repos/{TRACKER}/issues/7": {"state": "open"}})[3], None)
for bad in ((), ("12",), ("12", "7", "8"), ("12", "eic/ProcyonTracker#7"), ("0", "7"), ("12", "-7"), ("twelve", "7")):
    check(f"usage: {' '.join(bad) or '(nothing)'}", block(bad)[::3], (1, None))
code, _, _, call, handed = block(
    env_extra={"PROCYON_REPO": "alice/Procyon", "PROCYON_TRACKER_REPO": "alice/Tracker"},
    api={"repos/alice/Tracker/issues/7": {"state": "open"}, "repos/alice/Procyon/pulls/12": {"body": PR_BODY}},
)
check(
    "$PROCYON_REPO and $PROCYON_TRACKER_REPO are honoured",
    (code, call and call[4], '"alice/Tracker#7"' in (handed or "")),
    (0, "alice/Procyon", True),
)

# what the wrapper writes is what the worker's survey reads back
sys.path.insert(0, str(REPO))
import procyon_worker as tc  # noqa: E402

check("survey.blocked_on_refs reads the wrapper's marker", tc.blocked_on_refs(block()[4]), ((TRACKER, 7),))

print("PASS" if not fails else f"FAIL ({fails})")
sys.exit(1 if fails else 0)
