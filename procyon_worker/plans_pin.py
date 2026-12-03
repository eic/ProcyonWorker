"""procyon_worker.plans_pin — is `plans.lock` behind the plans repository, and may a bump PR be opened?

`plans.lock` on `main` of the code repository pins the commit of the plans repository that the
analyses implement. An analysis cannot be implemented until the pin reaches a commit at which its
plan is `active`, and nothing but a pull request moves the pin, so the `bump` stage opens that pull
request when one is due. This module is the decision and the reads behind it; the round itself is
work_units.do_bump.

The rule (docs/upstream.md): open a bump PR when the pin is strictly behind `main` of the plans
repository and no open pull request has a head branch starting with `bump-plans/`. Anything else is
not a reason to author: a level pin, a pin that is not an ancestor of plans `main` (the pin moves
forward only, so that needs a human), an open bump PR of anyone's, or a read that failed. A failed
read aborts; it is never taken as "behind".
"""

from __future__ import annotations

import base64
import binascii
import json
import os
import re
import time
import tomllib
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

from .constants import BUMP_HEAD_PREFIX, PLANS, PLANS_BRANCH, PLANS_LOCK, PLANS_PIN_TTL, PROCYON

_COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
# A plan is `ProcyonAnalyses/<Area>/<AnalysisName>/analysis.yaml`; its status is a top-level key.
_PLAN_RE = re.compile(r"^ProcyonAnalyses/([^/]+)/[^/]+/analysis\.yaml$")
_ACTIVE_RE = re.compile(r"""^status:[ \t]*(['"]?)active\1[ \t]*(#.*)?$""", re.MULTILINE)
CACHE_NAME = "plans-pin.json"


class PlansPinError(Exception):
    """The pin, the plans head or their relation could not be established."""


@dataclass(frozen=True)
class PinState:
    """What was read: the commit `plans.lock` pins, the head of plans `main`, and how they relate."""

    pinned: str
    head: str
    relation: str  # "level" | "behind" (the pin is an ancestor of head) | "diverged"
    behind_by: int = 0


@dataclass(frozen=True)
class BumpDecision:
    author: bool  # open a bump PR now
    reason: str  # one line, for the log and the dashboard
    pinned: str = ""
    target: str = ""  # the commit to move the pin to; set only when author is True


def parse_plans_lock(text: str) -> str:
    """The commit a `plans.lock` pins. The file is TOML with exactly the keys `repository` and
    `commit`, the commit a full lowercase SHA-1: the format scripts/check_layout.py in the code
    repository enforces. Anything else is an error here too, and so is a pin on a repository other
    than the one this worker reads plans from."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise PlansPinError(f"{PLANS_LOCK} is not valid TOML: {e}") from None
    if set(data) != {"repository", "commit"}:
        raise PlansPinError(f"{PLANS_LOCK} must hold exactly `repository` and `commit` (found: {sorted(data)})")
    repository, commit = data["repository"], data["commit"]
    if not isinstance(repository, str) or repository.lower() != PLANS.lower():
        raise PlansPinError(f"{PLANS_LOCK} pins {repository!r}, but this worker reads plans from {PLANS}")
    if not isinstance(commit, str) or not _COMMIT_RE.match(commit):
        raise PlansPinError(f"{PLANS_LOCK} `commit` is not a full lowercase commit id: {commit!r}")
    return commit


def bump_branch(target: str, worker_id: str) -> str:
    """The head branch of the bump PR that moves the pin to `target`."""
    return f"{BUMP_HEAD_PREFIX}{target[:12]}-{worker_id}"


def open_bump_prs(heads: Sequence[tuple[int, str]]) -> list[int]:
    """The open pull requests, of anyone and drafts included, whose head branch is a bump branch.
    `heads` is (number, head branch) for every open pull request."""
    return sorted(number for number, ref in heads if (ref or "").startswith(BUMP_HEAD_PREFIX))


def decide(state: PinState | None, bump_prs: Sequence[int], error: str = "") -> BumpDecision:
    """Whether to open a bump PR. Pure: `state` is what read_state returned (None when it failed, with
    `error` saying how), `bump_prs` the open pull requests on a bump branch."""
    if bump_prs:
        shown = ", ".join(f"#{n}" for n in bump_prs)
        return BumpDecision(False, f"a bump PR is already open ({shown})")
    if state is None:
        return BumpDecision(False, f"could not tell whether {PLANS_LOCK} is behind ({error or 'no reason given'})")
    if state.relation == "level":
        return BumpDecision(
            False, f"{PLANS_LOCK} is level with {PLANS} {PLANS_BRANCH} ({state.head[:12]})", state.pinned
        )
    if state.relation == "behind":
        n = state.behind_by
        return BumpDecision(
            True,
            f"{PLANS_LOCK} pins {state.pinned[:12]}, {n} commit{'' if n == 1 else 's'} behind "
            f"{PLANS} {PLANS_BRANCH} ({state.head[:12]})",
            state.pinned,
            state.head,
        )
    return BumpDecision(
        False,
        f"{PLANS_LOCK} pins {state.pinned[:12]}, which is not an ancestor of {PLANS} {PLANS_BRANCH} "
        f"({state.head[:12]}); the pin moves forward only, so this needs a human",
        state.pinned,
    )


def _read_pinned(gh) -> str:
    """The commit `plans.lock` pins on main of the code repository. Raises PlansPinError."""
    raw = gh.api_jq(f"repos/{PROCYON}/contents/{PLANS_LOCK}?ref=main", ".content")
    if not raw:
        raise PlansPinError(f"could not read {PLANS_LOCK} on main of {PROCYON}")
    try:
        text = base64.b64decode(raw).decode()
    except (binascii.Error, UnicodeDecodeError, ValueError):
        raise PlansPinError(f"{PLANS_LOCK} on main of {PROCYON} did not decode") from None
    return parse_plans_lock(text)


def active_areas(gh) -> list[str] | None:
    """The areas that hold a plan whose `analysis.yaml` says `status: active` at the commit
    `plans.lock` pins, sorted. An authoring round may implement those plans and no others, so an area
    outside this list has nothing to author: `[]` means no plan is active at the pin.

    None when any read of GitHub fails or the listing is truncated. A failed read is never taken as
    "no active plan": the caller then falls back to every area and lets the agent, which reads the
    pinned plans itself, decide."""
    try:
        pinned = _read_pinned(gh)
    except PlansPinError:
        return None
    listing = gh.api_jq(
        f"repos/{PLANS}/git/trees/{pinned}?recursive=1",
        'if .truncated then error("truncated") else .tree[] | select(.type=="blob") | .path end',
    )
    if listing is None:
        return None
    areas: set[str] = set()
    for path in listing.splitlines():
        plan = _PLAN_RE.match(path)
        if plan is None or plan[1] in areas:
            continue
        raw = gh.api_jq(f"repos/{PLANS}/contents/{path}?ref={pinned}", ".content")
        if not raw:
            return None
        try:
            text = base64.b64decode(raw).decode()
        except (binascii.Error, UnicodeDecodeError, ValueError):
            return None
        if _ACTIVE_RE.search(text):
            areas.add(plan[1])
    return sorted(areas)


def _read_live(gh) -> PinState:
    """Three reads of GitHub; any that fails raises PlansPinError."""
    pinned = _read_pinned(gh)
    head = gh.api_jq(f"repos/{PLANS}/commits/{PLANS_BRANCH}", ".sha")
    if not head or not _COMMIT_RE.match(head):
        raise PlansPinError(f"could not read the head of {PLANS_BRANCH} of {PLANS}")
    if head == pinned:
        return PinState(pinned, head, "level")
    # base...head with the pin as base: `ahead` means plans main is ahead of the pin by ahead_by commits.
    compared = gh.api_jq(f"repos/{PLANS}/compare/{pinned}...{head}", "[.status, .ahead_by] | @json")
    try:
        status, ahead_by = json.loads(compared or "")
    except (TypeError, ValueError):
        raise PlansPinError(f"could not compare {pinned[:12]} with {PLANS_BRANCH} of {PLANS}") from None
    if status == "identical":
        return PinState(pinned, head, "level")
    if status == "ahead" and isinstance(ahead_by, int) and ahead_by > 0:
        return PinState(pinned, head, "behind", ahead_by)
    if status in ("behind", "diverged"):
        return PinState(pinned, head, "diverged")
    raise PlansPinError(f"unexpected comparison of {pinned[:12]} with {PLANS_BRANCH} of {PLANS}: {compared!r}")


def read_state(gh, cache_dir: Path | None = None, *, fresh: bool = False, now: float | None = None) -> PinState:
    """The pin's state, from `cache_dir` while a read younger than PLANS_PIN_TTL is there, else from
    GitHub (and cached). The survey runs every round and every few seconds under the dashboard, and
    the pin moves a few times a week, so it reads the cache; do_bump passes `fresh=True` before it
    spends a round, so a stale "behind" costs one declined candidate and never a duplicate bump PR.
    Raises PlansPinError when GitHub cannot be read; a failure is not cached."""
    stamp = time.time() if now is None else now
    cache = cache_dir / CACHE_NAME if cache_dir is not None else None
    if cache is not None and not fresh:
        try:
            record = json.loads(cache.read_text())
            checked = record.pop("checked_at")
            if isinstance(checked, (int, float)) and 0 <= stamp - checked < PLANS_PIN_TTL:
                return PinState(**record)
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            pass  # absent, torn or from another version: read GitHub
    state = _read_live(gh)
    if cache is not None:
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            tmp = cache.with_name(f".{cache.name}.{os.getpid()}.tmp")
            tmp.write_text(json.dumps({**asdict(state), "checked_at": stamp}))
            os.replace(tmp, cache)
        except OSError:
            pass  # the cache is an economy, not a requirement
    return state


def bump_decision(
    gh, heads: Sequence[tuple[int, str]], cache_dir: Path | None = None, *, fresh: bool = False
) -> BumpDecision:
    """decide() over the live (or cached) pin state. An open bump PR settles it without a read; a
    failed read is a decision not to author, carrying the reason."""
    bump_prs = open_bump_prs(heads)
    if bump_prs:
        return decide(None, bump_prs)
    try:
        state = read_state(gh, cache_dir, fresh=fresh)
    except PlansPinError as e:
        return decide(None, (), str(e))
    except Exception as e:  # noqa: BLE001 — anything unexpected in a read is still "could not tell", never "behind"
        return decide(None, (), f"{type(e).__name__}: {e}")
    return decide(state, ())
