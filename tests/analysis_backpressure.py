#!/usr/bin/env python3
"""Regression guard for analysis-scoped authoring backpressure."""

import importlib
import os
import subprocess
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import procyon_worker as tc

survey_module = importlib.import_module("procyon_worker.survey")


def pr(number, *labels, body="", head_ref=""):
    return tc.PRInfo.from_json(
        {
            "number": number,
            "body": body,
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

    prs = [
        pr(1, "analysis/Topology"),
        pr(2, "analysis/Topology", "awaiting-review"),
        pr(3, "analysis/PDE"),
        pr(4, "analysis/Algebra"),
        pr(5, "enhancement"),  # our non-analysis PR does not consume analysis capacity
        pr(6, "analysis/Topology", "analysis/PDE"),  # counted once in any/all scopes
        pr(7, "analysis/"),  # malformed empty area is not a analysis scope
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

    check("one pinned analysis counts only that exact area", tc.analysis_open_count(prs, "Topology", []), 3)
    check("another pinned analysis has its independent count", tc.analysis_open_count(prs, "PDE", []), 2)
    check("area matching is exact and case-sensitive", tc.analysis_open_count(prs, "topology", []), 0)
    check("all areas count analysis PRs once", tc.analysis_open_count(prs, "any", []), 5)
    check("auto has the same eligible-area scope", tc.analysis_open_count(prs, "auto", []), 5)
    check(
        "skips narrow the all-areas scope",
        tc.analysis_open_count(prs, "any", ["Topology", "Algebra"]),
        2,
    )
    check(
        "a multiply-labelled PR counts if any selected area remains",
        tc.analysis_open_count(prs, "auto", ["Topology"]),
        3,
    )
    check(
        "explicit only overrides an overlapping skip",
        tc.analysis_open_count(prs, "Topology", ["Topology"]),
        3,
    )
    marker = '<!--procyon-target:v1 {"focus":"Topology","id":"target"}-->'
    check(
        "target marker covers asynchronous label lag", tc.analysis_open_count([pr(8, body=marker)], "Topology", []), 1
    )
    check("target marker remains scoped", tc.analysis_open_count([pr(8, body=marker)], "PDE", []), 0)
    any_marker = '<!--procyon-target:v1 {"focus":"any","id":"target"}-->'
    check(
        "all-areas marker defers to its derived area label",
        tc.analysis_open_count([pr(12, "analysis/Topology", body=any_marker)], "Topology", []),
        1,
    )
    check(
        "derived area label wins over a stale marker focus",
        tc.analysis_open_count([pr(13, "analysis/PDE", body=marker)], "Topology", []),
        0,
    )
    id_only_marker = '<!--procyon-target:v1 {"id":"target"}-->'
    check(
        "focus-less marker on a analysis branch stays fail-closed",
        tc.analysis_open_count([pr(14, body=id_only_marker, head_ref="analysis/target")], "Topology", []),
        1,
    )
    check("analysis/none is not authoring pressure", tc.analysis_open_count([pr(9, "analysis/none")], "any", []), 0)
    check(
        "analysis/Unknown counts conservatively in a pinned scope",
        tc.analysis_open_count([pr(10, "analysis/Unknown")], "Topology", []),
        1,
    )
    check(
        "an unlabeled analysis branch counts conservatively",
        tc.analysis_open_count([pr(11, head_ref="analysis/new-target")], "PDE", []),
        1,
    )

    # Exercise survey() as well as the pure scope counter: only our non-draft PRs feed it, and the
    # scoped count is what drives the threshold boolean used by run_round and the dashboard.
    raw = []
    for number in range(1, tc.MAX_OPEN_PRS + 1):
        raw.append(
            {
                "number": number,
                "author": {"login": "me"},
                "labels": [{"name": "analysis/Topology"}],
                "statusCheckRollup": [],
            }
        )
    raw += [
        {
            "number": 20,
            "author": {"login": "me"},
            "labels": [{"name": "analysis/PDE"}],
            "statusCheckRollup": [],
        },
        {
            "number": 21,
            "author": {"login": "peer"},
            "labels": [{"name": "analysis/Topology"}],
            "statusCheckRollup": [],
        },
        {
            "number": 22,
            "author": {"login": "me"},
            "isDraft": True,
            "labels": [{"name": "analysis/Topology"}],
            "statusCheckRollup": [],
        },
        {
            "number": 23,
            "author": {"login": "me"},
            "labels": [{"name": "enhancement"}],
            "statusCheckRollup": [],
        },
    ]

    class FakeGH:
        def open_prs(self):
            return raw

    class FakeCounters:
        def read(self, name):
            return 0

    old_me = survey_module.me
    old_only = os.environ.get("PROCYON_ANALYSIS_ONLY")
    old_skip = os.environ.get("PROCYON_ANALYSIS_SKIP")
    survey_module.me = lambda: "me"
    try:
        os.environ["PROCYON_ANALYSIS_ONLY"] = "Topology"
        os.environ.pop("PROCYON_ANALYSIS_SKIP", None)
        sv = survey_module.survey(types.SimpleNamespace(wid="test"), FakeGH(), None, FakeCounters(), deep=False)
        check("survey reaches backpressure at the pinned area's limit", sv.n_mine_open, tc.MAX_OPEN_PRS)
        check("the scoped survey count drives backpressure", sv.analysis_backpressure, True)

        os.environ["PROCYON_ANALYSIS_ONLY"] = "PDE"
        sv = survey_module.survey(types.SimpleNamespace(wid="test"), FakeGH(), None, FakeCounters(), deep=False)
        check("peer, draft, non-analysis, and other-area PRs stay out", sv.n_mine_open, 1)
        check("another area's low count does not backpressure", sv.analysis_backpressure, False)

        # The dashboard changes these fields in place; rescoping must update both displayed values
        # immediately instead of leaving the previous area's count around until its next refresh.
        sv.analysis_only = "Topology"
        sv.rescope_analysis()
        check("live rescope recomputes the selected area's count", sv.n_mine_open, tc.MAX_OPEN_PRS)
        check("live rescope recomputes the backpressure flag", sv.analysis_backpressure, True)

        os.environ["PROCYON_ANALYSIS_ONLY"] = ""
        os.environ["PROCYON_ANALYSIS_SKIP"] = "Topology"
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
