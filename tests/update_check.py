#!/usr/bin/env python3
"""The restart hint: `workers status` and the dashboard say which live workers still run older code
than the one installed. Nothing is installed, and nothing is asked of a package index.

Properties under test:
  - the module makes no network request and names no index (the upstream release lookup is gone);
  - the installed version is read under this fork's distribution name;
  - a live worker launched on an older version than the installed one is flagged restart-pending;
  - `workers status` prints the per-worker hint;
  - `workers restart --all [--after-round]` targets every enabled worker, and ids and --all exclude.

Dependency-free; no network.
"""

import json
import os
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

root = Path(tempfile.mkdtemp(prefix="procyon-update-test-"))
for key in ("PROCYON_CONFIG_HOME", "PROCYON_WORKERS_CONFIG", "PROCYON_WORKERS_STATE_DIR"):
    os.environ.pop(key, None)
os.environ["XDG_CONFIG_HOME"] = str(root / "config")
os.environ["XDG_STATE_HOME"] = str(root / "state")
os.environ["PROCYON_RUNTIME_DIR"] = str(root / "run")

import procyon_worker.update_check as uc  # noqa: E402
import procyon_worker.worker_manager as wm  # noqa: E402

fails = 0


def check(name, got, want):
    global fails
    ok = got == want
    print(f"[{'OK ' if ok else 'XX '}] {name}: got={got!r} want={want!r}")
    fails += not ok


# --- no release lookup ---------------------------------------------------------------------------------
source = (REPO / "procyon_worker" / "update_check.py").read_text()
check("the module imports no network client", [w for w in ("urllib", "http.client", "socket") if w in source], [])
check("and names no URL", "://" in source, False)
check(
    "the upstream lookup is gone",
    [n for n in ("update_available", "latest_version", "upgrade_command") if hasattr(uc, n)],
    [],
)
check("the distribution is this fork's", uc.DIST, "procyon-worker")
pyproject = (REPO / "pyproject.toml").read_text()
check("and is the name the package is built under", f'name = "{uc.DIST}"' in pyproject, True)

# --- restart pending -----------------------------------------------------------------------------------
check("older running than installed", uc.restart_pending("0.16.0", "0.17.0"), True)
check("same version", uc.restart_pending("0.17.0", "0.17.0"), False)
check("unknown running version (launched before this was recorded)", uc.restart_pending(None, "0.17.0"), False)

# --- workers status -------------------------------------------------------------------------------------
config = root / "config" / "workers.toml"
config.parent.mkdir(parents=True, exist_ok=True)
config.write_text(
    'version = 1\n\n[[workers]]\nid = "a"\nenabled = true\n\n[[workers]]\nid = "b"\nenabled = true\n\n'
    '[[workers]]\nid = "c"\nenabled = false\n'
)
specs = wm.load_worker_specs(config)
item = {
    "id": "a",
    "actual": "waiting-quota",
    "desired": "running",
    "alive": True,
    "version": "0.16.0",
    "installed_version": "0.17.0",
    "restart_pending": True,
    "agent": "claude",
    "only": [],
    "sandbox": "host",
    "spec": specs[0].as_dict(),
}
lines = wm._worker_status_lines(config, [item], True, width=200)
check(
    "status flags the worker still on older code",
    any(line.startswith("a — ") and "running 0.16.0; restart to pick up 0.17.0" in line for line in lines),
    True,
)
lines = wm._worker_status_lines(config, [dict(item, restart_pending=False)], True, width=200)
check("nothing pending: no hint", any("restart to pick up" in x for x in lines), False)

# The snapshot judges restart-pending from the version recorded at launch.
state = wm.workers_state_dir()
state.mkdir(parents=True, exist_ok=True)
(state / "a.json").write_text(
    json.dumps(
        {
            "id": "a",
            "alive": True,
            "state": "running",
            "version": "0.0.1",
            "pid": os.getpid(),
            "wrapper_pid": os.getpid(),
            "host": wm.this_host(),
            "heartbeat_at": time.time(),
            "spec_hash": specs[0].fingerprint(),
        }
    )
)
real_wm_installed = wm.installed_version
real_runner = wm.runner_status
wm.installed_version = lambda: "0.17.0"
wm.runner_status = lambda wid: (
    json.loads((state / f"{wid}.json").read_text()) if (state / f"{wid}.json").exists() else {}
)
snap = {s["id"]: s for s in wm.worker_snapshots(specs)}
check("snapshot: live worker on 0.0.1, 0.17.0 installed", snap["a"]["restart_pending"], True)
check("snapshot: a worker that is not running is never pending", snap["b"]["restart_pending"], False)
wm.installed_version, wm.runner_status = real_wm_installed, real_runner

# --- restart --all ---------------------------------------------------------------------------------------
drained, restarted = [], []
wm.request_drain = lambda wid, restart: drained.append((wid, restart))
wm.ensure_manager = lambda cfg: None
wm.restart_worker = lambda cfg, wid: restarted.append(wid)


def run(**kw):
    """cmd_workers' return code, or the exit code a refused request dies with."""
    args = SimpleNamespace(
        workers_action="restart", config=config, worker_id=None, all_workers=False, after_round=False
    )
    for k, v in kw.items():
        setattr(args, k, v)
    try:
        return wm.cmd_workers(args)
    except SystemExit as exc:
        return "refused" if exc.code else 0


check(
    "restart --all --after-round: every enabled worker, gracefully",
    (run(all_workers=True, after_round=True), drained),
    (0, [("a", True), ("b", True)]),
)
check("restart --all: every enabled worker, at once", (run(all_workers=True), restarted), (0, ["a", "b"]))
drained.clear()
check("restart ID --after-round still works", (run(worker_id="b", after_round=True), drained), (0, [("b", True)]))
check("an id and --all together is refused", run(worker_id="a", all_workers=True), "refused")
check("neither an id nor --all is refused", run(), "refused")

print(f"\n{'PASS' if fails == 0 else f'FAIL ({fails})'}")
sys.exit(1 if fails else 0)
