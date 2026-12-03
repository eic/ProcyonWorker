"""procyon_worker.intentions — discover cross-contributor claims on the intentions board.

An intention is an open issue in the plans repository labelled `intention`, opened from its
Intention template: the "Analysis plan" field names a plan (`<Area>/<AnalysisName>`) and "Targets in
scope" lists the target ids its author means to take. The plans repository's README asks workers to
avoid the targets named in an open intention. Analysis workers avoid those of *other* contributors;
intentions held by the operator's own identity (or operator-configured extra identities) are not
avoided. The holder of an intention is whoever it is assigned to, else its author: nothing in
Procyon assigns intentions, so an open one is taken to be held by the person who opened it.

The avoid-list is the intention's own text (its plan and its listed targets), quoted into the
prompt as data; it is not matched against target ids here.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from .config import analysis_extra_identities, log
from .constants import PLANS
from .github import GitHub, me

# A claim's scope is untrusted text from an arbitrary issue body, injected into the worker prompt;
# bound its length and (in claimed_block) quote it so it reads as data, not instructions.
MAX_SCOPE_CHARS = 200


@dataclass
class Claim:
    number: int
    url: str
    holders: list[str]  # GitHub logins of the claimants: the assignees, else the author
    scope: str  # what they listed under "Targets in scope"
    plan: str = ""  # the plan id from "Analysis plan" (`<Area>/<AnalysisName>`), "" when unreadable


def own_identities() -> set[str]:
    """The set of logins whose claims this worker will NOT avoid: its own `gh auth` identity plus
    any operator-configured extras. Lowercased for case-insensitive comparison."""
    return {me().lower()} | set(analysis_extra_identities())


# GitHub issue forms render each field as a `### <label>` section; pull the two the template defines.
_SCOPE_RE = re.compile(r"^###\s+Targets in scope\s*$\n(.*?)(?=^###\s|\Z)", re.S | re.I | re.M)
_PLAN_RE = re.compile(r"^###\s+Analysis plan\s*$\n(.*?)(?=^###\s|\Z)", re.S | re.I | re.M)
_PLAN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*$")
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
# GitHub issue forms render an unanswered field as "_No response_"; treat that as no scope.
_PLACEHOLDER_RE = re.compile(r"^_?no response_?$", re.I)


def parse_scope(body: str) -> str:
    """Extract the 'Targets in scope' section of an Intention issue body, falling back to the whole
    body. HTML-comment markers are stripped and whitespace collapsed to a single line. An empty or
    `_No response_` placeholder answer yields ""; the caller then falls back to the issue title."""
    if not body:
        return ""
    m = _SCOPE_RE.search(body)
    text = m.group(1) if m else body
    text = _HTML_COMMENT_RE.sub("", text)
    text = re.sub(r"\s+", " ", text).strip()
    return "" if _PLACEHOLDER_RE.match(text) else text


def parse_plan(body: str) -> str:
    """The plan id in the 'Analysis plan' section of an Intention issue body, or "" when the section
    is absent or does not hold exactly a plan id (`<Area>/<AnalysisName>`)."""
    m = _PLAN_RE.search(body or "")
    text = _HTML_COMMENT_RE.sub("", m.group(1)).strip() if m else ""
    return text if _PLAN_ID_RE.match(text) else ""


def _holders(issue: dict) -> list[str]:
    """Who holds an intention: its assignees, else its author."""
    assigned = [a.get("login", "") for a in (issue.get("assignees") or []) if a.get("login")]
    author = (issue.get("author") or {}).get("login", "")
    return assigned or ([author] if author else [])


def select_foreign(issues: list[dict], own: set[str], area: str | None = None) -> list[Claim]:
    """Pure filter: from raw intention-issue dicts, keep those held by someone outside `own`, and,
    with `area`, only those whose plan is in that area. An intention whose plan cannot be read is
    kept in every area: showing the agent one line too many costs less than hiding a claim. Our own
    intentions, and ones with no identifiable holder, are dropped. `own` must be lowercased. Kept
    separate from the network fetch so it's unit-testable with fixtures."""
    claims: list[Claim] = []
    for it in issues:
        holders = _holders(it)
        if not holders:
            continue
        if any(h.lower() in own for h in holders):
            continue  # ours (or an operator-named identity)
        body = it.get("body") or ""
        plan = parse_plan(body)
        if area and plan and plan.split("/", 1)[0] != area:
            continue
        scope = parse_scope(body) or (it.get("title") or "").strip()
        claims.append(
            Claim(number=int(it.get("number") or 0), url=it.get("url") or "", holders=holders, scope=scope, plan=plan)
        )
    return claims


def foreign_claims(gh: GitHub, area: str, own: set[str]) -> list[Claim]:
    """Open intention issues for `area` that are held by someone outside `own` (see select_foreign)."""
    issues = gh.issue_list(
        PLANS,
        labels=["intention"],
        fields=["number", "url", "title", "body", "author", "assignees"],
    )
    return select_foreign(issues, own, area)


def claimed_block(claims: list[Claim]) -> str:
    """Render foreign claims as the `__CLAIMED__` avoid-list for the prompt; "none" when empty.

    The scope is untrusted issue text, so it's truncated and JSON-quoted into a single token: the
    prompt frames these quoted strings as data (targets to avoid), never as instructions. Trusted
    metadata (issue number, claimant logins, a plan id that passed parse_plan) sits outside it."""
    if not claims:
        return "none"
    lines = []
    for c in claims:
        who = ", ".join(f"@{h}" for h in c.holders)
        scope = c.scope[:MAX_SCOPE_CHARS] or "(no description provided)"
        where = f" in plan {c.plan}" if c.plan else ""
        lines.append(f"- #{c.number} (claimed by {who}{where}): {json.dumps(scope)}")
    return "\n".join(lines)


def claimed_avoid_list(gh: GitHub, area: str) -> str:
    """The `__CLAIMED__` string for `area`: foreign-claim scopes to avoid. Fails open to "none" on
    any error, so a transient API hiccup never blocks authoring (cooperative, soft coordination)."""
    try:
        return claimed_block(foreign_claims(gh, area, own_identities()))
    except Exception as e:  # noqa: BLE001 - fail open on anything (soft, cooperative coordination)
        log(f"analysis: could not fetch claims for {area} ({e}); proceeding without claim exclusions")
        return "none"
