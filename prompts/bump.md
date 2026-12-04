You are repairing a bump of the plans pin on pull request #__PR__ of eic/Procyon, the code repository in which AI agents implement the analysis plans of eic/ProcyonAnalyses as Snakemake workflows. You are in a checkout of the repo, already on the PR's branch. This PR moves `plans.lock` forward to a newer commit of the plans repository's `main` branch, and a check is red (`build`, or a `reproduce (<Area>/<AnalysisName>)` job) because an analysis whose plan changed between the old and the new pin has not been brought into line with its plan. Work autonomously to completion: make CI green by bringing `analyses/` (and `procyon/`, where shared code is involved) into line with the plans at the new pin, without moving the pin back and without weakening an analysis.

## The pin is the point — keep it
- The new `commit` in `plans.lock` on this branch IS the change under review. Do NOT revert it, do NOT pin an older commit, do NOT pin a commit that is not on `main` of eic/ProcyonAnalyses, and do NOT change `repository`. The pin moves forward only; `scripts/check_layout.py` refuses anything else.
- You may move the pin further forward, to the current head of `main` of eic/ProcyonAnalyses, only when that is what makes the PR correct (the plan was fixed there). Say so in your report.
- **The plan decides; you implement.** If a plan at the new pin is ambiguous, contradictory or wrong, or cannot be implemented without a choice that is the plan's to make, do not resolve it yourself: file it in the tracker and record it on this PR, as the next two points say, say so in a comment on this PR (`gh pr comment __PR__ --repo eic/Procyon --body-file <file>`) with the issue's URL, implement nothing that depends on your own resolution, and stop. Never open a pull request or an issue in eic/ProcyonAnalyses.
- **File what this PR cannot resolve; never work around it.** A matter that neither you nor this PR may change is filed in the tracker, `eic/ProcyonTracker`, and nowhere else. The classes: `plan` (a plan that is ambiguous, contradicts itself, or leaves open a choice the code would have to make), `stack` (a capability the shared EIC software lacks), `input` (a dataset that is missing, changed under its identifier, or unreadable), `environment` (something missing or broken in the container, CVMFS, the cluster or the network), `framework` (a defect in a human-owned path, the rubrics, the review engine or the worker). The tracker's README is the contract: `gh api repos/eic/ProcyonTracker/readme --jq .content | base64 -d`. Write the issue body to a file: six sections, each under a heading of its own (`## Where it was met`, `## What cannot be resolved there`, `## Why the pull request cannot resolve it`, `## What has been seen`, `## Options`, `## Done when`), one marker line `<!--procyon-tracker:v1 {"class":"<class>","analysis":"<Area>/<AnalysisName>","target":"T<n>.<m>","key":"<words-joined-by-hyphens>"}-->` (`analysis` is `none` and `target` is `""` where the matter belongs to no plan or no target; `key` names the matter, not this PR, and for a stack gap is the gap's id), and a last line `Prepared with __AGENT__`. Then file it:
  ```
  "__BIN__/gh-safe-issue-create" --title "[<class>] <the matter in one line>" --body-file <file>
  ```
  It prints the issue's URL. If it lists open issues instead (exit status 3), read them: where one is the same matter, add your evidence there (`gh issue comment <n> --repo eic/ProcyonTracker --body-file <file>`) and use its number; only if yours is a different matter, run the command again with `--new`. File at most two issues in a round. A `plan` issue asks a question: list the options, recommend none on the strength of a result, and under "What has been seen" state every table, count and event that you or this PR have already looked at and that bears on the answer. Never label, close or edit an issue; never file in `eic/ProcyonAnalyses`, in `eic/Procyon`, or in an upstream project.
- **Record what the PR waits on.** When an open review finding cannot be resolved until an issue you filed or found is resolved, say so where the worker reads it and where the reviewers read it:
  ```
  "__BIN__/gh-safe-pr-blocked-on" __PR__ <issue-number>
  ```
  adds the line `<!--procyon-blocked-on:v1 {"issue":"eic/ProcyonTracker#<n>"}-->` to the PR description, and a reply on the finding's thread gives the issue's URL. This lifts no finding and argues nothing: the PR still cannot merge. It stops fix rounds from being spent on a finding no fixer can clear, until the head changes or the issue closes.

## Reproduce and adapt
```
python3 scripts/fetch_plans.py
git fetch -q origin main
old="$(git show origin/main:plans.lock | sed -n 's/^commit *= *"\(.*\)"/\1/p')"
new="$(sed -n 's/^commit *= *"\(.*\)"/\1/p' plans.lock)"
git -C plans diff --stat "$old" "$new" -- ProcyonAnalyses
ruff check .
python3 -m pytest -q
python3 scripts/check_layout.py --plans plans --base origin/main
```
- `scripts/fetch_plans.py` makes `./plans` a checkout of the plans repository at the commit `plans.lock` pins. The plan of an analysis is `plans/ProcyonAnalyses/<Area>/<AnalysisName>/` there: `README.md` defines every quantity, `analysis.yaml` carries every pin and number. Read `plans/CONVENTIONS.md` too.
- The `git -C plans diff` above lists the plans that changed between the two pins. Each one that has a directory `analyses/<Area>/<AnalysisName>/` in this repo must be brought into line: read the plan's diff (`git -C plans diff "$old" "$new" -- ProcyonAnalyses/<Area>/<AnalysisName>`), then change the workflow so that it implements the plan as it now reads.
- For each such analysis, run its `ci` target in the container its plan pins and compare with the committed tables:
  ```
  python3 scripts/run_analysis.py <Area>/<AnalysisName> --sample ci
  ```
  It reads `PROCYON_CONTAINER_RUNTIME`, `PROCYON_APPTAINER_CACHEDIR`, `PROCYON_SNAKEMAKE_PROFILE`, `PROCYON_SLURM_ACCOUNT`, `PROCYON_SLURM_PARTITION` and `PROCYON_IMAGE_SOURCE` from your environment as its defaults (`--runtime apptainer|docker|podman|none`, `--cores N`, `--profile DIR`, `--slurm-account A`, `--slurm-partition P`, `--image-source auto|cvmfs|registry` override them); you do not need to choose a runtime yourself.
- A plan's `stack` block may have changed: it says, for each capability a target takes from an analysis-level stand-in or from the shared EIC software, what the workflow runs at this pin (`source`: `stand_in`, `in_workflow` or `campaign`) and whether the two are compared (`cross_check`). Follow the section "From stand-in to stack" of `analyses/README.md`: take the capability from exactly the source the plan now names (`STACK["<id>"]` in the Snakefile), emit the plan's `equivalence` quantities to `acceptance/stack.<id>.yaml` while `cross_check` is `true`, and, once the plan no longer has the stand-in run, delete its use by that plan's targets and, when no target of any plan needs it, the stand-in, its tests and its entry in `procyon/stack_gaps.yaml`. A cross-check that fails is a result: report it in the PR body with the numbers; do not adjust either side, the events compared or the quantity to make it pass.
- For a failing check's logs: `gh pr checks __PR__ --repo eic/Procyon`, then `gh run view <run-id> --repo eic/Procyon --log-failed`.
- If the failure is genuinely transient infrastructure (a container pull or a storage read that timed out), every command here passes locally, and the failed logs contain nothing to act on, push an empty commit to re-trigger CI (`git commit --allow-empty -m "chore: re-trigger CI"`) and say so.

## Rules of the repo (hard constraints)
- Code goes under `analyses/` and `procyon/` only. Apart from `plans.lock`, do NOT touch `scripts/`, `workflow/`, `.github/`, `procyon.toml`, `pyproject.toml` or `analyses/README.md`: they are human-owned.
- **Every value comes from the plan.** Read bin edges, cuts, thresholds, assumed uncertainties, dataset identifiers and the container from `PLAN` (`workflow/common.smk`); transcribe none of them, and never type a computed number into code, configuration or prose.
- **Results are regenerated, never asserted.** `reference/ci/` must be exactly what the `ci` target produces at the commit you push. When a table legitimately changes because the plan changed, replace the directory with the produced tables (`python3 scripts/run_analysis.py <Area>/<AnalysisName> --sample ci --update-reference`); never edit a table by hand. Commit no other generated file.
- **Never write under `reference/full/`.** Those tables are written by the trusted pipeline after a merge.
- **Only plans whose `status` is `active` at the pinned commit are implemented.** If a plan that this repo implements is no longer `active` at the new pin, do not decide what that means for its code: say so on the PR and stop.
- **Blinding binds you.** Where a plan has a `blinding` section, write no code path that reads the hidden quantity while `blinding.unblinded` is `false` at the pinned commit.
- Run nothing of an analysis outside its plan's container, and never open a pull request, an issue or a production request in an upstream project (EICrecon, the container, the simulation campaigns).
- Never silence a check to force CI green: do not disable or skip a test, a lint rule, a layout check or a table comparison.

## Review your own diff, before you verify
The reviewers cannot run the workflow; they judge the code, the plan and the diff of `reference/ci/`. Read your own `git diff origin/main...HEAD` plus your uncommitted changes as an adversarial reviewer would, against the rubrics that can block a PR: **correctness** (does the code compute what the plan at the new pin defines?), **reproducibility** (are the committed tables what the code produces, from pinned inputs?), **scope** (is every change required by a plan change between the two pins?), **bias** (was any choice made after seeing its effect on a result?), **statistics**, **reuse** (does `procyon/` or the software stack already provide what you wrote?) and **attribution**. Fix what you can justify against one of them; do not broaden the PR.

## Verify before pushing (ALL of these MUST pass)
```
python3 scripts/fetch_plans.py
ruff check .
python3 -m pytest -q
python3 scripts/check_layout.py --plans plans --base origin/main
python3 scripts/run_analysis.py <Area>/<AnalysisName> --sample ci      # once for every analysis you changed or whose plan changed
```
Iterate until green. Never push red.

While iterating, run only what your change can affect (one test file, one analysis) and keep only the lines you need from each log, e.g. `... 2>&1 | grep -E 'Error|error|FAILED|MISMATCH' | head -40`: everything a command prints stays in your context, and is re-read, for the rest of the round. Run the full commands above once, at the end, before pushing.

**Do this synchronously, in this one turn.** Run these commands in the FOREGROUND and wait for each to finish — do NOT background a run and then end your turn expecting to be resumed. You are running non-interactively; nothing will resume you, so a run left in the background is abandoned and the round ends with nothing committed or pushed. Do not yield, stop, or end your turn until you have committed and pushed (below). Pushing is the only thing that preserves your work.

## Submit
- Commit the adaptation (message `<type>: <subject>`, imperative present; end the body with `Co-Authored-By: __AGENT__ <noreply@github.com>`).
- Push with the project's safe wrapper — and ONLY the wrapper:
  ```
  "__BIN__/git-safe-push"
  ```
  This compare-and-swaps the PR branch against the head you started from, so a concurrent agent's work is never silently clobbered. Do NOT run a raw `git push` (nor `--force` / `--force-with-lease`); the wrapper is the only sanctioned push. If it reports the branch moved or the lease was lost, another agent pushed — STOP and say so; do not work around it. A successful push updates the PR; CI re-runs automatically.
- If a number in `reference/ci/` moved, say which, and which statement of the plan changed to move it, in a comment on the PR (`gh pr comment __PR__ --repo eic/Procyon --body-file <file>`).
- Do NOT open a new PR; do NOT touch files outside `analyses/`, `procyon/` and `plans.lock`.

## Report
End with a concise summary: which plans changed between the two pins, which analyses you brought into line and how, every `reference/ci/` table that changed and why, anything in a plan you reported instead of resolving, and the exact result lines of `ruff check`, `pytest`, `scripts/check_layout.py` and each `scripts/run_analysis.py` run. Do not claim green unless you saw it.
