#!/usr/bin/env python3
"""The kept Bubble code after the Lake build-cache bootstrap was removed.

The sandbox is refused in this fork before any work (see tests/bubble_refused.py); this pins what the
kept code must still do so that it stays adaptable:

  1. ensure_bubble_home verifies Bubble's shared-cache overlay rather than trusting a sentinel: a
     failed setting command blocks the round, and a verified config needs no subprocess.
  2. A work round's container command is the agent itself, with no build bootstrap and no cache
     capability; a review/probe command is passed through as given.

Exit 0 = the contract agrees; 1 = a mismatch.
"""

import contextlib
import io
import os
import shutil
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import procyon_worker as tc

fails = 0


def check(name, ok):
    global fails
    fails += not ok
    print(f"[{'OK ' if ok else 'XX '}] {name}")


# Cache isolation is load-bearing: a failed Bubble setting command must not leave a sentinel that makes
# later rounds assume overlay mode. Conversely, an already-verified config needs no subprocess.
cache_home = Path(tempfile.mkdtemp())
saved_bubble_cmd = tc.agents.bubble_cmd
old_bubble_home = os.environ.get("PROCYON_BUBBLE_HOME")
os.environ["PROCYON_BUBBLE_HOME"] = str(cache_home)
cache_cfg = SimpleNamespace(home=cache_home, wid="cache-test")
try:
    tc.agents.bubble_cmd = lambda: ["false"]
    try:
        tc.ensure_bubble_home(cache_cfg)
        blocked = False
    except tc.Die:
        blocked = True
    check("failed overlay configuration blocks the round", blocked)
    check("failed overlay configuration writes no trust sentinel", not (cache_home / ".worker-init").exists())

    (cache_home / "config.toml").write_text('[security]\nshared_cache = "overlay"\n')
    tc.agents.bubble_cmd = lambda: (_ for _ in ()).throw(AssertionError("unexpected Bubble subprocess"))
    env = tc.ensure_bubble_home(cache_cfg)
    check("verified overlay configuration is accepted directly", env["BUBBLE_HOME"] == str(cache_home))
finally:
    tc.agents.bubble_cmd = saved_bubble_cmd
    if old_bubble_home is None:
        os.environ.pop("PROCYON_BUBBLE_HOME", None)
    else:
        os.environ["PROCYON_BUBBLE_HOME"] = old_bubble_home
    shutil.rmtree(cache_home, ignore_errors=True)


# Exercise run_in_bubble through its no-side-effect echo path. The normal credential mirror/model launch
# happens after this early return.
tmp = Path(tempfile.mkdtemp())
cfg = SimpleNamespace(
    state=tmp / "state",
    home=tmp / "home",
    wid="cache-test",
    logdir=tmp / "logs",
)
w = SimpleNamespace(cfg=cfg)
opts = SimpleNamespace(work_model="claude")
saved_home = tc.agents.ensure_bubble_home
saved_pop = tc.agents._bubble_pop
tc.agents.ensure_bubble_home = lambda _cfg: dict(os.environ)
tc.agents._bubble_pop = lambda _cfg, _env: None
os.environ["PROCYON_AGENT_ECHO"] = "1"
try:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        rc = tc.run_in_bubble(w, tc.PROCYON, "PROMPT", opts)
    work_argv = out.getvalue()
    check("work echo succeeds", rc == 0)
    check("work round runs the agent on the staged prompt", "/opt/round/prompt.txt" in work_argv)
    check("work round has the wrappers first on PATH", "env PATH=/opt/round:$PATH" in work_argv)
    check("work round asks for no cache capability", "--lake-cache-service" not in work_argv)
    check("work round exposes no extra domain", "--allow-domain" not in work_argv)
    check("work round runs no build bootstrap", "lake" not in work_argv)

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        rc = tc.run_in_bubble(w, tc.PROCYON, "", opts, inner_cmd="true", cred_model="claude")
    review_argv = out.getvalue()
    check("review/probe echo succeeds", rc == 0)
    check("review/probe command is passed through", "--command 'env PATH=/opt/round:$PATH true'" in review_argv)
finally:
    os.environ.pop("PROCYON_AGENT_ECHO", None)
    tc.agents.ensure_bubble_home = saved_home
    tc.agents._bubble_pop = saved_pop
    shutil.rmtree(tmp, ignore_errors=True)

print(f"\n{'PASS' if not fails else 'FAIL'}: {fails} mismatch(es)")
sys.exit(1 if fails else 0)
