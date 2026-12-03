#!/usr/bin/env python3
"""Regression guard for area-scoped authoring backpressure.

An area is the first path component of a plan id, `<Area>/<AnalysisName>`. A PR says which plan it
serves on the standalone `Analysis:` line of its description, and this suite holds how that line and
the target markers are read, and how the count of our open analysis PRs is scoped by
--analysis-only / --analysis-skip from them.
"""

import importlib
import os
import subprocess
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import procyon_worker as tc

survey_module = importlib.import_module("procyon_worker.survey")


def body_for(plan):
    """A PR description that attributes the PR to `plan` (a plan id, or "none")."""
    return f"This PR implements a target.\n\nAnalysis: {plan}\n\nMore prose.\n"


def pr(number, plan=None, *labels, body="", head_ref=""):
    return tc.PRInfo.from_json(
        {
            "number": number,
            "body": body_for(plan) + body if plan else body,
            "headRefName": head_ref,
            "labels": [{"name": label} for label in labels],
            "headRepositoryOwner": {"login": tc.PROCYON_OWNER},
            "statusCheckRollup": [],
        }
    )


def main():
    fails = 0

    def check(message, actual, expected):
        nonlocal fails
        ok = actual == expected
        print(f"[{'OK ' if ok else 'XX '}] {message}: {actual!r} (want {expected!r})")
        fails += not ok

    # --- what a PR body says about its area ---------------------------------------------------------
    area = tc.analysis_line_area
    check("the area is the part of the plan id before the slash", area(body_for("Inclusive/NCDIS")), "Inclusive")
    check("`Analysis: none` is no area", area(body_for("none")), "")
    check("no line at all is unknown", area("This PR does something."), None)
    check("an empty body is unknown", area(""), None)
    check("the line must stand alone", area("See Analysis: Inclusive/NCDIS for details."), None)
    check("leading and trailing blanks are tolerated", area("  Analysis:   Inclusive/NCDIS  \r\n"), "Inclusive")
    check("the key is case-sensitive, as AGENTS.md writes it", area("analysis: Inclusive/NCDIS"), None)
    check("an area alone is not a plan id", area("Analysis: Inclusive"), None)
    check("three components are not a plan id", area("Analysis: Inclusive/NCDIS/T1.1"), None)
    check("`None` is not `none`", area("Analysis: None"), None)
    check("a path that climbs is not a plan id", area("Analysis: ../x"), None)
    check("two lines that agree are one answer", area(body_for("Inclusive/A") + body_for("Inclusive/B")), "Inclusive")
    check("two lines that disagree are unknown", area(body_for("Inclusive/A") + body_for("Exclusive/B")), None)
    check("a plan and `none` together are unknown", area(body_for("Inclusive/A") + body_for("none")), None)
    check(
        "the plan-id helper agrees",
        (tc.plan_area("Inclusive/NCDIS"), tc.plan_area("none")),
        ("Inclusive", None),
    )

    marker = '<!--procyon-target:v1 {"analysis":"Inclusive/NCDIS","id":"T1.1"}-->'
    other = '<!--procyon-target:v1 {"analysis":"Exclusive/DVCS","id":"T2.3"}-->'
    focuses = tc.target_marker_focuses
    check("a target marker names a plan; its area is before the slash", focuses(marker), ("Inclusive",))
    check(
        "one marker per target: the areas are collected once each",
        focuses(marker + marker + other),
        ("Exclusive", "Inclusive"),
    )
    check(
        "the upstream `focus` key means nothing here",
        focuses('<!--procyon-target:v1 {"focus":"Inclusive","id":"x"}-->'),
        (),
    )
    check(
        "a marker whose analysis is not a plan id is ignored",
        focuses('<!--procyon-target:v1 {"analysis":"Inclusive","id":"T1.1"}-->'),
        (),
    )
    check("a marker that is not JSON is ignored", focuses("<!--procyon-target:v1 {not json}-->"), ())

    # --- the scoped count ---------------------------------------------------------------------------
    prs = [
        pr(1, "Inclusive/NCDIS"),
        pr(2, "Inclusive/CCDIS", "awaiting-review"),
        pr(3, "Exclusive/DVCS"),
        pr(4, "SemiInclusive/Sivers"),
        pr(5, "none", "enhancement"),  # our non-analysis PR does not consume analysis capacity
        pr(6, body=marker + other),  # no line, markers in two areas: counted once in any/all scopes
        pr(7, body="Analysis:\n"),  # an empty value declares nothing, and the branch is not analysis/
    ]

    # The limit is read once at import, so probe it in a fresh interpreter rather than this one.
    probe = "from procyon_worker import constants as c; print(c.MAX_OPEN_PRS)"
    root = Path(__file__).resolve().parent.parent
    env = {k: v for k, v in os.environ.items() if k != "PROCYON_MAX_OPEN_PRS"}
    default = subprocess.run([sys.executable, "-c", probe], cwd=root, env=env, capture_output=True, text=True)
    check("the backpressure limit defaults to 8", default.stdout.strip(), "8")
    env["PROCYON_MAX_OPEN_PRS"] = "24"
    raised = subprocess.run([sys.executable, "-c", probe], cwd=root, env=env, capture_output=True, text=True)
    check("$PROCYON_MAX_OPEN_PRS sets the backpressure limit", raised.stdout.strip(), "24")

    check("one pinned area counts only that exact area", tc.analysis_open_count(prs, "Inclusive", []), 3)
    check("another pinned area has its independent count", tc.analysis_open_count(prs, "Exclusive", []), 2)
    check("area matching is exact and case-sensitive", tc.analysis_open_count(prs, "inclusive", []), 0)
    check("a plan name is not an area", tc.analysis_open_count(prs, "NCDIS", []), 0)
    check("all areas count analysis PRs once", tc.analysis_open_count(prs, "any", []), 5)
    check("auto has the same eligible-area scope", tc.analysis_open_count(prs, "auto", []), 5)
    check(
        "skips narrow the all-areas scope",
        tc.analysis_open_count(prs, "any", ["Inclusive", "SemiInclusive"]),
        2,
    )
    check(
        "a PR in two areas counts if any selected area remains",
        tc.analysis_open_count(prs, "auto", ["Inclusive"]),
        3,
    )
    check(
        "explicit only overrides an overlapping skip",
        tc.analysis_open_count(prs, "Inclusive", ["Inclusive"]),
        3,
    )
    check("a target marker alone places a PR", tc.analysis_open_count([pr(8, body=marker)], "Inclusive", []), 1)
    check("and keeps it scoped", tc.analysis_open_count([pr(8, body=marker)], "Exclusive", []), 0)
    check(
        "the Analysis line wins over a marker that disagrees",
        tc.analysis_open_count([pr(13, "Exclusive/DVCS", body=marker)], "Inclusive", []),
        0,
    )
    id_only_marker = '<!--procyon-target:v1 {"id":"T1.1"}-->'
    check(
        "a marker without a plan on an analysis branch stays fail-closed",
        tc.analysis_open_count([pr(14, body=id_only_marker, head_ref="analysis/target")], "Inclusive", []),
        1,
    )
    check("`Analysis: none` is not authoring pressure", tc.analysis_open_count([pr(9, "none")], "any", []), 0)
    check(
        "`Analysis: none` on an analysis branch still is not",
        tc.analysis_open_count([pr(9, "none", head_ref="analysis/x-w1")], "any", []),
        0,
    )
    check(
        "a bump PR (`Analysis: none`, bump-plans/ head) counts in no scope",
        tc.analysis_open_count([pr(15, "none", head_ref="bump-plans/0123456789ab-w1")], "Inclusive", []),
        0,
    )
    check(
        "an unreadable line on an analysis branch counts conservatively in a pinned scope",
        tc.analysis_open_count([pr(10, body="Analysis: Inclusive\n", head_ref="analysis/x-w1")], "Exclusive", []),
        1,
    )
    check(
        "an analysis branch that declares nothing counts conservatively",
        tc.analysis_open_count([pr(11, head_ref="analysis/new-target")], "Exclusive", []),
        1,
    )
    check(
        "a label is not a declaration: the body decides",
        tc.analysis_open_count([pr(12, None, "analysis/Inclusive")], "Inclusive", []),
        0,
    )

    # Exercise survey() as well as the pure scope counter: only our non-draft PRs feed it, and the
    # scoped count is what drives the threshold boolean used by run_round and the dashboard.
    raw = []
    for number in range(1, tc.MAX_OPEN_PRS + 1):
        raw.append(
            {
                "number": number,
                "author": {"login": "me"},
                "body": body_for("Inclusive/NCDIS"),
                "statusCheckRollup": [],
            }
        )
    raw += [
        {
            "number": 20,
            "author": {"login": "me"},
            "body": body_for("Exclusive/DVCS"),
            "statusCheckRollup": [],
        },
        {
            "number": 21,
            "author": {"login": "peer"},
            "body": body_for("Inclusive/NCDIS"),
            "statusCheckRollup": [],
        },
        {
            "number": 22,
            "author": {"login": "me"},
            "isDraft": True,
            "body": body_for("Inclusive/NCDIS"),
            "statusCheckRollup": [],
        },
        {
            "number": 23,
            "author": {"login": "me"},
            "body": body_for("none"),
            "labels": [{"name": "enhancement"}],
            "statusCheckRollup": [],
        },
    ]

    class FakeGH:
        def open_prs(self):
            return raw

        def api_jq(self, path, jq):
            return None  # the plans pin is not this suite's subject (tests/plans_pin.py)

    class FakeCounters:
        def read(self, name):
            return 0

    old_me = survey_module.me
    old_only = os.environ.get("PROCYON_ANALYSIS_ONLY")
    old_skip = os.environ.get("PROCYON_ANALYSIS_SKIP")
    survey_module.me = lambda: "me"
    try:
        os.environ["PROCYON_ANALYSIS_ONLY"] = "Inclusive"
        os.environ.pop("PROCYON_ANALYSIS_SKIP", None)
        sv = survey_module.survey(types.SimpleNamespace(wid="test"), FakeGH(), None, FakeCounters(), deep=False)
        check("survey reaches backpressure at the pinned area's limit", sv.n_mine_open, tc.MAX_OPEN_PRS)
        check("the scoped survey count drives backpressure", sv.analysis_backpressure, True)

        os.environ["PROCYON_ANALYSIS_ONLY"] = "Exclusive"
        sv = survey_module.survey(types.SimpleNamespace(wid="test"), FakeGH(), None, FakeCounters(), deep=False)
        check("peer, draft, non-analysis, and other-area PRs stay out", sv.n_mine_open, 1)
        check("another area's low count does not backpressure", sv.analysis_backpressure, False)

        # The dashboard changes these fields in place; rescoping must update both displayed values
        # immediately instead of leaving the previous area's count around until its next refresh.
        sv.analysis_only = "Inclusive"
        sv.rescope_analysis()
        check("live rescope recomputes the selected area's count", sv.n_mine_open, tc.MAX_OPEN_PRS)
        check("live rescope recomputes the backpressure flag", sv.analysis_backpressure, True)

        os.environ["PROCYON_ANALYSIS_ONLY"] = ""
        os.environ["PROCYON_ANALYSIS_SKIP"] = "Inclusive"
        sv = survey_module.survey(types.SimpleNamespace(wid="test"), FakeGH(), None, FakeCounters(), deep=False)
        check("survey wires analysis-skip into an all-areas count", sv.n_mine_open, 1)
    finally:
        survey_module.me = old_me
        if old_only is None:
            os.environ.pop("PROCYON_ANALYSIS_ONLY", None)
        else:
            os.environ["PROCYON_ANALYSIS_ONLY"] = old_only
        if old_skip is None:
            os.environ.pop("PROCYON_ANALYSIS_SKIP", None)
        else:
            os.environ["PROCYON_ANALYSIS_SKIP"] = old_skip

    print(f"\n{'PASS' if not fails else 'FAIL'}: {fails} assertion failure(s)")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
