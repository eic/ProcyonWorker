#!/usr/bin/env python3
"""The review model is the engine's business, except for Kiro's exact pin.

Authoring model overrides never reach a review. The upstream worker also forwarded
$PROCYON_REVIEW_CODEX_MODEL as `--codex-model`; the `procyon-review` command defines no such flag, so
nothing is forwarded for Codex here and the engine's own default and fallback stand. Kiro reviews
carry an exact `--kiro-model`, which the command does define.
"""

import os
import sys
import tempfile
import types
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
from procyon_worker import agents  # noqa: E402

fails = 0


def check(name, cond):
    global fails
    print(f"[{'OK ' if cond else 'XX '}] {name}")
    if not cond:
        fails += 1


# --- the pure decision helper -----------------------------------------------------------------------
k = agents._kiro_review_model
os.environ.pop("PROCYON_REVIEW_KIRO_MODEL", None)
os.environ["PROCYON_AUTHORING_KIRO_MODEL"] = "claude-opus-5"
check("Kiro review defaults to exact Sol", k("kiro") == "gpt-5.6-sol")
check("Kiro authoring override does not affect review", k("kiro") != "claude-opus-5")
check("non-Kiro review gets no Kiro model", k("codex") is None)
os.environ["PROCYON_REVIEW_KIRO_MODEL"] = "claude-opus-5"
check("Kiro review can explicitly select Opus", k("claude,kiro") == "claude-opus-5")

# --- end-to-end: the flag threads into the real review_in_bubble inner command ----------------------
captured = {}


def fake_run_in_bubble(w, target, prompt, opts, mounts=None, inner_cmd=None, cred_model=None):
    captured["inner"] = inner_cmd
    captured["cred"] = cred_model
    return 0


agents.run_in_bubble = fake_run_in_bubble
agents.fetch_ref = lambda repo, d: True  # no network
agents.me = lambda: "tester"  # no gh call

tmp = Path(tempfile.mkdtemp())
os.environ["PROCYON_REVIEW_ENGINE_DIR"] = str(tmp / "engine")  # skip the engine fetch
w = types.SimpleNamespace(cfg=types.SimpleNamespace(state=tmp / "state", store_dir=tmp / "store"))
opts = types.SimpleNamespace()

# (The bubble sandbox is refused before a round reaches this; the command it would run is kept, and
# kept free of flags the engine does not define.)
os.environ.pop("PROCYON_REVIEW_CODEX_MODEL", None)
agents.review_in_bubble(w, 470, "abc123", "codex", opts)
check("bubble: no --codex-model, engine default stands", "--codex-model" not in captured["inner"])
check("bubble: codex reviewer still seeds codex creds", captured["cred"] == "codex")

os.environ["PROCYON_REVIEW_CODEX_MODEL"] = "gpt-5.6-terra"
agents.review_in_bubble(w, 470, "abc123", "codex", opts)
check("bubble: the upstream variable is not forwarded", "--codex-model" not in captured["inner"])
check("bubble: no flag the engine removed", "--no-upstream" not in captured["inner"])

agents.review_in_bubble(w, 470, "abc123", "kiro", opts)
check("bubble: Kiro exact model is forwarded", "--kiro-model claude-opus-5" in captured["inner"])
check("bubble: Kiro reviewer seeds only Kiro creds", captured["cred"] == "kiro")
check("bubble: Kiro credential bootstrap is present", "kiro-auth.sqlite3" in captured["inner"])

os.environ.pop("PROCYON_REVIEW_ENGINE_DIR", None)
os.environ.pop("PROCYON_REVIEW_CODEX_MODEL", None)
os.environ.pop("PROCYON_AUTHORING_CODEX_MODEL", None)
os.environ.pop("PROCYON_REVIEW_KIRO_MODEL", None)
os.environ.pop("PROCYON_AUTHORING_KIRO_MODEL", None)
print(f"\n{'PASS' if not fails else 'FAIL'}: {fails} failure(s)")
sys.exit(1 if fails else 0)
