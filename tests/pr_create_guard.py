#!/usr/bin/env python3
"""scripts/gh-safe-pr-create refuses a PR whose description lacks what the project reads from it.

The wrapper is the only way a round opens a PR. Before it runs `gh pr create` it checks the body for:

  - the target marker of the coordination contract (COORDINATION.md §4 of the code repository),
    `<!--procyon-target:v1 {"analysis":"<Area>/<AnalysisName>","id":"T<n>.<m>"}-->`, when the round
    requires one (an analysis round does; a `plans.lock` bump implements no target and does not);
  - the standalone attribution line `Analysis: <Area>/<AnalysisName>` or `Analysis: none`, always.

This runs the real script with a stub `gh` first on PATH, so it tests what a round would execute.
No network. Exit 0 = all cases agree; 1 = a mismatch.
"""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
WRAPPER = REPO / "scripts" / "gh-safe-pr-create"

fails = 0


def check(name, got, want=True):
    global fails
    ok = got == want
    fails += not ok
    print(f"[{'OK ' if ok else 'XX '}] {name}" + ("" if ok else f": got {got!r} want {want!r}"))


MARKER = '<!--procyon-target:v1 {"analysis":"Inclusive/NCDIS","id":"T0.1"}-->'
LINE = "Analysis: Inclusive/NCDIS"


def run(body, *, require_marker=True, exact_marker=None, body_flag="--body-file"):
    """(created, stderr): whether the stub gh was reached, and what the wrapper said."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        stub = tmp / "bin" / "gh"
        stub.parent.mkdir()
        stub.write_text('#!/bin/sh\nprintf "%s\\n" "$*" > "$GH_CALLED"\n')
        stub.chmod(0o755)
        called = tmp / "called"
        env = {k: v for k, v in os.environ.items() if not k.startswith("PROCYON_")}
        env.update(PATH=f"{stub.parent}{os.pathsep}{env['PATH']}", GH_CALLED=str(called))
        if require_marker:
            env["PROCYON_REQUIRE_TARGET_MARKER"] = "1"
        if exact_marker:
            env["PROCYON_TARGET_MARKER"] = exact_marker
        args = ["--repo", "eic/Procyon", "--base", "main", "--head", "alice:analysis/x-w1", "--title", "feat: x"]
        if body_flag == "--body-file":
            (tmp / "body.md").write_text(body)
            args += ["--body-file", str(tmp / "body.md")]
        else:
            args += [body_flag, body]
        p = subprocess.run([str(WRAPPER), *args], env=env, capture_output=True, text=True)
        created = called.exists()
        check("the exit status says whether the PR was created", p.returncode == 0, created)
        if created:
            check(
                "gh receives the arguments unchanged",
                called.read_text().strip(),
                ("pr create " + " ".join(args)).strip(),
            )
        return created, p.stderr


def body(*lines):
    return "This PR implements T0.1 of the plan.\n\n" + "\n".join(lines) + "\n\nPrepared with an agent\n"


# --- the good body --------------------------------------------------------------------------------
check("marker + Analysis line: created", run(body(LINE, MARKER))[0])
check("the same through --body", run(body(LINE, MARKER), body_flag="--body")[0])
check("the same through -b", run(body(LINE, MARKER), body_flag="-b")[0])
swapped = '<!--procyon-target:v1 {"id":"T0.1","analysis":"Inclusive/NCDIS"}-->'
check("the marker's keys may come in either order", run(body(LINE, swapped))[0])
spaced = '<!--procyon-target:v1 {"analysis": "Inclusive/NCDIS", "id": "T0.1"}-->'
check("and may be spaced", run(body(LINE, spaced))[0])
two = MARKER + '\n<!--procyon-target:v1 {"analysis":"Inclusive/NCDIS","id":"T0.2"}-->'
check("one marker per target: several are fine", run(body(LINE, two))[0])

# --- the stack-gap marker: optional, but well-formed when present ----------------------------------
GAP = '<!--procyon-stack-gap:v1 {"id":"scattered-electron-finder"}-->'
check("a stack-gap marker beside the target marker: created", run(body(LINE, MARKER, GAP))[0])
check(
    "one per declared stand-in: several are fine", run(body(LINE, MARKER, GAP, GAP.replace("scattered", "tagged")))[0]
)
check("it may be spaced", run(body(LINE, MARKER, '<!--procyon-stack-gap:v1 { "id" : "event-shape" }-->'))[0])
for why, bad in (
    ("an id that is not lowercase words joined by hyphens", '<!--procyon-stack-gap:v1 {"id":"Electron_Finder"}-->'),
    ("no id", "<!--procyon-stack-gap:v1 {}-->"),
    ("another key", '<!--procyon-stack-gap:v1 {"id":"event-shape","home":"EICrecon"}-->'),
    ("another schema version", '<!--procyon-stack-gap:v2 {"id":"event-shape"}-->'),
    ("no end", '<!--procyon-stack-gap:v1 {"id":"event-shape"}'),
):
    created, err = run(body(LINE, MARKER, bad))
    check(f"a stack-gap marker with {why}: refused", created, False)
    check("and the refusal shows the format", '<!--procyon-stack-gap:v1 {"id":"<gap-id>"}-->' in err)
check(
    "a malformed one beside a good one still blocks",
    run(body(LINE, MARKER, GAP, "<!--procyon-stack-gap:v1 {}-->"))[0],
    False,
)

# --- the marker -----------------------------------------------------------------------------------
created, err = run(body(LINE))
check("no marker: refused", created, False)
check(
    "and the refusal shows the format the contract defines",
    '{"analysis":"<Area>/<AnalysisName>","id":"T<n>.<m>"}' in err,
)
for why, bad in (
    ("the upstream `focus` key", '<!--procyon-target:v1 {"focus":"Inclusive","id":"t0-1"}-->'),
    ("an area where the plan id belongs", '<!--procyon-target:v1 {"analysis":"Inclusive","id":"T0.1"}-->'),
    ("no target id", '<!--procyon-target:v1 {"analysis":"Inclusive/NCDIS"}-->'),
    ("an empty target id", '<!--procyon-target:v1 {"analysis":"Inclusive/NCDIS","id":""}-->'),
    ("another schema version", '<!--procyon-target:v2 {"analysis":"Inclusive/NCDIS","id":"T0.1"}-->'),
    (
        "the plan in one marker and the id in another",
        '<!--procyon-target:v1 {"analysis":"Inclusive/NCDIS"}-->\n<!--procyon-target:v1 {"id":"T0.1"}-->',
    ),
):
    check(f"a marker with {why}: refused", run(body(LINE, bad))[0], False)
check(
    "a malformed marker beside a good one does not block",
    run(body(LINE, '<!--procyon-target:v1 {"id":"x"}-->', MARKER))[0],
)

check(
    "a round that requires no marker (a plans.lock bump) needs none",
    run(body("Analysis: none"), require_marker=False)[0],
)
check("an exact marker the worker mandated is accepted", run(body(LINE, MARKER), exact_marker=MARKER)[0])
created, err = run(body(LINE, swapped), exact_marker=MARKER)
check("a different marker than the mandated one: refused", (created, "required target marker" in err), (False, True))

# --- the Analysis line ----------------------------------------------------------------------------
created, err = run(body(MARKER))
check("no Analysis line: refused", created, False)
check("and the refusal says what to add", "Analysis: <Area>/<AnalysisName>" in err and "Analysis: none" in err)
check("`Analysis: none` is a line", run(body("Analysis: none", MARKER))[0])
check("an indented line is a line", run(body("  Analysis: Inclusive/NCDIS  ", MARKER))[0])
for why, bad in (
    ("an area alone", "Analysis: Inclusive"),
    ("`any`", "Analysis: any"),
    ("three components", "Analysis: Inclusive/NCDIS/T0.1"),
    ("nothing after the colon", "Analysis:"),
    ("the line inside a sentence", "See Analysis: Inclusive/NCDIS for the plan."),
    ("trailing words", "Analysis: Inclusive/NCDIS (targets T0.1)"),
    ("the upstream key", "Roadmap: Inclusive"),
):
    check(f"{why} is not the attribution line: refused", run(body(bad, MARKER))[0], False)
check(
    "without a marker requirement the line is still required",
    run(body("no attribution"), require_marker=False)[0],
    False,
)

# The worker reads the same body the wrapper accepted, and reads the same area out of it.
sys.path.insert(0, str(REPO))
import procyon_worker as tc  # noqa: E402

accepted = body(LINE, MARKER)
check("the worker reads the area from the line", tc.analysis_line_area(accepted), "Inclusive")
check("and from the marker", tc.target_marker_focuses(accepted), ("Inclusive",))

print(f"\n{'PASS' if not fails else 'FAIL'}: {fails} mismatch(es)")
sys.exit(1 if fails else 0)
