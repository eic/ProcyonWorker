# `procyon work` reference

`procyon work` does one round and exits; `--loop` runs the driver. The same flag
list is in `procyon work -h`. For persistent workers, see
[the workers documentation](workers.md).

## Flags

| Flag | What it does |
| --- | --- |
| `--loop` | Run the driver: keep doing rounds, pacing against quota between them, instead of one. |
| `--only TASKS` | Restrict the round to a comma list of `rebase,bump,fix-ci,fix,review,analysis` (default: the whole cascade). |
| `--skip TASKS` | Drop a comma list of tasks from the cascade. Combines with `--only` by subtraction. |
| `--pr N[,N...]` | Work only on these pull requests (comma list or repeated flag; a leading `#` is accepted). A filter over what the round would already have done: it can never make a PR actionable that the survey passed over, and never bypasses branch claims, attempt budgets, the daily review cap, or a peer's in-progress review. Intersects with `--only`; `analysis` and the opening of a bump PR name no existing PR, so a targeted round drops them rather than falling through to unrelated work, and it makes no GitHub writes about PRs you did not name. When none of the named PRs are actionable the round reports why for each one and exits without progress. An empty or unreadable value (`--pr ""`, `--pr ,,`) is an error rather than silently no targeting. |
| `--until-done` | With `--loop` and `--pr`: stop (exit 0) once every named PR has merged or closed, instead of polling for ever. Checked before each round, so a round in flight finishes first; a failed GitHub lookup never stops the loop. An error without both `--loop` and `--pr`. |
| `--agent AGENT` | `auto` (default), `codex`, `claude`, `kiro`, `deepseek`, `minimax`, `gemini`, or `local`. Kiro, OpenRouter and local providers are explicit-only and unpaced. |
| `--author-model MODEL` | Exact authoring model for an explicit provider (CLI > provider environment > committed default). |
| `--author-effort EFFORT` | Authoring reasoning effort for an explicit Codex, Claude, or Kiro provider. |
| `--account EMAIL_OR_ID` | Require the Codex credential to be this account (email, or the workspace UUID `procyon doctor` prints) and refuse to run otherwise. Checks only; never switches. Needs an explicit `--agent codex`. |
| `--bubble` | Refused, before any work starts: the Bubble sandbox has not been adapted for Procyon. Every round runs on the host. See [the sandbox notes](sandbox.md). |
| `--host` | Deprecated no-op: the host is the default, and here the only place a round runs. It only warns. |
| `--stream` | Stream the agent's log to the terminal instead of a file under `logs/`. |
| `--analysis-only AREA` | The single plan area for analysis rounds: a directory under `ProcyonAnalyses/` in the plans repository (empty = all areas). |
| `--analysis-skip AREA[,AREA...]` | Plan areas to exclude from selection (`--analysis-only` wins on overlap). |
| `--source PATH_OR_URL` | Supplementary local Git repository directory or Git repository URL (checked-out/default `HEAD`) for authoring a PR. A shallow snapshot is stored in worker state and refreshed on later rounds. Requires the analysis phase to be enabled and one specific `--analysis-only AREA`; other enabled phases ignore it. The plan and the review rubrics remain authoritative: the source decides no value. |
| `--analysis-extra-identities LOGIN[,LOGIN...]` | Extra GitHub logins, beyond your `gh auth` identity, whose Intention issues the worker treats as its own (won't avoid). |
| `--ignore-claims` | Don't avoid targets others have announced in an Intention issue (claim-respect is on by default). |
| `--auto-refresh` | Renew this worker's Claude access token when it expires, instead of reporting Claude unavailable until a human runs `claude` again. Off by default, and only safe when nothing else uses the same credential file — the refresh token is single-use, so the rotation logs out an interactive `claude`, a second refresher, or a copy of the credential elsewhere. See [quota and pacing](quota.md). |
| `--claude-config-dir DIR` | This worker's own Claude login (a Claude config directory with `.credentials.json`) instead of the operator's shared `~/.claude`, so renewals by other workers or an interactive `claude` cannot revoke its tokens. Create it with `procyon workers login ID`. Not on macOS. See [one Claude login per worker](workers.md#one-claude-login-per-worker). |
| `--claude-no-weekly-cap` | Declare that this Claude account has no weekly cap — some seats only ever meter the 5-hour session window, and the usage endpoint's weekly fields stay null forever rather than through a post-reset gap. Without this, that reads as an uninitialized weekly window and `claude` never goes available. See [quota and pacing](quota.md). |
| `--ignore-quota` | Ignore soft pacing for an explicit `--agent codex\|claude`; unreadable usage and provider hard limits still stop the round. Kiro and OpenRouter agents do not use the subscription pacer. |
| `--quota-cmd CMD` | External pacer, run as `<cmd> <agent>`: first stdout token = model to run, empty output or nonzero exit = wait. |
| `--pace T:B[,T:B...]` | Pacing curve as `time%:budget%` points (e.g. `0:10,50:70,90:90`): usage must remain below the interpolated budget; time 0/100 default to 0/100. Default is `60:40`; `0:0,100:100` gives the plain `used% < elapsed%` rule. |
| `--worker-id ID` | Run an independent worker under this name; any id but `default` also isolates its credential directories (`$HOME` on Linux; provider-specific Claude, Codex, and Kiro directories on macOS). |
| `--isolate-home` | Force that per-worker isolation even for the `default` id (a distinct id already implies it). |
| `--dry-run` | Survey and print the picker's decision; act on nothing. |

## Where analyses run

A Procyon analysis runs inside the container its plan pins by digest. The code
repository has one entry point for that, `scripts/run_analysis.py`, and every
code-writing prompt ends with it:

```bash
python3 scripts/run_analysis.py <Area>/<AnalysisName> --sample ci
```

The worker starts no container, submits no job, holds no cluster credential and
looks at no image. It does three things: it finds a runtime, refuses a
code-writing round when there is none, and passes the settings below to the
agent's environment, where that script reads them as its defaults. A setting
that is unset stays unset.

| Setting | Meaning |
| --- | --- |
| `PROCYON_CONTAINER_RUNTIME` | `apptainer`, `docker`, `podman`, or `none` (the worker is already inside the container, for example in `eic-shell`). Unset: the first of `apptainer`, `docker`, `podman` on `PATH`. Any other value is an error. |
| `PROCYON_APPTAINER_CACHEDIR` | Where Apptainer keeps images; also exported as `APPTAINER_CACHEDIR`. On a cluster it must be on a filesystem the compute nodes see. Default: Apptainer's own. |
| `PROCYON_SNAKEMAKE_PROFILE` | A Snakemake profile directory, passed to each run as `--profile`. Default: none; jobs run where the round runs. |
| `PROCYON_SLURM_ACCOUNT`, `PROCYON_SLURM_PARTITION` | Passed to each run as `--slurm-account` and `--slurm-partition`, which make it submit jobs through Snakemake's Slurm executor. |
| `PROCYON_IMAGE_SOURCE` | `auto`, `cvmfs` or `registry`: where Apptainer takes the plan's image from (see below). It matters only under Apptainer. Unset: `auto`, the script's default. Any other value is an error, and a code-writing round is refused. |

Under Apptainer the image can come from two places, and `scripts/run_analysis.py`
decides between them (`--image-source`, default from `PROCYON_IMAGE_SOURCE`):

- `auto` uses the unpacked copy of the plan's image on CVMFS,
  `/cvmfs/singularity.opensciencegrid.org/eicweb/eic_xl:<plan tag>` (the mapping
  is `[container.cvmfs]` in the code repository's `procyon.toml`), when that copy
  is there **and** is the pinned image: its `.singularity.d/labels.json` must
  carry an `org.opencontainers.image.base.digest` equal to the digest the plan
  pins. Then nothing is built. Otherwise it builds the image from the registry
  by digest, which takes about 14 GB and twelve minutes the first time and is
  kept in the Apptainer cache.
- `cvmfs` requires that verified copy and fails without it.
- `registry` never uses CVMFS.

`procyon doctor` reports the runtime it found, the image cache directory, the
image source with whether `/cvmfs/singularity.opensciencegrid.org` is readable
on this host, and whether `sbatch` is on `PATH`. The CVMFS line is informational
under `auto` and `registry`: without CVMFS, Apptainer builds from the registry.
Under `cvmfs` an unreadable CVMFS is flagged, because every Apptainer run would
fail. The worker checks only that the directory is readable; whether the copy of
a given plan's image is there and carries the pinned digest is the script's
check, made per run.

What has and has not been run, according to the code repository: the entry point
has run the `ci` sample under Docker, Podman and Apptainer on a GitHub runner. The
profile and Slurm mode, which runs Snakemake on the host and each job in
Apptainer, **has never run on a cluster**, from this worker or by hand. Building
an image from the registry under Apptainer produced an image file of about 14 GB
in about 12 minutes there; give the cache directory that much room where CVMFS
is not used. The CVMFS copy of `26.11.0-stable` carried exactly the pinned
digest when the code repository's maintainers checked it on a GitHub runner, and
Apptainer ran it without building anything; the first use of a cold CVMFS cache
took 9 minutes there. None of this has been run from this worker. A runtime named
explicitly but missing from `PATH` is flagged by `procyon doctor` and not refused
by the worker: the round starts, and `scripts/run_analysis.py` fails if it cannot
find it.

## Analysis backpressure

The open-PR backpressure limit follows the analysis scope you select. A pinned
area counts only your open PRs identified for that area; an all-areas or
automatic run counts analysis PRs in every non-skipped area. Drafts, PRs that
implement no plan (`Analysis: none`), and PRs for plans outside the selected
scope do not consume its authoring limit.

A PR's area is read from its description: the `Analysis: <Area>/<AnalysisName>`
line, else its `procyon-target` marker. A PR on an `analysis/` branch that
carries neither, or whose line and marker disagree, counts conservatively in
every scope.

The limit is 8 open PRs per scope by default. Set `$PROCYON_MAX_OPEN_PRS`
to change it. That is useful when several workers author into the same scope,
or when PRs wait long for review or merge. It is per worker, so one can be
given its own value through its `workers.toml` `env` table.

## The plans pin

The `bump` stage reads three things: the commit `plans.lock` pins on `main` of
`eic/Procyon`, the head of `main` of `eic/ProcyonAnalyses`, and how the two
compare. The survey caches that answer for ten minutes per worker
(`$PROCYON_PLANS_PIN_TTL`, seconds); the round that would open a PR reads it
again, live, before it claims anything.

A bump PR is opened only when the pin is strictly behind, no open PR has a head
branch starting with `bump-plans/`, and this worker has not already failed three
times on the same target commit. A pin that is not an ancestor of the plans
repository's `main` is never repaired by the worker: it says so and leaves it to
a human. The branch is `bump-plans/<first 12 characters of the new commit>-<worker id>`.

## What the worker reads from a pull request

- **The build signal.** The head commit's check runs and commit statuses named
  `build`, `analyses`, `reproduce` and `reproduce (<Area>/<AnalysisName>)`. A
  head is green when a `build` result exists, every `build` result succeeded, and
  every other one succeeded or was skipped. It is red when any of them failed.
  When GitHub reports more than 100 checks on a commit the worker cannot see them
  all and treats the head as not green.
- **The plan.** The `Analysis:` line and the
  `<!--procyon-target:v1 {"analysis":"<Area>/<AnalysisName>","id":"<target id>"}-->`
  marker, as `COORDINATION.md` of the code repository defines them.
  `scripts/gh-safe-pr-create`, the only way an agent opens a PR, refuses a
  description without the `Analysis:` line, and an analysis PR without a marker
  that carries both fields.
- **The review.** The newest comment carrying `<!--procyon-scoreboard-->`,
  whoever posted it, and the JSON in its `<!--procyon-meta:v1 ...-->` block.
  Its `needs` field, when present, names per rubric who can act on the open
  findings (`author`, `plan`, `stack`, `input`, `environment`, `framework`).
- **Tracker links.** Every
  `<!--procyon-blocked-on:v1 {"issue":"eic/ProcyonTracker#<n>"}-->` marker in the
  description. When every rubric with an adverse verdict needs someone other
  than the author and one of the linked issues is open, the fix stage leaves the
  PR alone until its head changes or the issue closes. An agent adds the marker
  with `scripts/gh-safe-pr-blocked-on`, and files the issue with
  `scripts/gh-safe-issue-create`, which writes to the tracker only.
- **Status labels.** The dashboard counts the labels `awaiting-CI`,
  `awaiting-review`, `review-in-progress`, `ci-failed`, `awaiting-author` and
  `ready-to-merge`. Nothing in Procyon applies them today, so every PR shows as
  unlabeled. The same goes for the `needs-rebase` label and the review bot's
  "merge-queue recovery" comment, which upstream's merge sweep uses to ask for a
  rebase of a branch that does not conflict: the worker still honours them, and
  nothing in Procyon produces them.

## The claim namespace

Two workers must not spend two subscriptions fixing the same PR or opening the
same bump. They avoid it by taking a lease before they start: a custom git ref
`refs/procyon-claims/<key>` in some repository both of them can push to, acquired
with an atomic compare-and-swap (see `scripts/claim.sh`). Which repository that
is decides how far de-duplication reaches, and the worker picks it like this:

1. `$CLAIM_REPO`, verbatim, if you set it.
2. [`eic/procyon-claims`](https://github.com/eic/procyon-claims), the shared
   namespace, if your account can push there.
3. Otherwise your own fork, which you can always push to. Then you de-duplicate
   across your own workers, and only those.

The shared namespace exists, and push access to it is **granted by hand by a
maintainer**. Nothing grants it automatically: there is no `claims-access`
workflow and no App, as upstream has, so a merged pull request does not open it
for you. Ask a maintainer of `eic/Procyon` for access; until you have it your
workers claim in your fork, coordinating with each other and with nobody else's.
`COORDINATION.md` of the code repository says the same from its side.

The worker never asks for access and never invites anyone. Each process looks
once: it reads the repository's permissions for your account and, if it cannot
push, reads your pending repository invitations. If one of them is to exactly
`eic/procyon-claims` it accepts that one (a collaborator grant to an outside
account arrives as an invitation, which expires unaccepted after seven days) and
looks again; it touches no other invitation. A repository it cannot see (while
it is private, to an account without access) reads the same as one it cannot
push to: two reads, no write, and the fork. `procyon doctor` makes the same
check and says which namespace this host would use. Set `CLAIM_REPO` to pin a
namespace of your own, for instance one that two operators agree to share.

The keys the worker itself takes are `branch/<pr>` for work on a PR and
`bump/plans` for opening a bump PR. The second has no upstream counterpart;
`COORDINATION.md` of the code repository lists both.

An authoring agent is also told to claim its target, as
`author/<Area>/<AnalysisName>/<target-id>`, through `scripts/claim.sh`. That
claim goes to the same namespace: an analysis round puts the repository chosen
above into the agent's environment as `CLAIM_REPO`, which is the variable the
script reads, and your own `CLAIM_REPO` is passed on as it is. So the author
claim is seen by every operator when your account can push to
`eic/procyon-claims`, and by your own workers when it lands in your fork. This
is as `COORDINATION.md` of the code repository has it, and it differs from the
upstream worker, where the agent's claim goes to the canonical repository and
does nothing for an account that cannot push there.

Two limits. The worker does not renew the agent's claim, as it does its own: it
lapses after the script's default lease of 25 minutes unless the agent renews
it, and a round usually outlasts that, so the target marker in the pull request
body and the scan of open pull requests remain what a second author is stopped
by. And `scripts/claim.sh` run by hand, with no `CLAIM_REPO`, writes to the
shared claims repository, so it exits 2 for an account without push access there.

Claims are cooperative and fail-open. Honouring one only avoids duplicate work;
the guarantee that two workers cannot clobber each other's branch is the
`--force-with-lease` CAS in `git-safe-push`, which does not depend on claims at
all. So a claim that cannot be acquired (a namespace this account cannot push to,
a GitHub outage) is logged and the round proceeds unclaimed.

## Intention issues

These are a different mechanism from the leases above: a coarse, human-visible
statement of intent rather than a per-task lock.

An open issue in the plans repository labelled `intention` (its issue template
is "Intention") names a plan under "Analysis plan" and the targets its author
means to work on under "Targets in scope". The worker treats such an issue as
held by its assignees, or by its author when it has none. When an analysis
round has one area, pinned or picked at random, the worker lists the targets
other people hold there and tells the agent not to author them. "You" is your own `gh auth` identity. If you run workers
under several accounts, or coordinate with someone whose intentions you are
fulfilling, list those logins with `--analysis-extra-identities` so the worker
does not avoid your own side's claims. This is cooperative and fail-open: an
unreadable issue list is logged and the round goes on. `--ignore-claims` or
`PROCYON_RESPECT_CLAIMS=false` opts out. An all-areas round is given no such
list; its prompt has the agent read the Intention issues of the plan it settles
on.

## Codex model selection

The committed Codex authoring profile defaults to `gpt-6-sol`. Before the real
authoring task, the worker makes a tiny read-only Sol access probe and caches the
result for one hour for that worker and ChatGPT account. It selects
`gpt-6-luna` only after two consecutive structured 400, 403, or 404 rejections
that identify a model-access problem. Rate limits, server errors, context errors,
malformed output, and ordinary failures pause the round without downgrading. Both
probes are read-only, and the real authoring prompt is always executed exactly
once.

An explicit `--author-model`, `PROCYON_AUTHORING_CODEX_MODEL`, or legacy
`PROCYON_CODEX_MODEL` is a pin: it bypasses both the probe and the fallback.

A generic authoring override is rejected with `--agent auto`, because the model
or effort may not apply to whichever provider quota selection picks.

## Kiro exact-model selection

Kiro is explicit-only. The committed authoring default is `gpt-5.6-sol` at high
effort; `--author-model claude-opus-5` selects Kiro's current exact Opus ID.
Before a launch, Procyon runs
`kiro-cli chat --list-models --format json` and requires the requested exact ID
to be present. That command sends no prompt. A missing entitlement pauses the
round instead of invoking Kiro Auto or silently downgrading.

Reviews use the independent `PROCYON_REVIEW_KIRO_MODEL` pin, defaulting to the
same exact Sol ID. It is the only review model the worker chooses: for every
other reviewer the review engine applies its own default. Use `KIRO_API_KEY` for headless authentication or
`kiro-cli login` for a persisted browser login.

## Local models

`--agent local` runs [`pi`](https://github.com/badlogic/pi-mono) against a
self-hosted, OpenAI-compatible endpoint, such as vLLM behind a LiteLLM proxy
on a cluster node. The endpoint is described by an env file that the serving
side rewrites whenever it moves. Point `$PROCYON_LOCAL_ENDPOINT_FILE` at it:

```sh
export OPENAI_BASE_URL="http://10.0.33.174:4000/v1"   # or OPENAI_API_BASE
export OPENAI_API_KEY="sk-..."
export OPENAI_MODEL="my-local-model"                  # the alias the proxy serves
```

The worker parses the file without running it, and re-reads it every round,
so a serving job that lands on another node is picked up without a restart.

There is no subscription to pace against. Before each round the loop probes
`/v1/models`. While the file is absent (the serving job removes it when it
ends), the endpoint does not answer, or it does not list the model, the worker
waits instead of launching a round. Only an unset
`$PROCYON_LOCAL_ENDPOINT_FILE` or a file without a base URL stops it. When the proxy is LiteLLM, the
log also names the weights behind the alias (for example
`my-local-model → Qwen/Qwen3-Coder-Next`), so it is clear which model wrote
a change even when the alias is reused for different weights.

Each round gets a private pi config directory with a generated `models.json`.
The key reaches pi only through `$PROCYON_LOCAL_API_KEY` in its
environment, never in a file, and `OPENAI_API_KEY`/`ANTHROPIC_API_KEY` are
removed. `--author-model` (or `$PROCYON_AUTHORING_LOCAL_MODEL`)
overrides the file's alias. Effort is not supported.

One limit, for now:

- **Authoring only.** Reviews go through the review engine, which has no local
  provider, so `--agent local` needs an explicit `--only` without `review`
  (e.g. `--only fix-ci,fix` or `--only analysis`).

`pi` and Node can live in the worker's own venv (`pip install nodeenv`,
`nodeenv -p --prebuilt`, then `npm install -g @mariozechner/pi-coding-agent`).
The worker then finds `pi` beside its interpreter and launches it with that
venv's `node`, without putting the venv's `bin/` on the agent's `PATH`.
`$PROCYON_PI` names another `pi`.

The availability probe also checks that the server accepts tool calls. pi drives every round
through tools, so a vLLM started without `--enable-auto-tool-choice` and the model's
`--tool-call-parser` counts as unavailable (the worker waits and logs why) rather than failing
rounds against PRs. Each round tells pi the server's real context window. vLLM states its
`max_model_len` when it refuses an impossible `max_tokens`, and the worker reads it from there.
It falls back to 32768 when the server does not say, and `$PROCYON_LOCAL_CONTEXT` pins it.

## Credit usage

`procyon usage [--provider kiro|openrouter] [--json]` is a prompt-free,
read-only telemetry command. `--provider` is repeatable and defaults to both.
`--kiro-burn-rate CREDITS` and `--openrouter-burn-rate USD` add estimated rounds
remaining to the report; they do not pace or select a provider. The equivalent
environment defaults are `PROCYON_KIRO_BURN_RATE` and
`PROCYON_OPENROUTER_BURN_RATE`.

Kiro usage comes from the CLI's ACP extension and retains fractional credit
values. OpenRouter's inference key reports key usage/limits; an optional
`OPENROUTER_MANAGEMENT_KEY` adds account-wide purchased-credit telemetry.

## Codex accounts

`--account EMAIL_OR_ID` (or `PROCYON_ACCOUNT`) requires the Codex credential to
belong to a particular account, and exits the round before spending anything if
it does not. It checks; it never switches. This is Codex-only because its
credential carries the account identity, where `codex login status` prints only
"Logged in using ChatGPT". `procyon doctor` shows which account the current
credential is for.

To change accounts outright, `codex logout && codex login`. Two things to know:
the browser flow has no account picker, so it completes as whichever ChatGPT
account your browser is already signed into, and `codex logout` revokes the old
session rather than merely forgetting it locally.

To run Procyon on one account while your interactive `codex` keeps another, give
it a private credential directory instead of logging out:

```bash
CODEX_HOME=~/.codex-procyon codex login
CODEX_HOME=~/.codex-procyon procyon work --agent codex --account you@example.com
```

## Environment variables

Flags win over these. Most are tuning knobs with sane defaults.

| Variable | Default | Effect |
| --- | --- | --- |
| `PROCYON_AGENT` | `auto` | Default for `--agent`. |
| `PROCYON_ACCOUNT` | _(unset)_ | Default for `--account`. |
| `CODEX_HOME` | `~/.codex` | Codex config/credential source. Point it at a private directory to give Procyon its own Codex account without disturbing the one your interactive `codex` uses. |
| `PROCYON_WORKER_ID` | _(unset)_ | Pin the id; when unset, `work` takes the lowest free slot, zero-padded (`worker01`, `worker02`, …). |
| `PROCYON_FORK` | auto-created | Point at an existing fork instead of the one the worker creates. |
| `PROCYON_ANALYSIS_ONLY` | _(unset)_ | The single plan area for `--analysis-only`. Unset = a fresh random area each round among those with an active plan at the pinned commit (falls back to all areas if that can't be read); `""` = all areas. |
| `PROCYON_ANALYSIS_SKIP` | _(unset)_ | Comma-separated plan areas to exclude, for `--analysis-skip`. |
| `PROCYON_ANALYSIS_EXTRA_IDENTITIES` | _(unset)_ | Comma-separated extra GitHub logins whose Intention issues count as the worker's own. |
| `PROCYON_RESPECT_CLAIMS` | `true` | Whether analysis workers avoid targets in other people's Intention issues; `false` is the same as `--ignore-claims`. |
| `PROCYON_PR` | _(unset)_ | Comma-separated pull request numbers for `--pr`. |
| `PROCYON_QUOTA_CMD` | — | Default for `--quota-cmd`. |
| `PROCYON_AUTO_REFRESH` | _(unset)_ | `1` is the same as `--auto-refresh`. |
| `PROCYON_CLAUDE_CONFIG_DIR` | _(unset)_ | Default for `--claude-config-dir`. |
| `CLAUDE_REFRESH_SKEW_S` | `ROUND_TIMEOUT` + 1800 | How long before expiry `--auto-refresh` renews the Claude access token (seconds). |
| `PROCYON_CLAUDE_NO_WEEKLY_CAP` | _(unset)_ | `1` is the same as `--claude-no-weekly-cap`. |
| `PROCYON_NO_UPDATE_CHECK` | _(unset)_ | `1` stops `workers status` and the dashboard from checking PyPI for a newer release. See [upgrading](workers.md#upgrading). |
| `PROCYON_CLAUDE_WEEKLY_SCOPE` | _(unset)_ | Model-scoped weekly cap (e.g. `Fable`) to pace the weekly window on instead of the overall weekly. See [quota and pacing](quota.md#a-model-with-its-own-weekly-budget-procyon_claude_weekly_scope). |
| `PROCYON_GEMINI_NO_RENEW` | _(unset)_ | `1` stops the pacer from running `agy models` to renew an expired Gemini (Antigravity) access token. See [quota and pacing](quota.md#keeping-the-gemini-token-alive). |
| `PROCYON_PACE` | _(unset)_ | Pacing curve for `--pace` (`time%:budget%` points); unset = `60:40`. |
| `PROCYON_RESET_STAGGER_S` | `900` | Spread of the per-worker offset added to a quota-held worker's wake-up, so workers on one account do not all launch the moment a window resets; `0` turns it off (see [waking after a reset](quota.md#waking-after-a-reset)). |
| `PROCYON_RESET_OFFSET_S` | _(computed)_ | This worker's own offset in seconds, overriding the computed one; set it per worker in `[workers.env]`. |
| `PROCYON_STREAM` | — | `1` is the same as `--stream`. |
| `CLAUDE_CONFIG_DIR` | `~/.claude` | Claude config/credential source (account switching). |
| `PROCYON_FIX_LOCAL_REVIEW` | `1` | `0` drops the pre-push step from fix rounds: once its checks are green and committed, the agent runs `scripts/review-local <pr> <blocking rubrics>` (ProcyonReview's `--local` mode) and pushes after a PASS, at most two runs a round. |
| `PROCYON_LOCAL_REVIEWER` | `claude` | The `--reviewer` that `review-local` passes to the engine. |
| `PROCYON_REVIEW_FROM` | `git+https://github.com/eic/ProcyonReview` | The `uvx --from` source `review-local` fetches the engine from. |
| `PROCYON_CLAUDE_CMD` | `claude` | The `claude` executable for host rounds; split as a shell word list, the usual flags appended. |
| `PROCYON_INHERIT_CLAUDE_CONFIG` | _(unset)_ | `1` gives an isolated worker your own `CLAUDE.md`, `settings.json`, and skills instead of its own. Off by default: a round should not depend on whose config dir it ran from, and personal instructions can contradict the task prompt. |
| `PROCYON_AUTHORING_CODEX_MODEL` / `PROCYON_AUTHORING_CODEX_EFFORT` | `gpt-6-sol` (Luna fallback) / `high` | Codex authoring profile. An explicit model disables automatic fallback; unrelated host configuration remains available. |
| `PROCYON_AUTHORING_CLAUDE_MODEL` / `PROCYON_AUTHORING_CLAUDE_EFFORT` | `claude-opus-5-5` / `high` | Claude authoring profile; the default is an exact model rather than the moving `opus` alias. |
| `PROCYON_AUTHORING_KIRO_MODEL` / `PROCYON_AUTHORING_KIRO_EFFORT` | `gpt-5.6-sol` / `high` | Exact Kiro authoring profile. `claude-opus-5` selects Opus; Kiro Auto is never used. |
| `PROCYON_REVIEW_KIRO_MODEL` | `gpt-5.6-sol` | Exact Kiro review-model pin, independent of authoring. |
| `PROCYON_CODEX_MODEL` | _(deprecated)_ | Legacy fallback for the Codex authoring model only. Prefer `PROCYON_AUTHORING_CODEX_MODEL`. |
| `DEEPSEEK_MODEL` / `MINIMAX_MODEL` | `deepseek/deepseek-v4-pro` / `minimax/minimax-m3` | OpenRouter model ids for those agents. |
| `OPENROUTER_API_KEY` | — | Required for `--agent deepseek\|minimax`. |
| `OPENROUTER_MANAGEMENT_KEY` | — | Optional management key for account-wide `procyon usage` credit totals; never passed to an agent. |
| `KIRO_API_KEY` | browser login | Optional headless Kiro credential. Procyon isolates the browser store when set so the key wins deterministically. |
| `PROCYON_KIRO_HOME` / `PROCYON_KIRO_DATA_DIR` | per-worker when isolated | Internal redirects for Kiro settings and its platform-native browser-auth SQLite store. |
| `PROCYON_KIRO_BURN_RATE` / `PROCYON_OPENROUTER_BURN_RATE` | _(unset)_ | Observability-only default burn rates for `procyon usage`; never used by the loop pacer. |
| `PI_RUN` | `~/.claude/skills/pi/scripts/run.sh` | The `pi` runner for OpenRouter agents on the host. |
| `PROCYON_LOCAL_ENDPOINT_FILE` | — | Required for `--agent local`: the env file describing the endpoint (`OPENAI_BASE_URL`, `OPENAI_API_KEY`, `OPENAI_MODEL`). See [local models](#local-models). |
| `PROCYON_PI` | `pi` on `PATH`, else beside the worker's interpreter | The `pi` executable for `--agent local`. |
| `PROCYON_LOCAL_CONTEXT` / `PROCYON_LOCAL_MAX_TOKENS` | the server's `max_model_len` (else `32768`) / a quarter of the window, at most `16384` | Context window and output limit declared to pi for the local model. By default the window is read from the server each round. |
| `PROCYON_REVIEW_ENGINE_DIR` | — | Use a local `procyon-review` checkout instead of fetching the engine from `eic/ProcyonReview`. |
| `PROCYON_CONTAINER_RUNTIME`, `PROCYON_APPTAINER_CACHEDIR`, `PROCYON_SNAKEMAKE_PROFILE`, `PROCYON_SLURM_ACCOUNT`, `PROCYON_SLURM_PARTITION`, `PROCYON_IMAGE_SOURCE` | _(unset)_ | How an analysis runs; see [where analyses run](#where-analyses-run). |
| `PROCYON_PLANS_PIN_TTL` | `600` | How long the survey reuses its reading of the plans pin (seconds); see [the plans pin](#the-plans-pin). |
| `PROCYON_TRACKER_REPO` | `eic/ProcyonTracker` | The repository agents file tracked issues in, and whose open issues park a fix round. |
| `PROCYON_OPEN_PR_PAGE` | `100` | Pull requests per page of the open-PR query. That query asks for each head's checks; lower this if GitHub rejects it as too costly. |
| `PROCYON_SANDBOX` | _(unset)_ | Upstream's switch for the Bubble sandbox. `bubble` is refused, like `--bubble`. |
| `PROCYON_POLL` | `300` | Seconds between quota checks while the loop waits. |
| `PROCYON_CLAUDE_USAGE_SHARE_S` | `300` | How old a sibling worker's Claude usage reading may be and still be reused instead of fetched (see [sharing one usage reading](quota.md#sharing-one-usage-reading)). |
| `PROCYON_CLAUDE_STALE_GATE_S` | `600` | How old a cached Claude usage reading may be and still authorize a launch; older, a permissive reading waits as unknown (see [sharing one usage reading](quota.md#sharing-one-usage-reading)). Also bounds the age of a [spend-journal reading](quota.md#the-spend-journal) that stands in for the endpoint. |
| `PROCYON_CLAUDE_SPEND_JOURNAL` | set by the worker | The path of the account's `spend.jsonl`, given to the host review engine so it journals each Claude call. Not an operator setting. |
| `PROCYON_SALVAGE_DIR` | `<install>/state/salvage` | Where the unpushed work of interrupted PR rounds is kept for the PR's next round (see [README: interrupted rounds](../README.md#interrupted-rounds)). Shared by every worker of the install. |
| `PROCYON_CLAUDE_CREDIT_GUARD_PCT` | `75` | While the account has usage credits enabled, a window at or above this percentage blocks launches until it resets (see [usage credits](quota.md#usage-credits)). |
| `PROCYON_CLAUDE_ACCOUNTS_DIR` | `<install>/state/claude-accounts` | Where workers keep quota state shared per Claude account (usage reading, its lock, bootstrap reservation) when their login names the account. Workers on separate logins for one account share it. |
| `PROCYON_CLAUDE_ALLOW_CREDITS` | _(unset)_ | `1` lets workers launch near a plan limit even with usage credits enabled, i.e. spend credits; turns the credit guard off. |
| `PROCYON_ROUND_TIMEOUT` | `5400` | Hard cap per round (seconds). |
| `PROCYON_MAX_OPEN_PRS` | `8` | Open PRs in the selected scope at which authoring stops (see [analysis backpressure](#analysis-backpressure)). |
| `PROCYON_GRACEFUL_RESTART_TIMEOUT` | `ROUND_TIMEOUT` + 600 | Seconds a graceful restart (a changed definition, `workers restart --after-round`) waits for the worker to stop between rounds before stopping it outright. |
| `PROCYON_INTERROUND` | `20` | Minimum gap after a productive round (seconds). |
| `PROCYON_BACKOFF_BASE` / `PROCYON_BACKOFF_MAX` | `30` / `900` | The escalating no-progress back-off (seconds). |
| `PROCYON_GH_MIN_BUDGET` | `200` | GitHub requests (REST core and GraphQL) the loop requires before launching a round; below it on either bucket, the loop waits for the hourly reset. |
| `PROCYON_GH_INROUND_WAIT` | `900` | Cap on how long a single `gh` call waits in place for a secondary rate limit to clear (seconds). Primary limits return immediately so the loop can wait for them before another round. |
| `PROCYON_META_TTL` | `120` | How long a cached scoreboard stays fresh (seconds). |
| `CLAIM_REPO` | automatic | The repository holding this worker's cooperative claim leases. Without an override it is the shared namespace `eic/procyon-claims` once your account has push access there, which a maintainer grants by hand, and your own fork until then. See [the claim namespace](#the-claim-namespace). |
| `CLAIM_TTL` / `CLAIM_HEARTBEAT` | `1500` / `300` | Branch-claim lease TTL and heartbeat interval (seconds). |

Worker configuration paths (`PROCYON_WORKERS_CONFIG`, `PROCYON_CONFIG_HOME`,
`PROCYON_WORKERS_STATE_DIR`, `PROCYON_RUNTIME_DIR`) are documented in
[the workers documentation](workers.md).
