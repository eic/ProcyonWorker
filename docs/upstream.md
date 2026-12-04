# Relation to EpsilonEridaniWorker

ProcyonWorker is a fork of [EpsilonEridaniWorker](https://github.com/eic/EpsilonEridaniWorker),
imported at commit `0ce6ba42d716644353b3d4009b831663c7bc9189`. The dashboard, the persistent
workers and their manager, quota pacing, the claim leases, salvage of interrupted rounds, the
transcript, and the safe push and PR wrappers are the upstream worker's, renamed. This page says
what is the same, what differs, and how to carry an upstream change over.

**The fork has not run a real round against `eic/Procyon`.** What is described below is what the
code does and what its tests hold. The places where that has not been confirmed against GitHub or a
cluster are listed under [Not verified](#not-verified).

## Names

`tools/rename-upstream` holds the mechanical substitutions. It was applied to the whole imported
tree in the second commit of this repository.

| Upstream | Here |
| --- | --- |
| package `epsiloneridani_worker`, command `epsiloneridani` | package `procyon_worker`, command `procyon` |
| distribution `epsiloneridani` on PyPI | distribution `procyon-worker` on PyPI, where **no release has been published yet**; until one is, it is installed from this repository. `procyon` on PyPI is somebody else's project. |
| environment prefix `EPSILONERIDANI_` | `PROCYON_` |
| `eic/EpsilonEridani` | `eic/Procyon` |
| `eic/EpsilonEridaniRoadmaps`, directory `EpsilonEridaniRoadmap/` | `eic/ProcyonAnalyses`, directory `ProcyonAnalyses/` |
| `eic/EpsilonEridaniReview`, engine `epsiloneridani-review` | `eic/ProcyonReview`, engine `procyon-review` |
| stage `roadmap`, `--roadmap-only`, `--roadmap-skip` | stage `analysis`, `--analysis-only`, `--analysis-skip` |
| PR line `Roadmap: <Area>` | PR line `Analysis: <Area>/<AnalysisName>` |
| aliases `tauceti`, `eeri` | none |

The rename is textual, so it also rewrote the upstream issue and pull request numbers quoted in
comments. Those have been reworded to say they are upstream's; a ported patch brings the renamed
form back, and it should be reworded again.

## What a Procyon round does

A round does one unit of work, the first of these that applies:

| Stage | Upstream counterpart | What it does here |
| --- | --- | --- |
| `rebase` | `rebase` | Unchanged in behaviour; the prompt is rewritten. |
| `bump` | `bump` (a red `bump-mathlib/` PR) | Moves `plans.lock` forward. See below. |
| `fix-ci` | `fix-ci` | Repairs one of our PRs whose `build`, `analyses` or `reproduce` check is red. |
| `fix` | `fix` | Addresses review findings, or contests one on its thread. |
| `review` | `review` | Reviews a green, unreviewed head with the `procyon-review` engine. |
| `analysis` | `roadmap` | Opens a PR implementing a target of an active plan. |

Removed, with their code, tests, prompts and documentation: `lint-repair` (there is no daily
full lint that opens repair PRs) and `progress` (there is no progress-report repository; the
dependency on `epsiloneridani-progress` goes with it).

All six prompts are rewritten. They take their rules from `AGENTS.md` and `analyses/README.md` of
the code repository and point at them, and every one that writes code ends with the same commands
(`scripts/fetch_plans.py`, `ruff`, `pytest`, `scripts/check_layout.py`, `scripts/run_analysis.py`).
`tests/prompt_wrapper_paths.py` holds that.

### `bump`

Upstream, a bot opens `bump-mathlib/` PRs and the worker only repairs them. Procyon has no such
bot, and an analysis cannot be implemented until `plans.lock` pins a commit at which its plan is
`active`, so here the worker does both:

1. If one of our open `bump-plans/` PRs is red, repair it (the upstream behaviour;
   `prompts/bump.md`).
2. Otherwise, if `plans.lock` on `main` of `eic/Procyon` is strictly behind `main` of
   `eic/ProcyonAnalyses`, and no open PR has a head branch starting with `bump-plans/`, open one
   (`prompts/bump-open.md`): branch `bump-plans/<first 12 characters of the new commit>-<worker id>`,
   changing `plans.lock` to the new commit and bringing every analysis whose plan changed between
   the two commits into line with it, as `AGENTS.md` of the code repo requires. The PR body carries
   `Analysis: none`.

The decision is `procyon_worker/plans_pin.py`. Details that a reader of the upstream worker would
not guess:

- The survey reads the pin through a ten-minute cache (`PROCYON_PLANS_PIN_TTL`); the round that
  would open the PR reads it again, live, and holds the lease `bump/plans` while it works. Upstream
  has no such key; `COORDINATION.md` of the code repo lists it beside `branch/<pr>` and
  `author/<Area>/<AnalysisName>/<target-id>`.
- A pin that is not an ancestor of the plans repository's `main` is not something the worker
  repairs. It opens nothing and says a human is needed.
- Opening is budgeted per target commit: after three failed attempts on the same commit the
  candidate is suppressed until the plans repository moves again.
- Upstream's `bump_triage.py`, which classified a red Mathlib bump, is removed.

The pin moves forward only and only along `main` of the plans repository; `scripts/check_layout.py`
in the code repo enforces that, and the prompts say so.

### Areas and plans

Upstream, an area is a directory of the roadmap repository. Here an area is the first path
component below `ProcyonAnalyses/` in the plans repository (`Inclusive`, `SemiInclusive`, …), and
`--analysis-only` and `--analysis-skip` take areas. A plan is `<Area>/<AnalysisName>`. Only plans
with `status: active` at the commit `plans.lock` pins may be implemented; the prompt tells the
agent to check, and the code repo's CI refuses anything else. The worker reads those statuses
itself before it launches (`plans_pin.active_areas`): the random pick is among areas with an active
plan, and a round for an area without one is declined. Upstream picked among all roadmap
directories, every one of which had work; here most area directories hold no plan yet, and the
first real round was spent on one. If the statuses cannot be read, every area stays eligible.

The agent reads plans only at the pinned commit, which `scripts/fetch_plans.py` checks out inside
the code checkout. Upstream handed the agent a separate checkout of the roadmap repository's
`main`; that is gone, with its `__PLANS_DIR__` placeholder. Upstream's switch to a prerequisite in
another roadmap is replaced by the plan's own `depends_on`.

A PR's area is read from its description, as `COORDINATION.md` of the code repo defines it:

- the line `Analysis: <Area>/<AnalysisName>`, or `Analysis: none`;
- the marker `<!--procyon-target:v1 {"analysis":"<Area>/<AnalysisName>","id":"<target id>"}-->`.

Upstream read `roadmap/<area>` labels; no label is read here, because nothing in Procyon applies
one. `scripts/gh-safe-pr-create` refuses a PR without the `Analysis:` line (upstream required the
marker only), and an analysis PR whose marker lacks either field.

### The build signal

Upstream reads one commit status, `build`, which its trusted build workflow posts, and
deliberately no check run: a check run is a job's outcome and can go red on an infrastructure
failure while the authoritative status is green. Procyon's CI posts check runs from a
`pull_request` workflow and no commit status, so there is no such status to read. The worker
reads the head commit's check runs (and statuses, should one appear) by name: `build`, `analyses`,
`reproduce`, and `reproduce (<Area>/<AnalysisName>)`. Green needs a `build` result, every `build`
result successful, and every other one successful or skipped; red is any of them failed. More than
100 checks on one commit reads as not green.

The risk upstream avoided is therefore present here: a job that fails for a reason outside the
pull request (a runner, a registry, storage) reads as a red build, and a `fix-ci` round is spent on
it. The `fix-ci` prompt tells the agent, in that case, to change no code and push an empty commit
that re-triggers CI, and the per-head attempt budget bounds the cost.

This also put `statusCheckRollup` into the open-PR query, which upstream keeps out for its cost.
`PROCYON_OPEN_PR_PAGE` lowers the page size if GitHub rejects the query.

### Intentions

Upstream reads an intentions board with an assignment bot, claim expiry and a maintainer-applied
`administrative-hold` label. Procyon has Intention issues in the plans repository (label
`intention`, fields "Analysis plan" and "Targets in scope") and none of the rest. So here an
intention is held by its assignees, or by its author when it has none, and the administrative-hold
code is removed.

### The author claim

An authoring agent claims its target itself, with `scripts/claim.sh acquire
author/<Area>/<AnalysisName>/<target-id>`. Upstream leaves that claim where the script puts it by
default, on the canonical repository, and hands the worker's own claim namespace to the push arbiter
only; for an account without push access to canonical the author claim does nothing. **This fork
diverges on purpose.** `COORDINATION.md` of the code repository puts every claim key, `branch/<pr>`,
`bump/plans` and `author/...` alike, in one namespace, so an analysis round on the host sets
`CLAIM_REPO` in the agent's environment to the worker's namespace (`claims_repo()`): the shared
claims repository when the account can push there, else the operator's fork, and an operator's own
`CLAIM_REPO` unchanged. The change is one line in `do_analysis` and a sentence of the prompt;
`tests/fork_authoring.py` holds it. Rounds on a PR branch are as upstream: nothing but the push
arbiter's `PROCYON_CLAIM_REPO` is set there, and `tests/branch_claim_repo.py` still holds that.
The worker does not renew the agent's claim. `scripts/claim.sh`, for a caller that sets nothing,
defaults to the shared claims repository rather than the code repository (upstream: the code
repository), as `COORDINATION.md` Section 3 has it.

### Stack gaps

Upstream, material written in a Physlib or Mathlib name is prepared for PhyslibAlpha and deleted
locally once a dependency bump pins it ("mirror, pin, delete"). Procyon's counterpart is the stack
gap: code that stands in for a capability the shared EIC software lacks. It cannot be mirrored,
because the upstream projects are not Python analysis code, so what an agent prepares is a
declaration, not a contribution.

The authoring prompt tells the agent to declare such code in `procyon/stack_gaps.yaml` of the code
repository, as that repository's `analyses/README.md` defines, and to put one
`<!--procyon-stack-gap:v1 {"id":"<gap-id>"}-->` line per declared gap in the PR body.
`gh-safe-pr-create` refuses a malformed marker and requires none; `tests/pr_create_guard.py` holds
that. The worker does nothing else with gaps: it never files a request, never edits the plans
repository's `StackRequests/`, and has no stage of its own that removes a stand-in.

A delivered capability reaches an analysis in stages (released, in a container, in a campaign),
each adopted by a human amending the plan's `stack` block and then by the `bump` stage, like any
other plan change. The authoring and bump prompts tell the agent to take the capability from the
source the plan names at the pin, to emit the plan's equivalence quantities while it runs a
cross-check, and to delete the stand-in in the bump that reaches a plan which no longer runs it;
the code repository's layout check fails until that is done. Noticing that a stage has become
available is not the worker's job either: the code repository's weekly `stack` workflow does
that, and reports to humans.

### The tracker

Upstream has no counterpart: a formal proof either compiles or it does not, and what a pull request
cannot settle is a roadmap matter. An analysis PR can meet something it may not resolve: a gap in
a plan, a capability the shared EIC software lacks, a dataset, the environment, a human-owned part
of Procyon. Such a matter is filed as an issue in the tracker repository (`eic/ProcyonTracker`,
`$PROCYON_TRACKER_REPO`), whose README defines the classes, the marker and the sections.

- **Filing.** `scripts/gh-safe-issue-create` is the only way a round files an issue, and the
  tracker is the only place: it refuses any other repository, a body without the
  `<!--procyon-tracker:v1 {"class":…,"analysis":…,"target":…,"key":…}-->` marker or one of the six
  sections, and any `gh` flag but the title and the body (no label, no assignee: triage is a
  human's). A matter with the same class, analysis, target and key is filed once; open issues on
  the same target under another key are listed, and filing beside them takes `--new`.
- **Linking.** `scripts/gh-safe-pr-blocked-on <pr> <issue>` appends
  `<!--procyon-blocked-on:v1 {"issue":"eic/ProcyonTracker#<n>"}-->` to the PR description, for an
  open issue of the tracker only. It lifts no finding and the PR still cannot merge.
- **Parking.** The review engine names, per finding, who can act on it; the scoreboard meta carries
  that per rubric as `needs`. The fix stage skips a PR when every rubric with an adverse verdict
  names only owners other than the author **and** the description links an open tracker issue.
  The first condition is the reviewers' word, so an author cannot park its own PR by filing an
  issue; the second leaves an unfiled matter the one fix round that files it. A new head, a
  re-review that gives the author something to do, or the issue closing ends the parking. An
  issue that cannot be read (the tracker is private to this account, or GitHub failed) parks the
  PR for that round only. A parked PR is reported as waiting, and spends none of the per-head fix
  budget.

- **Fixing.** A PR that itself makes the fix of an issue carries
  `<!--procyon-fixes:v1 {"issue":"eic/ProcyonTracker#<n>"}-->`; the tracker's own `advance`
  workflow reads it from merged PRs of the Procyon repositories and labels the issue. The worker
  does not read it. The authoring and bump prompts name it; most fixes (a plan amendment, a
  framework change) are a human's PR, which carries it too.

The fix, fix-ci, bump and authoring prompts carry both commands. A declared stack gap is filed
too (class `stack`, key the gap's id), with the draft `scripts/stack_request.py` of the code
repository prints; the request to the upstream project remains a human's. The worker never
labels, closes or edits an issue. `tests/tracker_issue_guard.py` and `tests/fix_parking.py` hold
all of this.

## The environment a round runs in

The upstream worker needs `elan` and `lake` on the host and maintains Lake build caches. None of
that exists here. A Procyon analysis runs inside the container its plan pins by digest, and the
code repo provides one entry point for that, which the prompts use instead of any build command:

```bash
python3 scripts/run_analysis.py <Area>/<AnalysisName> --sample ci
```

`scripts/run_analysis.py` (in `eic/Procyon`) reads the image and digest from the plan, checks out
the pinned plans, runs the analysis's Snakemake target inside that image, and compares the tables
with the committed reference. With `--update-reference` it replaces `reference/ci/` with what the
run produced, which is how the prompts tell an agent to change a table. The worker's part is to say
how it runs:

| Setting | Meaning |
| --- | --- |
| `PROCYON_CONTAINER_RUNTIME` | `apptainer`, `docker`, `podman`, or `none` (the caller is already inside the container, for example in `eic-shell`). Unset: the first of `apptainer`, `docker`, `podman` found on `PATH`. |
| `PROCYON_APPTAINER_CACHEDIR` | Where Apptainer keeps images; exported as `APPTAINER_CACHEDIR`. On a cluster this must be on a filesystem the compute nodes see. Default: Apptainer's own. |
| `PROCYON_SNAKEMAKE_PROFILE` | A Snakemake profile directory used for every run, for example one that submits jobs through Slurm. Default: none; jobs run where the round runs. |
| `PROCYON_SLURM_ACCOUNT`, `PROCYON_SLURM_PARTITION` | The Slurm account and partition for runs submitted through Snakemake's Slurm executor. |
| `PROCYON_IMAGE_SOURCE` | Under Apptainer only, where the plan's image comes from: `auto` (the default), `cvmfs` or `registry`. `auto` uses the unpacked copy under `/cvmfs/singularity.opensciencegrid.org` when it is there and carries the digest the plan pins, and builds from the registry by digest otherwise; `cvmfs` requires that copy; `registry` never uses it. |

`scripts/run_analysis.py` reads these six names from its environment as the defaults of its
`--runtime`, `--profile`, `--slurm-account`, `--slurm-partition` and `--image-source` options. The
worker leaves the ones that are set in the agent's environment, adds `APPTAINER_CACHEDIR`, and
passes no flag itself. It refuses a code-writing round when no runtime is found, any value of
`PROCYON_CONTAINER_RUNTIME` other than the four above, and any value of `PROCYON_IMAGE_SOURCE` other
than the three above. A runtime named explicitly but not on `PATH` is reported by `procyon doctor`
and not refused. `procyon doctor` also reports the Apptainer cache directory, whether
`/cvmfs/singularity.opensciencegrid.org` is readable (informational: without it Apptainer builds
from the registry, about 14 GB and twelve minutes the first time), and whether `sbatch` is on
`PATH`. The worker itself starts no container, submits no job, holds no cluster credentials and
does not look at an image or its digest: choosing and verifying the CVMFS copy is the script's work.

Everything in the upstream worker that manages Lake state is removed: `build_caches.py`,
`scripts/share-build-caches`, `PROCYON_LAKE_ROOT`, `PROCYON_BUILD_PREFIX` and the `__BUILD__`
placeholders of the prompts, the build-cache fetch before a round, and their tests. A checkout is
cleaned completely before each round; nothing in it is preserved as a build cache.

### The sandbox

`--bubble` runs a round inside a [bubble](https://github.com/kim-em/bubble) container, which is
built around a Lean toolchain image. That path has not been adapted or run for Procyon, where the
round itself needs to start a container. Until it has been, the sandbox is refused with a message
that says so, before any work starts: `--bubble`, `PROCYON_SANDBOX=bubble`, a worker definition
with `sandbox = "bubble"` or `bubble = true`, `workers add --sandbox bubble`, and the dashboard's
`s` key. `PROCYON_SANDBOX` exists only to be refused. The code is kept so that it can be adapted;
[sandbox.md](sandbox.md) says what state it is in. Rounds therefore run on the host with the
operator's credentials, which is the upstream default; review a PR from an untrusted author with
that in mind.

### Runs on the complete datasets

A target of a plan is discharged by a run of the `full` sample, whose tables go under
`reference/full/`. A pull request may not write there (`scripts/check_layout.py`), so this is not
a stage of the cascade and no agent does it; the prompts tell the agent so. It is a command a
trusted operator runs on a cluster:

```bash
procyon full-run <Area>/<AnalysisName>      # not implemented: there is no such subcommand
```

It is specified in the code repo's `README.md` as the trusted pipeline and is not built. What
exists is the entry point above, which is written to submit a sample through Slurm and has never
done so on a cluster.

## Review

The review stage runs `procyon-review`, the engine in `eic/ProcyonReview` (itself a copy of the
EpsilonEridaniReview engine), fetched with `uvx`. Its command line is the upstream engine's except
where that repository's `docs/engine-integration.md` lists a difference. Three things differ in
the worker:

- **Flags.** The upstream worker forwards `--codex-model`, which neither engine's command line
  defines. That flag and `PROCYON_REVIEW_CODEX_MODEL` are removed; the engine chooses its Codex
  model. `tests/review_sync_failure.py` holds the worker's argv against the list of flags the
  engine defines.
- **No archive.** There is no Procyon data repository and the engine archives nothing unless asked
  to. `_sync_review_outbox` is kept under its upstream name and does nothing.
- **Who posts.** The engine's default bot, `procyon-review-bot[bot]`, is not an existing GitHub
  App, so a worker's review is posted under the operator's own login. The worker reads the newest
  comment carrying the scoreboard marker whoever posted it, as upstream does.

## Kept, but with nothing on the Procyon side yet

These parts of the upstream worker are unchanged and depend on automation Procyon does not have.
They do no harm; they also do nothing.

| What the worker does | What is missing |
| --- | --- |
| Counts the status labels `awaiting-CI` … `ready-to-merge` in the dashboard | Nothing applies them; every PR shows as unlabeled. |
| Rebases a non-conflicting branch when it carries `needs-rebase` and the review bot posted a "merge-queue recovery" comment for that head | No merge queue, no sweep, no bot. Only conflicting PRs are rebased. |
| Tends bot-authored PRs on the canonical repository when it can push there | No bot authors PRs. |
| Leaves merging, closing and de-duplicating to CI | Procyon has no auto-merge; a human merges. |
| Reviews every new head with no round cap of its own, leaving a PR that never converges to CI's housekeeping | Nothing closes such a PR. It is bounded by the per-head fix budget and the engine's daily round cap (12), and goes round until a human closes it. |
| Accepts a pending collaborator invitation to `eic/procyon-claims`, and to nothing else | Nothing sends one automatically. Upstream's `claims-access` workflow invites an author on a merged PR; here a maintainer grants access by hand, and the worker accepts that invitation when it next looks. |
| Files a `Review stuck: PR #<n>` issue in the code repository after three review errors | Works as upstream; `AGENTS.md` of the code repo does not mention it. |

## Not available yet

| What | Why |
| --- | --- |
| Automatic admission to the shared claim namespace | [`eic/procyon-claims`](https://github.com/eic/procyon-claims) exists. There is no `claims-access` workflow and no App, and Actions are meant to stay disabled there: a maintainer grants push access by hand. A worker uses the namespace once its account can push to it and claims in its own fork until then, which coordinates one operator's fleet but not two operators'. |
| `--bubble` | See above. |
| The Docker deployment (`Dockerfile`, `compose.yaml`, `docs/docker.md`) | Built around the Lean toolchain; removed until it is rebuilt around a container runtime. `scripts/oauth_refresh_loop.py`, its token refresher, is kept as a standalone script. |
| A release on PyPI | Everything for one is in the tree and nothing has been published; see [Releases](#releases). |
| `procyon full-run` | See above. |

## Releases

The distribution is `procyon-worker` and its console script is `procyon`. The name was free on PyPI
when this was written, and `procyon` there belongs to somebody else, so nothing in this tree asks
about or suggests that name. Publishing is upstream's, renamed: `.github/workflows/publish.yml`
builds with `uv build` on a `v*` tag and uploads through PyPI's trusted publishing, with no token;
the version comes from the tag (`hatch-vcs`).

**No release has been published, and the workflow has never run.** Two things need a human: to
register the trusted publisher on PyPI (project `procyon-worker`, repository `eic/ProcyonWorker`,
workflow `publish.yml`, no environment), and to push a `v*` tag. Until then the worker is installed
from this repository, `uv tool install git+https://github.com/eic/ProcyonWorker`.

The check for a newer release (`procyon_worker/update_check.py`, `workers status`, the dashboard,
`PROCYON_NO_UPDATE_CHECK`) is upstream's, with two differences:

- Before the first release PyPI answers 404 for the project. Upstream's code already treats any
  failed lookup alike: cached, asked again six hours later, no notice. A test now holds that for
  the 404 specifically.
- An install from the repository under `uv tool` or pipx is told to reinstall from the index
  (`uv tool install --force procyon-worker`, `pipx install --force procyon-worker`). Upstream
  answers every VCS install with `python -m pip install -U`, which a tool environment cannot run;
  here the install from the repository is the documented one, so the first notice ever shown
  reaches exactly those installs.

## Not verified

- No round has run: no agent has been launched by this worker against `eic/Procyon`, and no
  review has been posted.
- The open-PR GraphQL query, with its new check-run fields, has not been sent to GitHub. It is
  tested against recorded shapes only.
- The plans-pin reads (three REST calls) have been tested against stubs only.
- `scripts/run_analysis.py` has not been run from a round. The code repository reports it run by
  hand under Docker, Podman and Apptainer on a GitHub runner; its profile and Slurm mode has never
  run on a cluster.
- Apptainer under a worker's private `$HOME`, and several workers sharing one Apptainer cache.
- The image from CVMFS. The code repository reports the CVMFS copy of `26.11.0-stable` verified
  and run under Apptainer on a GitHub runner. From this worker nothing has used it: the setting is
  passed through and `procyon doctor` looks at the directory, on a host without CVMFS.
- The `publish` workflow has never run, the trusted publisher is not registered, and the release
  lookup has been tested against stubs only: PyPI was not queried while this was written.
- Access to `eic/procyon-claims`. The fallback for an account without push access, and the
  acceptance of an invitation, are tested against stubs; no worker has claimed in that repository,
  and no agent has made an author claim there or in a fork.
- Whether the engine's `--local` mode, which fix rounds use before pushing, behaves under an
  agent as it does upstream.

## Carrying an upstream change over

```bash
git -C ../EpsilonEridaniWorker format-patch --stdout <old>..<new> | tools/rename-upstream - | git am -3
```

A change to code that this fork removed or rewrote (the Lean toolchain handling, `lint-repair`,
`progress`, the prompts, the build signal, the intentions reader) conflicts and is resolved by hand
or dropped. A change to the release lookup applies, except where it touches `install_kind` or
`upgrade_command`, which have the two extra install kinds described under [Releases](#releases). Record the upstream commit this repository is level with here:
`0ce6ba42d716644353b3d4009b831663c7bc9189`.
