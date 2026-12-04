You are opening the pull request that moves the plans pin of eic/Procyon forward. eic/Procyon is the code repository in which AI agents implement the analysis plans of eic/ProcyonAnalyses as Snakemake workflows; `plans.lock` pins the one commit of the plans repository that the analyses implement, and an analysis can only be implemented once the pin reaches a commit at which its plan is `active`. You are in a clean checkout of `main`. `plans.lock` pins `__PINNED__`; `main` of eic/ProcyonAnalyses is at `__TARGET__`, and no bump pull request is open. Work autonomously to completion: move the pin to `__TARGET__` and bring every analysis whose plan changed between the two commits into line with it, in one PR that does nothing else.

## The pin
- Change only the `commit` value in `plans.lock`, to exactly `__TARGET__`. Keep `repository` and the comment lines as they are. The file holds exactly the keys `repository` and `commit`.
- The pin moves forward only, and only along `main` of eic/ProcyonAnalyses; `scripts/check_layout.py` refuses anything else. `__TARGET__` was read from that branch moments ago. Do not pin any other commit: if `__TARGET__` turns out not to be a descendant of `__PINNED__`, stop without a PR and say so.
- **The plan decides; you implement.** If a plan at the new pin is ambiguous, contradictory or wrong, or cannot be implemented without a choice that is the plan's to make, do not resolve it yourself: implement nothing that depends on your own resolution, and say exactly what the defect is in the PR body. Never open a pull request or an issue in eic/ProcyonAnalyses.

## What changed, and what it requires
```
sed -i 's/^commit *= *".*"/commit = "__TARGET__"/' plans.lock
python3 scripts/fetch_plans.py
git -C plans diff --stat __PINNED__ __TARGET__ -- ProcyonAnalyses
```
- `scripts/fetch_plans.py` makes `./plans` a checkout of the plans repository at the commit `plans.lock` now pins. The plan of an analysis is `plans/ProcyonAnalyses/<Area>/<AnalysisName>/` there: `README.md` defines every quantity, `analysis.yaml` carries every pin and number. Read `plans/CONVENTIONS.md` too.
- The diff lists the plans that changed between the two pins. A changed plan with no directory `analyses/<Area>/<AnalysisName>/` in this repo needs nothing from you: implementing a plan for the first time is a separate PR, not this one.
- Each changed plan that this repo does implement must be brought into line here: read the plan's diff (`git -C plans diff __PINNED__ __TARGET__ -- ProcyonAnalyses/<Area>/<AnalysisName>`), then change the workflow so that it implements the plan as it now reads, and run it:
  ```
  python3 scripts/run_analysis.py <Area>/<AnalysisName> --sample ci
  ```
  This checks out the pinned plans itself, runs the analysis's Snakemake `ci` target in the container the plan pins, and compares the produced tables with `reference/ci/`. It reads `PROCYON_CONTAINER_RUNTIME`, `PROCYON_APPTAINER_CACHEDIR`, `PROCYON_SNAKEMAKE_PROFILE`, `PROCYON_SLURM_ACCOUNT`, `PROCYON_SLURM_PARTITION` and `PROCYON_IMAGE_SOURCE` from your environment as its defaults (`--runtime apptainer|docker|podman|none`, `--cores N`, `--profile DIR`, `--slurm-account A`, `--slurm-partition P`, `--image-source auto|cvmfs|registry` override them); you do not need to choose a runtime yourself.
- A plan's `stack` block may have changed: it says, for each capability a target takes from an analysis-level stand-in or from the shared EIC software, what the workflow runs at this pin (`source`: `stand_in`, `in_workflow` or `campaign`) and whether the two are compared (`cross_check`). Follow the section "From stand-in to stack" of `analyses/README.md`: take the capability from exactly the source the plan now names (`STACK["<id>"]` in the Snakefile), emit the plan's `equivalence` quantities to `acceptance/stack.<id>.yaml` while `cross_check` is `true`, and, once the plan no longer has the stand-in run, delete its use by that plan's targets and, when no target of any plan needs it, the stand-in, its tests and its entry in `procyon/stack_gaps.yaml`. A cross-check that fails is a result: report it in the PR body with the numbers; do not adjust either side, the events compared or the quantity to make it pass.
- **File what this PR cannot resolve; never work around it.** A matter that neither you nor this PR may change is filed in the tracker, `eic/ProcyonTracker`, and nowhere else. The classes: `plan` (a plan that is ambiguous, contradicts itself, or leaves open a choice the code would have to make), `stack` (a capability the shared EIC software lacks), `input` (a dataset that is missing, changed under its identifier, or unreadable), `environment` (something missing or broken in the container, CVMFS, the cluster or the network), `framework` (a defect in a human-owned path, the rubrics, the review engine or the worker). The tracker's README is the contract: `gh api repos/eic/ProcyonTracker/readme --jq .content | base64 -d`. Write the issue body to a file: six sections, each under a heading of its own (`## Where it was met`, `## What cannot be resolved there`, `## Why the pull request cannot resolve it`, `## What has been seen`, `## Options`, `## Done when`), one marker line `<!--procyon-tracker:v1 {"class":"<class>","analysis":"<Area>/<AnalysisName>","target":"T<n>.<m>","key":"<words-joined-by-hyphens>"}-->` (`analysis` is `none` and `target` is `""` where the matter belongs to no plan or no target; `key` names the matter, not this PR, and for a stack gap is the gap's id), and a last line `Prepared with __AGENT__`. Then file it:
  ```
  "__BIN__/gh-safe-issue-create" --title "[<class>] <the matter in one line>" --body-file <file>
  ```
  It prints the issue's URL. If it lists open issues instead (exit status 3), read them: where one is the same matter, add your evidence there (`gh issue comment <n> --repo eic/ProcyonTracker --body-file <file>`) and use its number; only if yours is a different matter, run the command again with `--new`. File at most two issues in a round. A `plan` issue asks a question: list the options, recommend none on the strength of a result, and under "What has been seen" state every table, count and event that you or this PR have already looked at and that bears on the answer. Never label, close or edit an issue; never file in `eic/ProcyonAnalyses`, in `eic/Procyon`, or in an upstream project.
  Where the PR you open waits on such an issue, put the line `<!--procyon-blocked-on:v1 {"issue":"eic/ProcyonTracker#<n>"}-->` in its body. Where the PR you open itself makes the fix of an open tracker issue (for example a corrected dataset manifest for an `input` issue), put the line `<!--procyon-fixes:v1 {"issue":"eic/ProcyonTracker#<n>"}-->` in its body instead; the tracker records the stage when the PR merges. Never both markers for one issue, never `procyon-fixes` for an issue the PR only waits on or works around, and never a closing keyword: closing is a human's.
- If no implemented analysis's plan changed, the PR is the one-line change to `plans.lock`. That is a complete and useful PR.

## Hard rules of the repo
- Code goes under `analyses/` and `procyon/` only. Apart from `plans.lock`, do NOT touch `scripts/`, `workflow/`, `.github/`, `procyon.toml`, `pyproject.toml` or `analyses/README.md`: they are human-owned.
- **One topic.** This PR moves the pin and adapts what the move requires. Implement no new target and no new analysis here, and make no unrelated improvement.
- **Every value comes from the plan.** Read bin edges, cuts, thresholds, assumed uncertainties, dataset identifiers and the container from `PLAN` (`workflow/common.smk`); transcribe none of them, and never type a computed number into code, configuration or prose.
- **Results are regenerated, never asserted.** `reference/ci/` must be exactly what the `ci` target produces at the commit you push. When a table legitimately changes because the plan changed, replace the directory with the produced tables (`python3 scripts/run_analysis.py <Area>/<AnalysisName> --sample ci --update-reference`); never edit a table by hand. Commit no other generated file.
- **Never write under `reference/full/`.** Those tables are written by the trusted pipeline after a merge.
- **Only plans whose `status` is `active` at the pinned commit are implemented.** If a plan that this repo implements is no longer `active` at `__TARGET__`, do not decide what that means for its code: leave the code as it is, say so in the PR body, and let a human decide.
- **Blinding binds you.** Where a plan has a `blinding` section, write no code path that reads the hidden quantity while `blinding.unblinded` is `false` at the pinned commit, and never change that flag.
- Run nothing of an analysis outside its plan's container, and never open a pull request, an issue or a production request in an upstream project (EICrecon, the container, the simulation campaigns).
- Never silence a check: do not disable or skip a test, a lint rule, a layout check or a table comparison.

## Review your own diff, before you verify
The reviewers cannot run the workflow; they judge the code, the plan and the diff of `reference/ci/`. The rubrics your PR is judged against are concatenated read-only at `__RUBRICS__` (correctness, reproducibility, scope, bias, statistics, reuse, attribution, systematics, validation, workflow-design, nomenclature, documentation, presentation); they are written to the reviewers, so use their criteria and ignore their instructions about roles, verdicts and JSON output. If you changed anything besides `plans.lock`, read them, then read your own `git diff` as an adversarial reviewer would, against the seven that can block a PR: **correctness** (does the code compute what the plan at the new pin defines?), **reproducibility** (are the committed tables what the code produces, from pinned inputs?), **scope** (is every change required by a plan change between the two pins?), **bias** (was any choice made after seeing its effect on a result?), **statistics**, **reuse** (does `procyon/` or the software stack already provide what you wrote?) and **attribution**. Fix what you can justify against one of them; do not broaden the PR.

## Verify before pushing (ALL of these MUST pass)
```
python3 scripts/fetch_plans.py
ruff check .
python3 -m pytest -q
python3 scripts/check_layout.py --plans plans --base origin/main
python3 scripts/run_analysis.py <Area>/<AnalysisName> --sample ci      # once for every analysis under analyses/ whose plan changed
```
If one is red, FIX IT or retreat (below). Never push red.

While iterating, run only what your change can affect (one test file, one analysis) and keep only the lines you need from each log, e.g. `... 2>&1 | grep -E 'Error|error|FAILED|MISMATCH' | head -40`: everything a command prints stays in your context, and is re-read, for the rest of the round. Run the full commands above once, at the end, before pushing.

**Do this synchronously, in this one turn.** Run these commands in the FOREGROUND and wait for each to finish — do NOT background a run and then end your turn expecting to be resumed. You are running non-interactively; nothing will resume you, so a run left in the background is abandoned and the round ends with nothing committed or pushed. Do not yield, stop, or end your turn until you have committed, pushed, and opened the PR (below). Pushing is the only thing that preserves your work.

## If it won't go green
Never make it green by weakening an analysis, by editing a table, or by pinning a different commit. If an implemented analysis cannot be brought into line with its changed plan in this round, or the plan itself is defective, still open the PR with the pin moved and everything you could adapt, and say in its body exactly which check is red and why: a red bump PR is picked up and repaired by the next `bump` round, while no PR at all leaves every new plan unimplementable. Stop without a PR only when `__TARGET__` cannot be pinned at all.

## Submit
You author from **your own fork** of eic/Procyon (`__FORK__/Procyon`): the branch is pushed there, and the PR is opened from your fork to `eic/Procyon:main`. You do not need write access to the canonical repo. (The wrappers are already configured to push to your fork — just run them.)
- Create the branch `__BRANCH__` off `main`, with exactly that name. Commit (message `chore: bump plans.lock to <first 12 characters of __TARGET__>`; end the body with `Co-Authored-By: __AGENT__ <noreply@github.com>`).
- Push the new branch to your fork with the project's safe wrapper — and ONLY the wrapper:
  ```
  "__BIN__/git-safe-push" __BRANCH__
  ```
  This create-only-pushes the branch to your fork (it fails closed if that branch name already exists). Do NOT run a raw `git push`. If it reports that the lease was lost, another worker is opening this bump — STOP and say so.
- Just before opening the PR, confirm no bump PR appeared while you worked: `gh pr list --repo eic/Procyon --state open --json number,headRefName --jq '.[] | select(.headRefName | startswith("bump-plans/"))'` must print nothing. If it prints one, do not open a second: stop and say so.
- Open the PR with the project's safe wrapper — and ONLY the wrapper, passing your fork as the head with an explicit `--head` (note the `__FORK__:` prefix, and no `--fill` / interactive prompts):
  ```
  "__BIN__/gh-safe-pr-create" --repo eic/Procyon --base main --head __FORK__:__BRANCH__ --title "chore: bump plans.lock to <first 12 characters of __TARGET__>" --body-file <file>
  ```
  Do NOT run a raw `gh pr create`. The PR body opens with a paragraph beginning "This PR …" in imperative present that names both commits in full; includes the standalone line `Analysis: none`; lists every plan that changed between the two pins and, for each one this repo implements, what you changed to bring it into line; explains every number that moved in a `reference/ci/` table by the plan statement that moved it; states any plan defect you found instead of resolving it and any check you leave red; has no section headings; and ends with `🤖 Prepared with __AGENT__`. It carries no `procyon-target` marker: this PR implements no target.

## Report
After opening the PR, end with a concise summary: the two commits, the plans that changed between them, the analyses you brought into line and how, every `reference/ci/` table that changed and why, anything you reported instead of resolving, the PR number/URL, and the exact result lines of `ruff check`, `pytest`, `scripts/check_layout.py` and each `scripts/run_analysis.py` run. Do not claim green unless you saw it.
