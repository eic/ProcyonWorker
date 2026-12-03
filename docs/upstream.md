# Relation to EpsilonEridaniWorker

ProcyonWorker is a fork of [EpsilonEridaniWorker](https://github.com/eic/EpsilonEridaniWorker),
imported at commit `0ce6ba42d716644353b3d4009b831663c7bc9189`. The dashboard, the persistent
workers and their manager, quota pacing, the claim namespace, salvage of interrupted rounds, the
transcript, and the safe push and PR wrappers are the upstream worker's, renamed. This page says
what is the same, what differs, and how to carry an upstream change over.

## Names

`tools/rename-upstream` holds the mechanical substitutions. It was applied to the whole imported
tree in the second commit of this repository.

| Upstream | Here |
| --- | --- |
| package `epsiloneridani_worker`, command `epsiloneridani` | package `procyon_worker`, command `procyon` |
| environment prefix `EPSILONERIDANI_` | `PROCYON_` |
| `eic/EpsilonEridani` | `eic/Procyon` |
| `eic/EpsilonEridaniRoadmaps`, directory `EpsilonEridaniRoadmap/` | `eic/ProcyonAnalyses`, directory `ProcyonAnalyses/` |
| `eic/EpsilonEridaniReview`, engine `epsiloneridani-review` | `eic/ProcyonReview`, engine `procyon-review` |
| stage `roadmap`, `--roadmap-only`, `--roadmap-skip` | stage `analysis`, `--analysis-only`, `--analysis-skip` |
| PR line `Roadmap: <Area>` | PR line `Analysis: <Area>/<AnalysisName>` |
| aliases `tauceti`, `eeri` | none |

## What a Procyon round does

A round does one unit of work, the first of these that applies:

| Stage | Upstream counterpart | What it does here |
| --- | --- | --- |
| `rebase` | `rebase` | Unchanged. |
| `bump` | `bump` (a red `bump-mathlib/` PR) | Moves `plans.lock` forward. See below. |
| `fix-ci` | `fix-ci` | Repairs one of our PRs whose `build` or `reproduce` check is red. |
| `fix` | `fix` | Addresses review findings, or contests one on its thread. |
| `review` | `review` | Reviews a green, unreviewed head with the `procyon-review` engine. |
| `analysis` | `roadmap` | Opens a PR implementing a target of an active plan. |

Removed, with their code, tests, prompts and documentation: `lint-repair` (there is no daily
full lint that opens repair PRs) and `progress` (there is no progress-report repository; the
dependency on `epsiloneridani-progress` goes with it).

### `bump`

Upstream, a bot opens `bump-mathlib/` PRs and the worker only repairs them. Procyon has no such
bot, and an analysis cannot be implemented until `plans.lock` pins a commit at which its plan is
`active`, so here the worker does both:

1. If one of our open `bump-plans/` PRs is red, repair it (the upstream behaviour).
2. Otherwise, if `plans.lock` on `main` of `eic/Procyon` is behind `main` of
   `eic/ProcyonAnalyses`, and no open PR has a head branch starting with `bump-plans/`, open one:
   branch `bump-plans/<first 12 characters of the new commit>-<worker id>`, changing `plans.lock`
   to the new commit and bringing every analysis whose plan changed between the two commits into
   line with it, as `AGENTS.md` of the code repo requires. The PR body carries `Analysis: none`.

The pin moves forward only and only along `main` of the plans repository; `scripts/check_layout.py`
in the code repo enforces that, and the prompt says so.

### Areas

Upstream, an area is a directory of the roadmap repository. Here an area is the first path
component below `ProcyonAnalyses/` in the plans repository (`Inclusive`, `SemiInclusive`, …), and
`--analysis-only` and `--analysis-skip` take areas. A plan is `<Area>/<AnalysisName>`; the
`Analysis:` line of a PR names the plan, and its area is the part before the slash. Only plans
with `status: active` at the commit `plans.lock` pins may be implemented; the prompt tells the
agent to check, and the code repo's CI refuses anything else.

## The environment a round runs in

The upstream worker needs `elan` and `lake` on the host and maintains Lake build caches. None of
that exists here. A Procyon analysis runs inside the container its plan pins by digest, and the
code repo provides one entry point for that, which the prompts use instead of any build command:

```bash
python3 scripts/run_analysis.py <Area>/<AnalysisName> --sample ci
```

`scripts/run_analysis.py` (in `eic/Procyon`) reads the image and digest from the plan, checks out
the pinned plans, and runs the analysis's Snakemake target inside that image. The worker's part is
to say how:

| Setting | Meaning |
| --- | --- |
| `PROCYON_CONTAINER_RUNTIME` | `apptainer`, `docker`, `podman`, or `none` (the caller is already inside the container, for example in `eic-shell`). Unset: the first of `apptainer`, `docker`, `podman` found on `PATH`. |
| `PROCYON_APPTAINER_CACHEDIR` | Where Apptainer keeps images; exported as `APPTAINER_CACHEDIR`. On a cluster this must be on a filesystem the compute nodes see. Default: Apptainer's own. |
| `PROCYON_SNAKEMAKE_PROFILE` | A Snakemake profile directory passed to every run as `--profile`, for example one that submits jobs through Slurm. Default: none; jobs run where the round runs. |
| `PROCYON_SLURM_ACCOUNT`, `PROCYON_SLURM_PARTITION` | Passed to `scripts/run_analysis.py` as `--slurm-account` and `--slurm-partition`; with either set, the `full` sample is submitted through Snakemake's Slurm executor. |

The worker exports these to the agent's environment unchanged, and `procyon doctor` reports the
runtime it found, the Apptainer cache directory, and whether `sbatch` is on `PATH`. The worker
itself does not submit jobs and holds no cluster credentials.

Everything in the upstream worker that manages Lake state is removed: `build_caches.py`,
`scripts/share-build-caches`, `PROCYON_LAKE_ROOT`, the build-cache fetch before a round, and
their tests.

### The sandbox

`--bubble` runs a round inside a [bubble](https://github.com/kim-em/bubble) container, which is
built around a Lean toolchain image. That path has not been adapted or run for Procyon, where the
round itself needs to start a container. Until it has been, `--bubble` (and
`PROCYON_SANDBOX=bubble`, and a worker definition with `bubble = true`) is refused with a message
that says so, before any work starts. The code is kept so that it can be adapted. Rounds
therefore run on the host with the operator's credentials, which is the upstream default; review
a PR from an untrusted author with that in mind.

### Runs on the complete datasets

A target of a plan is discharged by a run of the `full` sample, whose tables go under
`reference/full/`. A pull request may not write there (`scripts/check_layout.py`), so this is not
a stage of the cascade and no agent does it. It is a command a trusted operator runs on a cluster:

```bash
procyon full-run <Area>/<AnalysisName>      # not implemented yet
```

It is specified in the code repo's `README.md` as the trusted pipeline and is not built. What
exists is the entry point above, which can already run the `full` sample through Slurm.

## Review

The review stage runs `procyon-review`, the engine in `eic/ProcyonReview` (itself a copy of the
EpsilonEridaniReview engine). Its command line is the upstream engine's except where that
repository's `docs/engine-integration.md` lists a difference. The archive of review records to a
data repository is off: there is no Procyon data repository, and `_sync_review_outbox` does
nothing here.

## Not available yet

| What | Why |
| --- | --- |
| The shared claim namespace `eic/procyon-claims` | The repository does not exist. Workers claim in their own forks, which coordinates one operator's fleet but not two operators. |
| `--bubble` | See above. |
| The Docker deployment (`Dockerfile`, `compose.yaml`, `docs/docker.md`) | Built around the Lean toolchain; removed until it is rebuilt around a container runtime. |
| Publishing to PyPI | The `publish` workflow is removed; install from the repository. |
| `procyon full-run` | See above. |

## Carrying an upstream change over

```bash
git -C ../EpsilonEridaniWorker format-patch --stdout <old>..<new> | tools/rename-upstream - | git am -3
```

A change to code that this fork removed or rewrote (the Lean toolchain handling, `lint-repair`,
`progress`, the prompts) conflicts and is resolved by hand or dropped. Record the upstream commit
this repository is level with here: `0ce6ba42d716644353b3d4009b831663c7bc9189`.
