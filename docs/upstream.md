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
| distribution `epsiloneridani` on PyPI | distribution `procyon-worker`, installed from this repository |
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
  would open the PR reads it again, live, and holds the lease `bump/plans` while it works. That
  key is this worker's own: `COORDINATION.md` of the code repo lists `branch/<pr>` and
  `author/<Area>/<AnalysisName>/<target-id>` only.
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
agent to check, and the code repo's CI refuses anything else.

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

`scripts/run_analysis.py` reads these five names from its environment as the defaults of its
`--runtime`, `--profile`, `--slurm-account` and `--slurm-partition` options. The worker leaves the
ones that are set in the agent's environment, adds `APPTAINER_CACHEDIR`, and passes no flag itself.
It refuses a code-writing round when no runtime is found, and any value of
`PROCYON_CONTAINER_RUNTIME` other than the four above. A runtime named explicitly but not on `PATH`
is reported by `procyon doctor` and not refused. `procyon doctor` also reports the Apptainer cache
directory and whether `sbatch` is on `PATH`. The worker itself starts no container, submits no job
and holds no cluster credentials.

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
| Accepts an invitation to `eic/procyon-claims` | The repository does not exist. |
| Files a `Review stuck: PR #<n>` issue in the code repository after three review errors | Works as upstream; `AGENTS.md` of the code repo does not mention it. |

## Not available yet

| What | Why |
| --- | --- |
| The shared claim namespace `eic/procyon-claims` | The repository does not exist. Workers claim in their own forks, which coordinates one operator's fleet but not two operators. |
| An agent's own claim on its target | `scripts/claim.sh` defaults to the code repository, as upstream. Without push access there it is a no-op. `COORDINATION.md` puts claims in a separate repository that does not exist yet; an account that could push to `eic/Procyon` would create claim refs in the code repository instead. |
| `--bubble` | See above. |
| The Docker deployment (`Dockerfile`, `compose.yaml`, `docs/docker.md`) | Built around the Lean toolchain; removed until it is rebuilt around a container runtime. `scripts/oauth_refresh_loop.py`, its token refresher, is kept as a standalone script. |
| Publishing to PyPI, and the check for a newer release | The `publish` workflow is removed; install from the repository. The upstream worker asks PyPI whether a newer release exists; that lookup is removed, since a name this project does not own on an index is not a source of upgrade advice. The hint that a running worker is older than the installed code is kept. |
| `procyon full-run` | See above. |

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
- Whether the engine's `--local` mode, which fix rounds use before pushing, behaves under an
  agent as it does upstream.

## Carrying an upstream change over

```bash
git -C ../EpsilonEridaniWorker format-patch --stdout <old>..<new> | tools/rename-upstream - | git am -3
```

A change to code that this fork removed or rewrote (the Lean toolchain handling, `lint-repair`,
`progress`, the prompts, the build signal, the intentions reader, the release lookup) conflicts and
is resolved by hand or dropped. Record the upstream commit this repository is level with here:
`0ce6ba42d716644353b3d4009b831663c7bc9189`.
