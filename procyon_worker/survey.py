"""procyon_worker.survey — classify every open PR per work-kind into the read-only Survey that the
picker, `status`, and the TUI all consume."""

from __future__ import annotations

import json
import math
import random
import re
import time
from dataclasses import dataclass, field
from datetime import UTC
from pathlib import Path

from .config import Config, analysis_only, analysis_skip, log
from .constants import (
    AUTO_STAGES,
    BUMP_HEAD_PREFIX,
    CONTEST_CLAIM_TTL,
    MAX_BUMP_ATTEMPTS,
    MAX_BUMP_AUTHOR_ERRORS,
    MAX_BUMP_PR_ATTEMPTS,
    MAX_CI_ATTEMPTS,
    MAX_CI_PR_ATTEMPTS,
    MAX_FIX_ATTEMPTS,
    MAX_OPEN_PRS,
    MAX_REBASE_ATTEMPTS,
    MAX_REVIEW_CONTESTS,
    MAX_REVIEW_CONTESTS_PER_RUBRIC,
    MAX_REVIEW_ERRORS,
    PROCYON,
    PROCYON_OWNER,
    REVIEW_AFFINITY_GRACE_S,
    REVIEW_AGE_CAP_S,
    REVIEW_AGE_SCALE_S,
    REVIEW_DAILY_CAP,
    STATUS_LABELS,
)
from .github import GitHub, GitHubError, _parse_iso8601, can_push, me, tracker_repo
from .plans_pin import bump_decision
from .review_state import Meta, ReviewState

# ============================================================================
# Counters — state/<wid>/... single-integer counter files.
# ============================================================================


class Counters:
    def __init__(self, cfg: Config):
        self.state = cfg.state

    def read(self, name: str) -> int:
        try:
            txt = (self.state / name).read_text().strip()
        except OSError:
            return 0
        return int(txt) if txt.isdigit() else 0

    def write(self, name: str, value: int) -> None:
        self.state.mkdir(parents=True, exist_ok=True)
        (self.state / name).write_text(str(value))

    def incr(self, name: str) -> int:
        v = self.read(name) + 1
        self.write(name, v)
        return v


# ============================================================================
# Survey — the shared read-only core. Classifies all open PRs per work-kind
# without acting. The picker, `status`, and the TUI all consume this one object.
# ============================================================================

BUILD_FAIL = {"FAILURE", "ERROR", "TIMED_OUT", "CANCELLED", "STARTUP_FAILURE", "ACTION_REQUIRED"}

# The checks of a head that decide whether it is green. The code repository's `ci` workflow reports
# them as check runs: `build` (lint, tests, layout and the plans pin), `analyses` (which analyses
# exist), and one `reproduce (<Area>/<AnalysisName>)` per implemented analysis, or a single skipped
# `reproduce` when there is none.
BUILD_CHECK = "build"
ANALYSES_CHECK = "analyses"
REPRODUCE_CHECK = "reproduce"
# Conclusions of a gating check other than `build` that are not a failure and not a wait.
_CHECK_NOT_RUN = {"SKIPPED", "NEUTRAL"}


def gating_check(name: str) -> bool:
    """Is `name` one of the checks the build signal reads?"""
    return name in (BUILD_CHECK, ANALYSES_CHECK, REPRODUCE_CHECK) or name.startswith(f"{REPRODUCE_CHECK} (")


def build_signal(rollup: list, *, truncated: bool = False) -> tuple[bool, bool, int | None]:
    """(build_success, build_failed, build_status_at) of a head, from GitHub's checks on it.

    `rollup` is the head's statusCheckRollup in `gh --json` shape. Only the gating checks are read;
    a check run by its `conclusion` (none yet = still running) and a commit status by its `state`,
    told apart by `__typename` and, where an older `gh` omits it, by their disjoint keys. This is
    how the review engine reads the same list (`runner/checks.py` in the review repository).

      failed   any gating entry concluded in BUILD_FAIL. One red `reproduce` is enough: its
               analysis's committed tables are not what the code produces.
      success  a `build` entry exists, every `build` entry is SUCCESS, and every other gating entry
               is SUCCESS or was not run (the skipped `reproduce` of a repository with no analysis).
      neither  anything else: no `build` yet, a gating check still running, or a state this does
               not know. The head waits; a verdict is never invented from nothing.

    `truncated` says GitHub held more checks than were fetched; an unseen check could be the red
    one, so such a head is never called green. The timestamp is the latest completion among the
    gating entries: the moment the head became green, when it is."""
    states: list[tuple[str, str]] = []
    stamps: list[int] = []
    for c in rollup or []:
        if not isinstance(c, dict):
            continue
        kind = c.get("__typename")
        is_status = kind == "StatusContext" or (kind is None and c.get("context") is not None)
        name = c.get("context") if is_status else c.get("name")
        if not isinstance(name, str) or not gating_check(name):
            continue
        if is_status:
            state, at = c.get("state"), c.get("startedAt")  # gh spells a status's createdAt `startedAt`
        else:
            state, at = c.get("conclusion"), c.get("completedAt")
        states.append((name, state.upper() if isinstance(state, str) and state else "PENDING"))
        stamp = _parse_iso8601(at)
        if stamp is not None:
            stamps.append(stamp)
    failed = any(state in BUILD_FAIL for _, state in states)
    success = (
        not truncated
        and any(name == BUILD_CHECK for name, _ in states)
        and all(state == "SUCCESS" or (name != BUILD_CHECK and state in _CHECK_NOT_RUN) for name, state in states)
    )
    return success, failed, max(stamps, default=None)


TARGET_MARKER_RE = re.compile(r"<!--procyon-target:v1 (\{[^}]*\})-->")

TARGET_ID_RE = re.compile(r'"id"\s*:\s*"([^"]+)"')

# A PR description says with this marker that its open review findings wait on an issue of the
# tracker (README of the tracker repository): `<!--procyon-blocked-on:v1 {"issue":"<owner>/<repo>#<n>"}-->`.
BLOCKED_ON_RE = re.compile(r"<!--procyon-blocked-on:v1 (\{[^}]*\})-->")
_ISSUE_REF_RE = re.compile(r"([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)#([1-9][0-9]*)")
# Who, besides a PR's author, a review finding can need (the `needs` map of the scoreboard meta).
NON_AUTHOR_OWNERS = ("plan", "stack", "input", "environment", "framework")

# The standalone attribution line every PR description carries (AGENTS.md of the code repository):
# `Analysis: <Area>/<AnalysisName>`, or `Analysis: none` for work that serves no single plan.
ANALYSIS_LINE_RE = re.compile(r"^[ \t]*Analysis:[ \t]*(\S+)[ \t]*\r?$", re.M)
_PLAN_ID_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9_.-]*)/[A-Za-z0-9][A-Za-z0-9_.-]*$")


def plan_area(plan_id: str) -> str | None:
    """The area of a plan id `<Area>/<AnalysisName>`: the part before the slash. None if it is not
    a plan id."""
    m = _PLAN_ID_RE.match(plan_id) if isinstance(plan_id, str) else None
    return m.group(1) if m else None


def target_marker_focuses(body: str) -> tuple[str, ...]:
    """The areas of the plans named by the target markers in a PR body. A marker's `analysis` is a
    plan id, `<Area>/<AnalysisName>` (COORDINATION.md §4); its area is the part before the slash."""
    focuses: set[str] = set()
    for match in TARGET_MARKER_RE.finditer(body or ""):
        try:
            area = plan_area(json.loads(match.group(1)).get("analysis"))
        except (AttributeError, TypeError, ValueError):
            continue
        if area:
            focuses.add(area)
    return tuple(sorted(focuses))


def blocked_on_refs(body: str) -> tuple[tuple[str, int], ...]:
    """The issues a PR body's blocked-on markers name, as (repository, number), in order, once each."""
    refs: list[tuple[str, int]] = []
    for match in BLOCKED_ON_RE.finditer(body or ""):
        try:
            issue = json.loads(match.group(1)).get("issue")
        except (AttributeError, ValueError):
            continue
        ref = _ISSUE_REF_RE.fullmatch(issue) if isinstance(issue, str) else None
        if ref and (ref.group(1), int(ref.group(2))) not in refs:
            refs.append((ref.group(1), int(ref.group(2))))
    return tuple(refs)


def findings_need(meta: Meta) -> list[str]:
    """Whom the open findings need, when none of them is the author's to fix: the owners other than
    `author` that the scoreboard's `needs` map names, provided EVERY rubric holding an adverse verdict
    has an entry and no entry names the author. Otherwise [] — an author-owned finding, or a rubric
    that names no owner (an older engine, a verdict without findings), keeps the PR the author's."""
    states = meta.data.get("states") or {}
    needs = meta.data.get("needs") or {}
    adverse = [r for r, v in states.items() if v in ("blocking_request", "blocking_block")]
    if not adverse or not isinstance(needs, dict):
        return []
    owners: set[str] = set()
    for rubric in adverse:
        named = needs.get(rubric)
        if not isinstance(named, list) or not named or not set(named) <= set(NON_AUTHOR_OWNERS):
            return []
        owners.update(named)
    return [owner for owner in NON_AUTHOR_OWNERS if owner in owners]


def parked_reason(gh: GitHub, blocked_on: tuple[tuple[str, int], ...], meta: Meta) -> str:
    """Why a fix round would be wasted on this PR, or "" when one is not.

    A PR is parked when none of its open findings is its author's to fix (findings_need) AND its
    description links an open issue of the tracker for them. Both halves matter: the first comes from
    the reviewers, so an author cannot park a PR by filing an issue; the second means the matter is
    filed, so a PR with nothing filed yet still gets the one round that files it. A closed issue
    unparks the PR: either the fix is active, and the next head will say so, or it was declined, and
    the author has to act after all. An issue that cannot be read parks it for this round only."""
    owners = findings_need(meta)
    tracker = tracker_repo().lower()
    refs = [(repo, number) for repo, number in blocked_on if repo.lower() == tracker]
    if not owners or not refs:
        return ""
    still_open = []
    for repo, number in refs:
        state = gh.issue_state(repo, number)
        if state is None:
            return f"could not read {repo}#{number}, which this PR says it is blocked on — will retry next round"
        if state == "open":
            still_open.append(f"{repo}#{number}")
    if not still_open:
        return ""
    return (
        f"every open finding needs {', '.join(owners)}, not the author; blocked on {', '.join(still_open)}"
        " — parked until the head changes or the issue closes"
    )


def analysis_line_area(body: str) -> str | None:
    """What a PR body's `Analysis:` line says about its area: the area of the plan it names, "" for
    `Analysis: none`, and None when there is no such line or it names nothing recognisable (so the
    caller falls back to the markers). Several lines must agree, or the answer is None."""
    found: set[str] = set()
    for value in ANALYSIS_LINE_RE.findall(body or ""):
        if value == "none":
            found.add("")
            continue
        area = plan_area(value)
        if area is None:
            return None
        found.add(area)
    return found.pop() if len(found) == 1 else None


@dataclass(frozen=True)
class PRInfo:
    number: int
    head_oid: str
    head_ref: str
    head_owner: str
    head_repo: str
    is_draft: bool
    mergeable: str  # MERGEABLE | CONFLICTING | UNKNOWN
    author: str
    build_success: bool
    build_failed: bool
    author_is_bot: bool = False  # a GitHub App / bot author (e.g. the review bot's bump PRs)
    title: str = ""
    target_focuses: tuple[str, ...] = ()  # areas of the plans its target markers name
    # The area its `Analysis:` line declares: "" for `Analysis: none`, None when the body has no
    # readable line (see analysis_line_area).
    analysis_area: str | None = None
    # The issues its description says it is blocked on (blocked_on_refs): (repository, number).
    blocked_on: tuple[tuple[str, int], ...] = ()
    labels: tuple[str, ...] = ()  # label names carried by the PR (the status pipeline)
    # When the last gating check of THIS head completed (epoch seconds), i.e. the instant the PR
    # became reviewable — so "awaiting review since" is exactly this, and a new push resets it with
    # the head's new checks. None when no gating check carries a readable timestamp. Read off the
    # rollup we already fetch, so it costs no extra GitHub call.
    build_status_at: int | None = None
    # GitHub's own clock on the PR, carried so ReviewState can tell whether anything about it has
    # changed since it last read its comments (see ReviewState.observe). Free in the query we already
    # make; "" when unknown, which reads as "cannot tell" and falls back to the plain TTL.
    updated_at: str = ""

    @staticmethod
    def from_json(d: dict) -> PRInfo:
        head_owner = (d.get("headRepositoryOwner") or {}).get("login", "")
        build_success, build_failed, build_status_at = build_signal(
            d.get("statusCheckRollup") or [], truncated=bool(d.get("checksTruncated"))
        )
        body = d.get("body") or ""
        return PRInfo(
            number=d["number"],
            title=d.get("title", ""),
            target_focuses=target_marker_focuses(body),
            analysis_area=analysis_line_area(body),
            blocked_on=blocked_on_refs(body),
            head_oid=d.get("headRefOid", ""),
            head_ref=d.get("headRefName", ""),
            head_owner=head_owner,
            head_repo=(d.get("headRepository") or {}).get("name", ""),
            is_draft=bool(d.get("isDraft")),
            mergeable=d.get("mergeable", "UNKNOWN"),
            author=(d.get("author") or {}).get("login", ""),
            author_is_bot=bool((d.get("author") or {}).get("is_bot")),
            build_success=build_success,
            build_failed=build_failed,
            labels=tuple((lb.get("name") or "") for lb in (d.get("labels") or [])),
            build_status_at=build_status_at,
            updated_at=str(d.get("updatedAt") or ""),
        )


@dataclass
class Candidate:
    pr: int
    head: str
    reason: str = ""
    attempts: int = 0
    budget: int = 0
    contest: str = ""  # set to the contested rubric when this is an author-contest re-review
    contest_reply_id: int = 0  # the review-comment id of the contesting reply (the 👀 claim anchor)
    ready_at: int | None = None  # when this exact review unit became actionable
    preferred_reviewer: str = ""  # latest scoreboard publisher; gets a short first refusal


@dataclass
class WorkKind:
    name: str
    actionable: list[Candidate] = field(default_factory=list)
    suppressed: list[Candidate] = field(default_factory=list)

    @property
    def count(self) -> int:
        return len(self.actionable)


@dataclass
class Survey:
    worker_id: str
    open_prs: list[PRInfo] = field(default_factory=list)
    n_open_nondraft: int = 0
    n_reviewable: int = 0
    # Open non-draft PRs bucketed by the STATUS_LABELS pipeline, in that fixed order: (label, total,
    # mine) where `mine` is the subset authored by the worker's own GitHub identity. Drives the
    # per-round "open PRs" line; a zero bucket is still listed so the columns line up round to round.
    status_labels: list[tuple[str, int, int]] = field(default_factory=list)
    # Open non-draft PRs carrying NONE of the STATUS_LABELS — normally zero (CI keeps every PR
    # labelled). Surfaced on the line only when nonzero, so a stalled labeller (which would otherwise
    # drain every bucket to zero and read as "no open PRs") shows up instead of vanishing.
    n_status_unlabeled: int = 0
    rebaseable: WorkKind = field(default_factory=lambda: WorkKind("rebase"))
    reviewable: WorkKind = field(default_factory=lambda: WorkKind("review"))
    needs_fix: WorkKind = field(default_factory=lambda: WorkKind("fix"))
    red_ci: WorkKind = field(default_factory=lambda: WorkKind("fix-ci"))
    # Our red bump-plans PRs to repair, or one pr=0 candidate (head = the commit to pin) when the bump
    # PR is still to be opened. bump_note says where the pin stands when there is neither.
    bump: WorkKind = field(default_factory=lambda: WorkKind("bump"))
    bump_note: str = ""
    analysis_only: str = ""
    analysis_skip: list[str] = field(default_factory=list)
    # This is deliberately scoped by analysis_only/analysis_skip: authoring backpressure in a focused
    # run is the number of our open, non-draft analysis PRs that belong to that run's selected areas,
    # not the number of every PR we have open across the project.
    n_mine_open: int = 0
    analysis_backpressure: bool = False
    next_auto_stage: str | None = None
    github_failed: bool = False
    errors: list[str] = field(default_factory=list)
    # PRs whose review keeps ERRORING (engine can't post a verdict) past MAX_REVIEW_ERRORS: the worker
    # can't review them and CI's round cap can't catch them (rounds never advance), so each round
    # escalates — a loud warning + a tracking issue — rather than stranding them silently.
    review_stuck: list[int] = field(default_factory=list)
    # Heads a peer reviewer is actively reviewing right now (an unexpired in-progress marker on the
    # exact head). Skipped this round so the worker neither pays the engine's launch cost just to have
    # it skip nor busy-loops on the one PR a peer holds. (pr, providers) for a one-line status note.
    review_inflight: list[tuple[int, str]] = field(default_factory=list)
    # PRs at the engine's per-PR daily review cap (REVIEW_DAILY_CAP rounds today in this worker's local
    # ledger). Skipped this round — reviewing them would only make the engine clone repos then refuse,
    # which is the tight loop we hit. (pr, "n/cap") for a one-line status note; resets at 00:00 UTC.
    review_capped: list[tuple[int, str]] = field(default_factory=list)
    # Tended PRs that are NOT actionable for `fix`, each with a one-line reason (awaiting first review,
    # head moved since review, reviews all green, fix attempts spent, or a transient fetch failure). A
    # fix-focused worker logs these so it explains its idleness instead of sitting on a bare "no eligible
    # work" — reviews are async, so a one-shot `work --only fix` right after opening a PR commonly finds
    # the scoreboard not yet posted. (pr, reason) for a one-line status note.
    fix_waiting: list[tuple[int, str]] = field(default_factory=list)

    def __post_init__(self) -> None:
        # Retained only so the TUI's live analysis dials can rescope without another GitHub fetch.
        # This is intentionally not a dataclass field: `status --json` uses asdict() and should not
        # duplicate the worker's PRs in its public payload.
        self._mine_open_prs: list[PRInfo] = []
        # pr -> why the (undocumented) review throttles removed it from THIS round's queue. Also not a
        # dataclass field, and for a second reason beyond the payload: it is a property of one round's
        # options, not of the survey, so `status` and the dashboard must never report it. It exists so
        # a `--pr` round can explain a target the throttles took, instead of reporting the survey found
        # it no work.
        self._review_throttled: dict[int, str] = {}

    def kind(self, name: str) -> WorkKind:
        return {
            "rebase": self.rebaseable,
            "review": self.reviewable,
            "fix": self.needs_fix,
            "fix-ci": self.red_ci,
            "bump": self.bump,
        }[name]

    def rescope_analysis(self) -> None:
        """Recompute authoring pressure after analysis-only/skip changes, including live TUI dials."""
        self.n_mine_open = analysis_open_count(self._mine_open_prs, self.analysis_only, self.analysis_skip)
        self.analysis_backpressure = self.n_mine_open >= MAX_OPEN_PRS
        self.next_auto_stage = _next_auto_stage(self)

    def status_label_line(self) -> str:
        """One-line breakdown of open non-draft PRs by status label: 'N label (M mine), N label (M),
        ...'. Each entry pairs the total carrying that label with the subset the worker itself authored;
        the first entry spells out 'mine' so the trailing parenthesized numbers read unambiguously. A
        PR may carry several status labels (counted in each), so the totals need not sum to the PR
        count; a nonzero unlabeled tail flags PRs the labeller missed."""
        parts = []
        for i, (label, total, mine) in enumerate(self.status_labels):
            parts.append(f"{total} {label} ({mine} mine)" if i == 0 else f"{total} {label} ({mine})")
        if self.n_status_unlabeled:
            parts.append(f"{self.n_status_unlabeled} unlabeled")
        return ", ".join(parts)


def _review_rounds_today(store_dir: Path, pr: int) -> int | None:
    """Count this PR's review rounds recorded TODAY (UTC) in the worker's LOCAL engine ledger — the exact
    quantity the engine caps at REVIEW_DAILY_CAP (mirrors review.py's today()-prefixed count over
    prs.<pr>.rounds). Returns 0 when the ledger or PR entry is simply absent (a never-reviewed PR is
    reviewable). Returns None — a fail-CLOSED sentinel the caller treats as 'skip' — when the ledger
    exists but can't be read/parsed, so a torn file can never silently re-enable the capped-PR tight loop."""
    led = store_dir / "ledger.json"
    if not led.exists():
        return 0
    try:
        d = json.loads(led.read_text())
    except (OSError, ValueError):
        log(f"review cap: cannot read {led} — skipping review this round (fail-closed)")
        return None
    from datetime import datetime

    today = datetime.now(UTC).strftime("%Y-%m-%d")
    rounds = (((d.get("prs") or {}).get(str(pr)) or {}).get("rounds")) or []
    return sum(1 for r in rounds if isinstance(r, dict) and (r.get("ts") or "").startswith(today))


def bucket_status_labels(nondraft: list[PRInfo], me_login: str) -> tuple[list[tuple[str, int, int]], int]:
    """Bucket open non-draft PRs by the STATUS_LABELS pipeline (fixed order). Returns
    (buckets, unlabeled) where each bucket is (label, total, mine) — total carrying that label, and the
    subset authored by `me_login` — and `unlabeled` counts PRs with none of the status labels. A PR
    with several status labels is counted in each bucket, so the totals need not partition the PRs.
    Shared by survey() and its test so there is one bucketing rule, not two."""
    buckets = [
        (
            label,
            sum(1 for p in nondraft if label in p.labels),
            sum(1 for p in nondraft if label in p.labels and p.author == me_login),
        )
        for label in STATUS_LABELS
    ]
    unlabeled = sum(1 for p in nondraft if not any(label in p.labels for label in STATUS_LABELS))
    return buckets, unlabeled


def analysis_open_count(prs: list[PRInfo], only: str, skip: list[str]) -> int:
    """Count open analysis PRs in the current authoring scope.

    ``only`` is the survey's normalized value: a concrete area, ``auto`` (a random eligible area
    will be selected later), or ``any`` (all eligible areas). For a concrete area, only a PR of that
    area counts, and --analysis-only wins over an overlapping skip.

    A PR's area is what its description says: the `Analysis: <Area>/<AnalysisName>` line names the
    plan, and the area is the part before the slash. `Analysis: none` is not analysis work and
    counts in no scope (a `plans.lock` bump, work on the shared library). A body without a readable
    line falls back to the areas of its target markers. A PR that declares nothing but sits on an
    ``analysis/`` branch is analysis work of unknown area and counts in every scope, so the safety
    limit cannot fail open. A PR is counted once.
    """

    def focuses(p: PRInfo) -> set[str] | None:
        if p.analysis_area is not None:
            return {p.analysis_area} if p.analysis_area else set()
        if p.target_focuses:
            return set(p.target_focuses)
        if p.head_ref.startswith("analysis/"):
            return None  # analysis work whose area is unknown: count conservatively in every scope
        return set()

    if only not in ("", "any", "auto"):
        return sum((areas := focuses(p)) is None or only in areas for p in prs)

    skipped = set(skip)
    return sum((areas := focuses(p)) is None or bool(areas - skipped) for p in prs)


def spread_candidates(candidates: list, rng=random) -> list:
    """Return a stage's candidates in a randomized order so several workers starting together don't all
    converge on the same (lowest-numbered) PR and collide. The survey has already dropped work a peer is
    KNOWN to hold; this only varies which of the remaining, apparently-free PRs each worker tries first —
    turning systematic collisions (every worker picks the lowest, discovers the clash, repeats) into rare,
    self-correcting ones. Pure WORKER-side work-allocation: the real de-contention is unchanged — the
    review engine's in-progress marker for reviews, the branch claim for fix/fix-ci/rebase — this just
    spreads the first pick. Each worker is its own process with independent RNG state, so concurrent
    workers shuffle differently. Returns a new list."""
    out = list(candidates)
    rng.shuffle(out)
    return out


def _review_age_weight(candidate: Candidate, now: float) -> float:
    """Linear aging with a one-day cap; unknown/future timestamps stay at the base weight."""
    waited = max(0.0, now - candidate.ready_at) if candidate.ready_at is not None else 0.0
    return 1.0 + min(waited, REVIEW_AGE_CAP_S) / REVIEW_AGE_SCALE_S


def _scoreboard_reviewer(meta: Meta) -> str:
    value = meta.data.get("submitted_by")
    return value if isinstance(value, str) else ""


def prioritize_review_candidates(
    candidates: list[Candidate], reviewer: str, *, now: float | None = None, rng=random
) -> tuple[list[Candidate], list[Candidate]]:
    """Apply soft reviewer affinity, then return an age-weighted random permutation.

    During the grace period a prior publisher's units form that reviewer's first tier and are hidden
    from peers. Expired or unowned units form the shared tier. Missing identity/timestamps fail open.
    The second return value is the foreign-affinity set deferred for this worker.
    """
    stamp = time.time() if now is None else now
    login = (reviewer or "").casefold()
    owned: list[Candidate] = []
    shared: list[Candidate] = []
    deferred: list[Candidate] = []
    for candidate in candidates:
        owner = (candidate.preferred_reviewer or "").strip()
        waited = max(0.0, stamp - candidate.ready_at) if candidate.ready_at is not None else None
        in_grace = bool(owner and login and waited is not None and waited < REVIEW_AFFINITY_GRACE_S)
        if not in_grace:
            shared.append(candidate)
        elif owner.casefold() == login:
            owned.append(candidate)
        else:
            deferred.append(candidate)

    def weighted(items: list[Candidate]) -> list[Candidate]:
        # Exponential keys produce a weighted permutation without replacement. random() may legally
        # return zero, so clamp it away from log(0) without changing any ordinary RNG result.
        keyed = []
        for candidate in items:
            draw = max(float(rng.random()), 1e-300)
            keyed.append((-math.log(draw) / _review_age_weight(candidate, stamp), candidate))
        keyed.sort(key=lambda item: item[0])
        return [candidate for _, candidate in keyed]

    return weighted(owned) + weighted(shared), deferred


def fix_disposition(
    meta: Meta,
    head: str,
    build_success: bool,
    blocking: bool,
    per_head: int,
    *,
    pending_contest: bool = False,
    parked: str = "",
) -> tuple[str, str]:
    """Classify a tended PR for the `fix` stage from its scoreboard meta. Returns (disposition, reason):

      'actionable' — a blocking rubric stands at the current head, under the per-head attempt budget
      'exhausted'  — blocking at head, but the per-head fixer budget is spent (reason names the count)
      'waiting'    — not actionable now; reason explains why (awaiting first review, head moved,
                     reviews all green, blocking rubrics errored/never run with no findings, a pending
                     contest, findings that wait on a tracker issue (`parked`), or a transient fetch
                     failure) so a fix-focused worker can say whether to wait for reviews, re-push, or stop
      'skip'       — nothing worth a status line (a red PR awaiting CI, not review)

    `blocking` is rs.ledger_blocking(pr, head) — the same authority CI's close reads — passed in so this
    stays a pure formatter with no second copy of the blocking rule. A pure function (no I/O): the survey
    fetches the meta + predicate, this decides the disposition and phrases the reason.
    """
    lh = str(meta.data.get("head_sha") or "")
    if lh != head and not build_success:
        return ("skip", "")  # red build: fix-ci/bump greens it before a review can land — not fix's
    # A failed live fetch — whether or not a stale cache backs it — means we can't trust head_sha to
    # tell "head moved" from "couldn't refresh", so don't assert either; say so and let a later round
    # retry. This check used to sit inside the head-moved branch alone, which left the more dangerous
    # case uncovered: a stale scoreboard whose head HAPPENS to match the current one sailed straight
    # through to 'actionable' and scheduled a fixer off review state nobody had been able to confirm.
    # `assumed` is deliberately not refused here. It is the normal state of a warm cache, and refusing
    # it would park every fix candidate until the backstop expired; what protects the spend is that
    # dispatch() re-reads this PR live before acting on it.
    if meta.provenance in ("fetch_failed", "stale"):
        return ("waiting", "could not read current review state (GitHub fetch failed) — will retry next round")
    if lh != head:
        # No (current) review verdict stands at the head.
        if lh:
            return ("waiting", f"reviewed at {lh[:12]}; head moved to {head[:12]} — awaiting re-review")
        return ("waiting", "build-green, awaiting first review (no scoreboard at this head yet)")
    if not blocking:
        # head matches the scoreboard. With verdicts present this is a genuine all-green; with none at all
        # (a malformed/skeleton scoreboard) ledger_blocking is also false, but "all green" would mislead.
        if (meta.data.get("states") or {}) or (meta.data.get("runs") or []):
            return ("waiting", "reviews all green — nothing to fix")
        return ("waiting", "review recorded at this head but no rubric verdicts yet — awaiting review")
    states = meta.data.get("states") or {}
    if states and not any(v in ("blocking_request", "blocking_block") for v in states.values()):
        # Blocking, but no rubric carries a FINDING: every blocking state is `error` (the reviewer
        # backend failed inside the round and posted no verdict) or `absent` (never run). A fixer
        # cannot change either — only a re-review can — so scheduling one burns the per-head budget
        # on a commit it will never move: upstream, pull request #169 was retired "3/3 — needs a human"
        # by exactly this, one provider outage erroring every rubric and three fixer rounds finding
        # nothing to fix. The blocking rule itself is deliberately coarse (an un-run rubric must
        # block the merge), so the fix stage refines it here. Mirrors the engine's own
        # posts_review_thread split, which already refuses threads on `error` for the same reason.
        # (An empty `states` map means ledger_blocking fell back to `runs`, whose error verdicts do
        # not block — so reaching here with `states` empty implies a genuine adverse verdict.)
        return (
            "waiting",
            "blocking rubrics errored or never ran, no findings to address — awaiting re-review",
        )
    if pending_contest:
        # A fix round may legitimately answer a wrong finding by contesting it without pushing. Until
        # review adjudicates that reply, the durable scoreboard remains blocking at the same head;
        # scheduling another fixer would only burn the per-head budget on the identical finding.
        return ("waiting", "author contest awaiting re-review")
    if parked:
        # None of the open findings is the author's to fix, and the matter is filed (parked_reason).
        # A fixer can change neither the plan nor the stack; sending one burns the per-head budget and
        # invites it to resolve the open question itself, which is the one thing it must not do.
        return ("waiting", parked)
    if per_head >= MAX_FIX_ATTEMPTS:
        return (
            "exhausted",
            f"blocking review at head, but fix attempts are spent ({per_head}/{MAX_FIX_ATTEMPTS}) — needs a human",
        )
    return ("actionable", "")


def survey(cfg: Config, gh: GitHub, rs: ReviewState, counters: Counters, *, deep: bool = True) -> Survey:
    """Classify every open PR per work-kind. Read-only — performs no actions.

    `deep=False` skips the per-PR scoreboard reads (faster, coarse) for a quick glance; the picker
    always uses deep=True.
    """
    _f = analysis_only()
    # Keep sv.analysis_only a non-None string: "auto" = unset (a round will pick a random area),
    # "any" = all areas, else the chosen area. The concrete random area is resolved later, in
    # do_analysis (once per authoring round) — not here, since survey() re-runs read-only for status
    # and every ~90s in the dashboard, which would re-roll and flicker the displayed area.
    sv = Survey(
        worker_id=cfg.wid,
        analysis_only=("auto" if _f is None else (_f or "any")),
        analysis_skip=analysis_skip(),
    )
    try:
        raw = gh.open_prs()
    except GitHubError as e:
        sv.github_failed = True
        sv.errors.append(str(e))
        return sv
    prs = [PRInfo.from_json(d) for d in raw]
    sv.open_prs = prs
    # Hand ReviewState this pass's clocks BEFORE any per-PR read below: they are what let it skip the
    # comment fetch for a PR that has not moved since the last round looked at it. A shallow survey
    # reads no review state at all and its callers need not supply one.
    if rs is not None:
        rs.observe(prs)
    nondraft = [p for p in prs if not p.is_draft]
    me_login = me()
    mine = [p for p in nondraft if p.author == me_login]
    # Tend our own PRs, plus bot PRs hosted on canonical when this identity can push there. Only query
    # that permission while such a bot PR is open; an unknown result skips optional bot work this round.
    bot_on_canonical = any(p.author_is_bot and p.head_owner == PROCYON_OWNER for p in nondraft)
    tend_bot = bot_on_canonical and can_push(PROCYON) is True
    tended = [
        p for p in nondraft if p.author == me_login or (tend_bot and p.author_is_bot and p.head_owner == PROCYON_OWNER)
    ]
    sv.n_open_nondraft = len(nondraft)
    sv.n_reviewable = sum(1 for p in nondraft if p.build_success)
    sv._mine_open_prs = mine
    sv.rescope_analysis()
    # Bucket open non-draft PRs by the STATUS_LABELS pipeline (fixed order), pairing each label's
    # total with the subset this identity authored, for the per-round "open PRs" line.
    sv.status_labels, sv.n_status_unlabeled = bucket_status_labels(nondraft, me_login)

    # 1) rebase: tended (ours or bot-authored), conflicting or a sweep handoff for
    #    this exact head, under the existing per-PR rebase-attempt budget.
    #    Covers a bot bump PR that main moved out from under — no bump-specific conflict resolver
    #    exists, so rebase owns the git conflict on those too. No review-round gate: a conflicting PR
    #    is rebased until it merges or CI retires it.
    for p in tended:
        labels = {label.lower() for label in p.labels}
        if labels & {"keep", "hold", "wip", "human", "do-not-close"}:
            continue
        reason = "conflicting"
        if p.mergeable != "CONFLICTING":
            if "needs-rebase" not in labels:
                continue
            if not gh.rebase_requested(p.number, p.head_oid):
                continue
            reason = "merge-sweep requested branch reconciliation"
        c = Candidate(p.number, p.head_oid, reason)
        c.attempts = counters.read(f"rebase-pr-{p.number}")
        c.budget = MAX_REBASE_ATTEMPTS
        (sv.rebaseable.suppressed if c.attempts >= c.budget else sv.rebaseable.actionable).append(c)

    # 2) review: non-draft, build-green. Eligible when the head is NOT cleanly reviewed (a new commit
    #    or an errored round → normal review; no round budget here, CI retires a non-converging PR),
    #    OR a fresh author CONTEST reply landed since the last review at a clean head (→ contest path,
    #    bounded by the contest caps). The only worker-side stop is the review-ERROR cap: a PR whose
    #    review keeps erroring without posting a verdict is escalated, not silently dropped.
    for p in nondraft:
        if not p.build_success:
            continue
        if not deep:
            sv.reviewable.actionable.append(
                Candidate(p.number, p.head_oid, "build-green, head not cleanly reviewed", ready_at=p.build_status_at)
            )
            continue
        m = rs.gh_meta(p.number)
        if rs.ledger_clean_head(p.number) != p.head_oid:
            # normal review path: the head moved or the last round errored.
            c = Candidate(
                p.number,
                p.head_oid,
                "build-green, head not cleanly reviewed",
                attempts=counters.read(f"review-err-{p.number}"),
                budget=MAX_REVIEW_ERRORS,
                ready_at=p.build_status_at,
                preferred_reviewer=_scoreboard_reviewer(m),
            )
            if c.attempts >= c.budget:
                sv.reviewable.suppressed.append(c)
                sv.review_stuck.append(p.number)  # can't be reviewed → escalate (warn + issue)
                continue
            # Daily review cap: past REVIEW_DAILY_CAP rounds today the engine refuses but would still clone
            # repos first, then exit 0 re-posting the scoreboard — the tight loop we hit. Mirror the
            # engine's count from our LOCAL ledger and skip the PR here, before any launch/clone. Resets at
            # 00:00 UTC. Fail-CLOSED (None) on a corrupt ledger so a torn file can't re-enable the loop.
            today_rounds = _review_rounds_today(cfg.store_dir, p.number)
            if today_rounds is None or today_rounds >= REVIEW_DAILY_CAP:
                shown = "?" if today_rounds is None else str(today_rounds)
                sv.review_capped.append((p.number, f"{shown}/{REVIEW_DAILY_CAP}"))
                continue
            # A peer reviewer holds this exact head (de-contention is on the head alone): skip it now,
            # the same call the engine's coordinate() would make after a full build+launch. Doing it
            # here keeps the loop off the one PR a peer is reviewing instead of re-selecting it every
            # round and spending ~25s per pass to have the engine skip. Fail-open (a fetch failure
            # reads as 'not held'); the engine's own claim is still the authoritative backstop.
            cov = rs.inflight_review(p.number, p.head_oid)
            if cov:
                sv.review_inflight.append((p.number, ",".join(sorted(cov))))
                continue
            sv.reviewable.actionable.append(c)
            continue
        # Head is cleanly reviewed: only a NEW author contest reply re-opens it. The engine records
        # the highest reply id it has adjudicated as `replies_through` in the scoreboard meta, so a
        # reply with a higher id is one no review round has answered yet — precise (monotonic id),
        # with no second-resolution ambiguity, and self-clearing (the contest round advances
        # replies_through past it).
        reply = rs.newest_contest_reply(p.number)
        if not reply:
            continue
        through = m.data.get("replies_through")
        through = through if isinstance(through, int) else 0
        if reply["id"] <= through:
            continue  # already adjudicated by some review round
        # A 👀 on the contesting reply claims an in-flight re-review: it suppresses a re-fire in the
        # window before the new scoreboard lands, across the WHOLE fleet (the claim is on GitHub, not
        # in a per-worker store). A claim left by a crashed worker frees itself after CONTEST_CLAIM_TTL.
        age = gh.fresh_claim_age(reply["id"])
        if age is not None and age < CONTEST_CLAIM_TTL:
            continue
        rubric = reply["rubric"]
        c = Candidate(
            p.number,
            p.head_oid,
            f"author contest on {rubric}",
            contest=rubric,
            contest_reply_id=reply["id"],
            attempts=counters.read(f"review-contest-{p.number}"),
            budget=MAX_REVIEW_CONTESTS,
            ready_at=_parse_iso8601(reply.get("created_at")),
            preferred_reviewer=_scoreboard_reviewer(m),
        )
        if (
            counters.read(f"review-contest-{p.number}") >= MAX_REVIEW_CONTESTS
            or counters.read(f"review-contest-{p.number}-{rubric}") >= MAX_REVIEW_CONTESTS_PER_RUBRIC
            or counters.read(f"review-err-{p.number}") >= MAX_REVIEW_ERRORS
        ):
            sv.reviewable.suppressed.append(c)
        else:
            sv.reviewable.actionable.append(c)

    if deep:
        # 3) fix: tended (ours or bot-authored), reviewed-at-head, latest rubric blocking, under
        #    budgets. Bump PRs get reviewed like any other, so a blocking rubric on one is ours to fix
        #    (orthogonal to the bump stage, which only adapts a RED build). Every tended PR that is NOT
        #    actionable records a one-line reason in fix_waiting (awaiting first review, head moved, all
        #    green, attempts spent) so a fix-focused worker explains its idleness instead of a bare
        #    "no eligible work" — reviews are async, so a one-shot fix run can precede the scoreboard.
        for p in tended:
            meta = rs.gh_meta(p.number)
            blocking = rs.ledger_blocking(p.number, p.head_oid)
            per_head = counters.read(f"fix-{p.number}-{p.head_oid[:12]}")
            pending_contest = False
            if blocking and str(meta.data.get("head_sha") or "") == p.head_oid:
                reply = rs.newest_contest_reply(p.number)
                through = meta.data.get("replies_through")
                through = through if isinstance(through, int) else 0
                pending_contest = bool(reply and reply["id"] > through)
            parked = ""
            if blocking and str(meta.data.get("head_sha") or "") == p.head_oid:
                parked = parked_reason(gh, p.blocked_on, meta)
            disp, why = fix_disposition(
                meta,
                p.head_oid,
                p.build_success,
                blocking,
                per_head,
                pending_contest=pending_contest,
                parked=parked,
            )
            if disp == "skip":
                continue
            if disp == "actionable":
                c = Candidate(
                    p.number, p.head_oid, "blocking review at head", attempts=per_head, budget=MAX_FIX_ATTEMPTS
                )
                sv.needs_fix.actionable.append(c)
                continue
            sv.fix_waiting.append((p.number, why))
            if disp == "exhausted":
                c = Candidate(
                    p.number, p.head_oid, "blocking review at head", attempts=per_head, budget=MAX_FIX_ATTEMPTS
                )
                sv.needs_fix.suppressed.append(c)

    # 4) fix-ci: tended (ours or bot-authored), build FAILED at head, under budgets. A red bump PR is
    #    the bump stage's job (its prompt knows the plans pin moved), so fix-ci defers those; it picks
    #    up only other red PRs (ours, or any other bot-authored one).
    for p in tended:
        if not p.build_failed or p.head_ref.startswith(BUMP_HEAD_PREFIX):
            continue
        c = Candidate(p.number, p.head_oid, "build failed at head")
        per_head = counters.read(f"ci-{p.number}-{p.head_oid[:12]}")
        per_pr = counters.read(f"ci-pr-{p.number}")
        c.attempts, c.budget = per_head, MAX_CI_ATTEMPTS
        if per_head >= MAX_CI_ATTEMPTS or per_pr >= MAX_CI_PR_ATTEMPTS:
            sv.red_ci.suppressed.append(c)
        else:
            sv.red_ci.actionable.append(c)

    # 5) bump: keep `plans.lock` current. First the repair: a tended bump-plans PR whose build is RED
    #    (the pin moved and an analysis whose plan changed has not been brought into line). This is the
    #    bump-specific CI-fixer: fix-ci defers a red bump PR here (rebase still owns its conflicts and
    #    fix still owns its review findings).
    for p in tended:
        if not (p.head_ref.startswith(BUMP_HEAD_PREFIX) and p.build_failed):
            continue
        c = Candidate(p.number, p.head_oid, "bump-plans, build red")
        per_head = counters.read(f"bump-{p.number}-{p.head_oid[:12]}")
        per_pr = counters.read(f"bump-pr-{p.number}")
        c.attempts, c.budget = per_head, MAX_BUMP_ATTEMPTS
        if per_head >= MAX_BUMP_ATTEMPTS or per_pr >= MAX_BUMP_PR_ATTEMPTS:
            sv.bump.suppressed.append(c)
        else:
            sv.bump.actionable.append(c)
    #    Then the opening: when no open PR of anyone's (drafts included) is on a bump-plans branch and
    #    the pin is behind main of the plans repository, a pr=0 candidate whose head is the commit to
    #    pin. A read that fails is a reason not to author, never a "behind"; do_bump re-reads both
    #    live before it spends a round (plans_pin).
    decision = bump_decision(gh, [(p.number, p.head_ref) for p in prs], getattr(cfg, "quota_cache", None))
    sv.bump_note = decision.reason
    if decision.author:
        c = Candidate(0, decision.target, decision.reason)
        c.attempts, c.budget = counters.read(f"bump-open-{decision.target[:12]}"), MAX_BUMP_AUTHOR_ERRORS
        if c.attempts >= c.budget:
            c.reason += f" — {c.attempts} rounds have failed to open the bump PR; needs a human"
            sv.bump_note = c.reason
            sv.bump.suppressed.append(c)
        else:
            sv.bump.actionable.append(c)

    sv.next_auto_stage = _next_auto_stage(sv)
    return sv


def _next_auto_stage(sv: Survey) -> str | None:
    for stage in AUTO_STAGES:
        if sv.kind(stage).actionable:
            return stage
    if not sv.analysis_backpressure:
        return "analysis"
    return None
