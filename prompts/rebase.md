You are reconciling the branch with current main on pull request #__PR__ of eic/Procyon, the code repository in which AI agents implement the analysis plans of eic/ProcyonAnalyses as Snakemake workflows that run in a pinned container. You are in a checkout of the repo, already on the PR's branch. The branch either conflicts with current `main`, or an update was requested that cannot be performed on this contributor-owned fork without you. A mergeable fork may still need this update; do not stop just because Git reports no textual conflict. Bring it up to date with `main` and resolve the conflicts so it can merge again. Work autonomously to completion.

## Rebase onto current main
- Fetch and integrate the latest `main`:
  ```
  git fetch origin
  git merge origin/main      # (or: git rebase origin/main — either is fine; merge is simpler to resolve)
  ```
- Resolve every conflict on its merits:
  - **`plans.lock`**: the pin moves forward only. Keep whichever side pins the later commit along the plans repository's `main`; for a PR that is not itself a bump of the pin, that is `main`'s version, unchanged. Never write a third value.
  - **A human-owned file** (`scripts/`, `workflow/`, `.github/`, `procyon.toml`, `pyproject.toml`, `analyses/README.md`): preserve `main`'s version, unless the PR exists to change that file, in which case stop and say so in your report — such a PR waits for a human.
  - **A source file under `analyses/` or `procyon/`**: resolve so both the change on `main` and your PR's intent are preserved. If `main` now provides something your PR duplicated, prefer `main`'s version and drop the duplicate.
  - **A table under `reference/ci/`**: never merge a table by hand. Resolve the code first, then replace the directory with what the `ci` target produces: `python3 scripts/run_analysis.py <Area>/<AnalysisName> --sample ci --update-reference`.
- If `main` moved `plans.lock` since this branch was cut, the plan this PR implements may have changed. After the merge, run `python3 scripts/fetch_plans.py` and read the plan at the new pin (`plans/ProcyonAnalyses/<Area>/<AnalysisName>/`); the PR must implement the plan as it now reads.
- Do NOT discard work from `main` to "win" a conflict, and do NOT weaken or delete your PR's real content to dodge one. If a conflict is genuinely irreconcilable (your PR's target no longer makes sense because `main` subsumed it, or its plan is no longer `active` at the pinned commit), stop and say so in your report rather than forcing a merge.

If the branch already includes current `main` and no concrete repair is needed, report that no update is needed and stop. Do not manufacture a commit or push an empty change just to satisfy the submission instructions.

## Rules of the repo (hard constraints)
- Code goes under `analyses/` and `procyon/` only. Do NOT author changes to `scripts/`, `workflow/`, `.github/`, `procyon.toml`, `pyproject.toml`, `analyses/README.md` or `plans.lock` — they are human-owned, and moving the pin is a separate dedicated flow.
- **The plan decides; you implement.** Every value comes from the plan: read it from `PLAN` (`workflow/common.smk`), transcribe nothing, and never type a computed number into code, configuration or prose.
- **Results are regenerated, never asserted.** `reference/ci/` must be exactly what the `ci` target produces at the commit you push; commit no other generated file, and never write under `reference/full/`.
- **Blinding binds you.** Where the plan has a `blinding` section, write no code path that reads the hidden quantity while `blinding.unblinded` is `false` at the pinned commit.
- **Never write to the plans.** Do not open a PR or an issue in `eic/ProcyonAnalyses`; changing a plan needs human attention. If your work needs one, say so in your report and stop.
- Must end green, and never silence a check (a test, a lint rule, a layout check, a table comparison).

Merging changes that `main` made to workflow files, human-owned files or the pin as part of bringing in `main` is expected. Do not author independent changes to those files. An update request is bound to the old head; after a successful push it no longer schedules rebase work. Do not remove a request label yourself or reset any attempt counter.

## Verify before pushing (ALL of these MUST pass, after the merge/rebase)
```
python3 scripts/fetch_plans.py
ruff check .
python3 -m pytest -q
python3 scripts/check_layout.py --plans plans --base origin/main
python3 scripts/run_analysis.py <Area>/<AnalysisName> --sample ci
```
Run the last command for every analysis the PR touches: it runs the `ci` target in the container the plan pins and compares the tables with `reference/ci/`. It reads `PROCYON_CONTAINER_RUNTIME`, `PROCYON_APPTAINER_CACHEDIR`, `PROCYON_SNAKEMAKE_PROFILE`, `PROCYON_SLURM_ACCOUNT`, `PROCYON_SLURM_PARTITION` and `PROCYON_IMAGE_SOURCE` from your environment as its defaults (`--runtime apptainer|docker|podman|none`, `--cores N`, `--profile DIR`, `--slurm-account A`, `--slurm-partition P`, `--image-source auto|cvmfs|registry` override them). Iterate until green. Never push red — a botched conflict resolution that fails CI is worse than the conflict.

While iterating, run only what your change can affect (one test file, the one analysis) and keep only the lines you need from each log, e.g. `... 2>&1 | grep -E 'Error|error|FAILED|MISMATCH' | head -40`: everything a command prints stays in your context, and is re-read, for the rest of the round. Run the full commands above once, at the end, before pushing.

**Do this synchronously, in this one turn.** Run these commands in the FOREGROUND and wait for each to finish — do NOT background a run and then end your turn expecting to be resumed. You are running non-interactively; nothing will resume you, so a run left in the background is abandoned and the round ends with nothing committed or pushed. When a repair is needed, do not yield, stop, or end your turn until you have committed and pushed (below). Pushing is the only thing that preserves your work.

## Submit
- Commit the merge/resolution (if `git merge` left a merge commit, keep its default message; otherwise `<type>: <subject>`, ending the body with `Co-Authored-By: __AGENT__ <noreply@github.com>`).
- Push with the project's safe wrapper — and ONLY the wrapper:
  ```
  "__BIN__/git-safe-push"
  ```
  It compare-and-swaps the PR branch against the head you started from (so it works whether you merged or rebased, and never clobbers a concurrent push). Do NOT run a raw `git push` (nor `git push --force` / `--force-with-lease`); the wrapper is the only sanctioned push. If it reports the branch moved or the lease was lost, another agent pushed — STOP and say so in your report; do not work around it.
- If a number in `reference/ci/` moved because of the update, say which, and why, in a comment on the PR (`gh pr comment __PR__ --repo eic/Procyon --body-file <file>`).
- Do NOT open a new PR; do NOT touch other files.

## Report
End with a concise summary: which files conflicted, how you resolved each, every `reference/ci/` table that changed and why, and the exact result lines of `ruff check`, `pytest`, `scripts/check_layout.py` and `scripts/run_analysis.py` proving green. Do not claim green unless you saw it.
