#!/usr/bin/env python3
"""The Bubble sandbox is refused, however it is asked for, before any work starts.

`--bubble` runs a round inside a container built around a Lean toolchain image. That path has not been
adapted or run for Procyon, where the round itself starts the container its plan pins, so this fork
refuses it rather than run something untested with an operator's credentials. This harness pins every
way of asking and that each gets the one message:

  1. `procyon work --bubble` and the internal `_round --bubble`, before any other argument is weighed
     and before a configuration, a lock or GitHub is touched; a dry run is refused too.
  2. $PROCYON_SANDBOX=bubble; `host` and unset are the host; any other value is an error naming it.
  3. Without any of these a round is not refused (the refusal is not a blanket failure).
  4. workers.toml: `sandbox = "bubble"`, and `bubble = true`; `procyon workers add --sandbox bubble`;
     a legacy `procyon work --loop --bubble` line; the dashboard's persistent-worker launch.

The dashboard's [s] toggle is covered in tests/dashboard.py.

Exit 0 = all assertions hold; 1 = a mismatch.
"""

import contextlib
import io
import os
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import procyon_worker as tc

wm = tc.worker_manager
REFUSAL = tc.BUBBLE_REFUSAL
fails = 0


def check(name, got, want=True):
    global fails
    ok = got == want
    fails += not ok
    print(f"[{'OK ' if ok else 'XX '}] {name}" + ("" if ok else f": got={got!r} want={want!r}"))


def died(fn, *a, **k):
    """The message a call died with (Die, WorkersError or SystemExit), or None when it returned."""
    try:
        fn(*a, **k)
    except (tc.Die, wm.WorkersError) as e:
        return str(e)
    except SystemExit as e:
        return f"SystemExit({e.code})"
    return None


check("the message says what to drop", all(s in REFUSAL for s in ("--bubble", "PROCYON_SANDBOX", "workers.toml")))
check("...and where it is explained", "docs/sandbox.md" in REFUSAL)

saved_env = dict(os.environ)
saved_cmd_work = tc.cli.cmd_work
saved_resolve = tc.cli.Config.resolve
reached = []
try:
    os.environ.pop(tc.SANDBOX_ENV, None)
    os.environ.pop("PROCYON_PR", None)
    # Nothing past the refusal may run: no configuration is resolved and cmd_work is never entered.
    tc.cli.Config.resolve = staticmethod(
        lambda *_a, **_k: reached.append("config") or (_ for _ in ()).throw(AssertionError)
    )

    print("1) the flag")
    check("work --bubble", died(tc.main, ["work", "--bubble"]), REFUSAL)
    check("work --bubble --dry-run", died(tc.main, ["work", "--bubble", "--dry-run"]), REFUSAL)
    check("work --loop --bubble", died(tc.main, ["work", "--loop", "--bubble"]), REFUSAL)
    check("_round --bubble", died(tc.main, ["_round", "--bubble"]), REFUSAL)
    check(
        "refused before the other arguments are weighed",
        died(tc.main, ["work", "--bubble", "--only", "no-such-stage"]),
        REFUSAL,
    )
    check("no configuration was resolved", reached, [])

    print("2) the environment")
    os.environ[tc.SANDBOX_ENV] = "bubble"
    check("PROCYON_SANDBOX=bubble", died(tc.main, ["work", "--dry-run"]), REFUSAL)
    check("...for a single round too", died(tc.main, ["_round"]), REFUSAL)
    os.environ[tc.SANDBOX_ENV] = "Bubble"
    check("...whatever its case", died(tc.cli.refuse_bubble), REFUSAL)
    os.environ[tc.SANDBOX_ENV] = "incus"
    other = died(tc.cli.refuse_bubble) or ""
    check("another value is an error naming the variable", tc.SANDBOX_ENV in other and "incus" in other)
    check("...and not the refusal", other == REFUSAL, False)
    check("no configuration was resolved", reached, [])

    print("3) the host is not refused")
    tc.cli.cmd_work = lambda *_a, **_k: reached.append("work") or 0
    for value in (None, "", "host"):
        if value is None:
            os.environ.pop(tc.SANDBOX_ENV, None)
        else:
            os.environ[tc.SANDBOX_ENV] = value
        reached.clear()
        check(
            f"PROCYON_SANDBOX={value!r} reaches the round",
            (died(tc.main, ["work", "--dry-run"]), reached),
            (None, ["work"]),
        )
    check("the deprecated --host is still accepted", died(tc.main, ["work", "--host", "--dry-run"]), None)
finally:
    tc.cli.cmd_work = saved_cmd_work
    tc.cli.Config.resolve = saved_resolve
    os.environ.clear()
    os.environ.update(saved_env)

print("4) persistent workers")
spec = died(wm.WorkerSpec.from_dict, {"id": "w1", "sandbox": "bubble"}, 0) or ""
check('sandbox = "bubble" is refused', REFUSAL in spec)
check("...naming the field", spec.startswith("workers[0].sandbox"))
check(
    "bubble = true is refused the same way",
    REFUSAL in (died(wm.WorkerSpec.from_dict, {"id": "w1", "bubble": True}, 3) or ""),
)
check('sandbox = "host" is a worker', wm.WorkerSpec.from_dict({"id": "w1", "sandbox": "host"}, 0).sandbox, "host")
check("the default is the host", wm.WorkerSpec.from_dict({"id": "w1"}, 0).sandbox, "host")
check(
    "any other sandbox is a plain error",
    died(wm.WorkerSpec.from_dict, {"id": "w1", "sandbox": "incus"}, 0),
    "workers[0].sandbox must be 'host'",
)

with tempfile.TemporaryDirectory() as tmp:
    config = Path(tmp) / "workers.toml"
    config.write_text('version = 1\n\n[[workers]]\nid = "w1"\nsandbox = "bubble"\n')
    check("a workers.toml that asks for it does not load", REFUSAL in (died(wm.load_worker_specs, config) or ""))

    legacy = Path(tmp) / "workers.conf"
    legacy.write_text("procyon work --loop --worker-id w1 --bubble\n")
    check("a legacy --bubble line does not import", REFUSAL in (died(wm.parse_legacy_config, legacy) or ""))

    fresh = Path(tmp) / "fresh.toml"
    saved_ensure = wm.ensure_manager
    wm.ensure_manager = lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("no manager may be started"))
    try:
        msg = died(
            wm.add_dashboard_worker,
            fresh,
            only="review",
            agent="auto",
            bubble=True,
            analysis_only=None,
            analysis_skip=None,
        )
    finally:
        wm.ensure_manager = saved_ensure
    check("the dashboard cannot add a sandboxed worker", msg, REFUSAL)
    check("...and nothing was written", fresh.exists(), False)

    added = Path(tmp) / "added.toml"
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        outcome = died(tc.main, ["workers", "--config", str(added), "add", "w9", "--sandbox", "bubble"])
    check("workers add --sandbox bubble exits 2", outcome, "SystemExit(2)")
    check("...with the refusal", REFUSAL in err.getvalue())
    check("...and writes nothing", added.exists(), False)

print(f"\n{'PASS' if not fails else 'FAIL'}: {fails} mismatch(es)")
sys.exit(1 if fails else 0)
