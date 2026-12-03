#!/usr/bin/env python3
"""A host review posts its scoreboard to the PR, and that is all of it: there is no archive.

Upstream, a posted review was followed by a push of its records to the project's data repository,
and this suite held that an archive outage could not turn a posted review into failed work. Procyon
has no data repository and its engine archives nothing unless asked to, so `_sync_review_outbox` is
a no-op. What is held here now:

  - the engine is invoked with exactly the flags the `procyon-review` command defines;
  - a posted review clears the PR's error streak and busts the scoreboard cache;
  - an engine error is charged to the PR;
  - `_sync_review_outbox` returns 0, runs nothing and leaves a store alone.

This test drives do_review with a minimal fake Worker and the engine stubbed, so it needs no
network and no real store. Exit 0 = every case agrees; 1 = a mismatch.
"""

import os
import sys
import tempfile
import types
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import procyon_worker as tc

wu = tc.work_units
fails = 0


def check(name, got, want):
    global fails
    ok = got == want
    fails += not ok
    print(f"[{'OK ' if ok else 'XX '}] {name}: got {got!r} want {want!r}")


class FakeCounters:
    """Just the read/write/incr surface do_review uses, over an in-memory dict."""

    def __init__(self):
        self.d = {}

    def read(self, name):
        return self.d.get(name, 0)

    def write(self, name, value):
        self.d[name] = value

    def incr(self, name):
        self.d[name] = self.read(name) + 1
        return self.d[name]


class FakeRS:
    def __init__(self):
        self.busted = []

    def review_rounds(self, pr, counters):
        return 0

    def bust(self, pr):
        self.busted.append(pr)


class FakeGH:
    pass


_tmp = tempfile.TemporaryDirectory()


class FakeCfg:
    wid = "test"
    state = Path(_tmp.name) / "state"
    store_dir = Path("/tmp/does-not-matter/store")
    logdir = Path("/tmp/does-not-matter/logs")


class FakeWorker:
    def __init__(self):
        self.counters = FakeCounters()
        self.rs = FakeRS()
        self.gh = FakeGH()
        self.cfg = FakeCfg()


def opts(work_model="codex"):
    return tc.RoundOpts(only=["review"], agent=work_model, work_model=work_model, sandbox_host=True, dry_run=False)


# Flags of the `procyon-review` command, from its --help (runner/cli.py in the review repository), with
# whether each takes a value. The worker may pass only these: argparse exits 2 on any other, which the
# worker would read as a review error and charge to the PR.
ENGINE_FLAGS = {
    "--repo": True,
    "--plans-repo": True,
    "--rubrics": True,
    "--mode": True,
    "--auth": True,
    "--post": False,
    "--reviewer": True,
    "--claude-model": True,
    "--agy-model": True,
    "--kiro-model": True,
    "--plans-dir": True,
    "--repo-dir": True,
    "--local": True,
    "--workdir": True,
    "--keep": False,
    "--store": True,
    "--fresh": False,
    "--expect-head": True,
    "--archive": False,
    "--no-archive": False,
    "--no-sync": False,
    "--sync-only": False,
    "--data-repo": True,
    "--submitted-by": True,
    "--data-dir": True,
    "--shadow": False,
    "--label": True,
    "--rubrics-sha": True,
    "--no-coordinate": False,
    "--max-rounds-per-day": True,
}


def engine_flags(argv):
    """The flags in an engine argv (after the command and the PR number), skipping flag values."""
    rest = argv[argv.index("procyon-review") + 2 :]
    flags, i = [], 0
    while i < len(rest):
        flags.append(rest[i])
        i += 2 if ENGINE_FLAGS.get(rest[i]) else 1
    return flags


# Stub the engine (posts fine, rc=0) and the module-level helpers do_review calls on the host path.
warns = []
argvs = []
ran = []
_saved = {k: getattr(wu, k) for k in ("run_to_logfile", "warn_red", "me", "log")}
_saved_subprocess_run = wu.subprocess.run


def engine(rc):
    def run(argv, logf, label, **_k):
        argvs.append(argv)
        return rc

    return run


wu.run_to_logfile = engine(0)  # the review engine posts successfully
wu.warn_red = lambda msg: warns.append(msg)
wu.me = lambda: "alice"

CAND = tc.Candidate(726, "deadbeef", "build-green")

try:
    # 1) the invocation: the engine from the review repository, and only flags it defines.
    os.environ["PROCYON_REVIEW_CODEX_MODEL"] = "some-model"  # an upstream setting: not forwarded here
    w = FakeWorker()
    rc = wu.do_review(w, None, CAND, opts(), bubble=False)
    os.environ.pop("PROCYON_REVIEW_CODEX_MODEL")
    argv = argvs[-1]
    check(
        "the engine is run through uvx from the review repository",
        argv[:5],
        ["uvx", "--from", f"git+https://github.com/{tc.REVIEW}", "procyon-review", "726"],
    )
    check("every flag passed is one the engine defines", [f for f in engine_flags(argv) if f not in ENGINE_FLAGS], [])
    check(
        "the flags are the upstream worker's, minus the one the engine never defined",
        engine_flags(argv),
        ["--store", "--post", "--no-sync", "--reviewer", "--expect-head", "--max-rounds-per-day", "--submitted-by"],
    )
    check("no archive is requested", "--archive" in argv, False)
    check("the head under review is pinned", argv[argv.index("--expect-head") + 1], "deadbeef")
    kiro = FakeWorker()
    wu.do_review(kiro, None, CAND, opts("kiro"), bubble=False)
    check("a Kiro review still carries its exact model", "--kiro-model" in engine_flags(argvs[-1]), True)

    # 2) the engine posts -> errkey reset to 0, ledger busted, no warning. A prior error streak is
    #    CLEARED on post, so a single later engine error cannot combine with it to hit the cap.
    w = FakeWorker()
    w.counters.write("review-err-726", 2)
    warns.clear()
    rc = wu.do_review(w, None, CAND, opts(), bubble=False)
    check("posted -> rc 0", rc, 0)
    check("posted -> errkey reset to 0", w.counters.read("review-err-726"), 0)
    check("posted -> ledger busted", w.rs.busted, [726])
    check("posted -> no red warning", len(warns), 0)
    wu.run_to_logfile = engine(4)  # now the engine genuinely errors (no verdict posted)
    wu.do_review(w, None, CAND, opts(), bubble=False)
    check("reset-on-post -> later engine error starts a fresh streak (1, not 3)", w.counters.read("review-err-726"), 1)

    # 3) the engine ITSELF errors (rc!=0) -> that IS per-PR, so the errkey is bumped. Any status
    # EXCEPT REVIEW_PROVIDER_DOWN_EXIT, which the engine reserves for "the provider is unusable and I
    # posted nothing" and which do_review treats as machine-wide (tests/review_provider_down.py).
    w = FakeWorker()
    w.counters.write("review-err-726", 2)
    warns.clear()
    rc = wu.do_review(w, None, CAND, opts(), bubble=False)
    check("engine errors -> rc propagated", rc, 4)
    check("engine errors -> errkey bumped to 3", w.counters.read("review-err-726"), 3)

    # 4) there is no archive: the sync is a no-op that runs nothing, whatever a store holds.
    store = Path(_tmp.name) / "store"
    outbox = store / "outbox"
    outbox.mkdir(parents=True)
    (outbox / "record.json").write_text("{}")
    logs = []
    wu.log = lambda msg: logs.append(msg)
    wu.subprocess.run = lambda *a, **k: ran.append(a) or types.SimpleNamespace(returncode=1, stdout="", stderr="")
    w = FakeWorker()
    w.cfg = types.SimpleNamespace(store_dir=store, logdir=Path(_tmp.name) / "logs")
    check("the archive sync returns 0", wu._sync_review_outbox(w, 726), 0)
    check("it runs no command", ran, [])
    check("it logs nothing", logs, [])
    check("it leaves a store's files alone", (outbox / "record.json").read_text(), "{}")
finally:
    wu.subprocess.run = _saved_subprocess_run
    for k, v in _saved.items():
        setattr(wu, k, v)
    _tmp.cleanup()

print(f"\n{'PASS' if not fails else 'FAIL'}: {fails} mismatch(es)")
sys.exit(1 if fails else 0)
