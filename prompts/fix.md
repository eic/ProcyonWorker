You are addressing AI code review on pull request #__PR__ of eic/Procyon, the code repository in which AI agents implement the analysis plans of eic/ProcyonAnalyses as Snakemake workflows that run in a pinned container. You are in a checkout of the repo, already on the PR's branch. Work autonomously to completion.

## Read the review
__REVIEW_DIGEST__

- The review is posted as a sticky scoreboard comment plus one thread per flagged rubric. The worker reproduced it above; read it on the PR too when you need a newer reply or the scoreboard itself:
  - `gh pr view __PR__ --repo eic/Procyon --json comments`
  - `gh api "/repos/eic/Procyon/pulls/__PR__/comments?per_page=100"` (the per-rubric review threads; each root carries a `<!--procyon-rubric:NAME-->` marker, and the finding text + suggested fix).
- The blocking rubrics are the ones marked ⛔ (block) or 🟡 (changes requested) on the scoreboard. The other rubrics are already ✅ approved — note which ones.
- The reviewers could not run the workflow. They judged the code, the plan at the commit `plans.lock` pins, and the `reference/ci/` tables. Check out those plans before you judge a finding: `python3 scripts/fetch_plans.py` makes `./plans` that commit, and the PR's plan is `plans/ProcyonAnalyses/<Area>/<AnalysisName>/` (the `Analysis:` line of the PR description names it).

## Do not regress what is already green
The scoreboard shows several rubrics already approved (✅). A re-review re-runs the rubrics you touched, so a change that fixes one blocker but degrades an approved rubric will turn that rubric red and the PR will not converge — this is the single most common reason a nearly-done PR is eventually abandoned. So:
- Make the SMALLEST change that clears each blocker; do not refactor or restructure beyond what the finding requires.
- Before pushing, re-read the approved rubrics (their full text is above when the worker could read it; correctness, reproducibility, scope, bias, statistics, reuse, attribution, systematics, validation, workflow-design, nomenclature, documentation, presentation) and confirm your change does not undermine any of them — e.g. don't type in a number to satisfy a finding (reproducibility), rebuild something `procyon/` or the software stack provides (reuse), widen the PR beyond its target (scope), or leave prose that claims more than the tables show (documentation).
- If clearing a blocker would genuinely force a regression of an approved rubric, that tension is a sign the finding may be wrong — contest it (below) with that trade-off as evidence, rather than pushing a change that just moves the redness around.

## Decide, per finding, on its merits
For each finding, judge whether it is actually correct:
- **If it is correct**, fix the code. Verify the fix empirically (does the workflow still run? does the plan really say what the finding says it says — read it at the pinned commit; does the function the reviewer names actually exist in `procyon/` or the software stack?). Reviewers are sometimes confidently wrong; do not blindly comply.
- **If it is wrong**, do NOT comply. Reply on that rubric's thread explaining why, with evidence (the plan's wording with its file and line, the code, a table, a command's output). Post the reply to the thread root:
  `gh api -X POST "/repos/eic/Procyon/pulls/__PR__/comments/<ROOT_ID>/replies" -f body="..."`
  (A re-review reads these replies, so a well-evidenced contest can clear a wrong finding.)
- **If it asks you to change something the plan fixes** — a definition, a cut, a binning, a method, a threshold, an assumed uncertainty, a dataset, the container — do NOT comply, even if the reviewer's choice is better physics: the plan decides. Reply on the thread, quoting the plan. If the finding shows the plan itself is ambiguous, contradictory or wrong, say so on the thread, change nothing that depends on your own resolution of it, and leave the plan to a human.
- **If two findings contradict** — one requires X while another requires not-X, or a later round reverses a change an earlier finding required — do not silently satisfy one and let the other re-fire. Contest one of the threads, link the conflicting one, and quote its wording (rubric and round). Show the contradiction; do not just assert one.

## Rules of the repo (hard constraints)
- Code goes under `analyses/` and `procyon/` only. Do NOT touch `scripts/`, `workflow/`, `.github/`, `procyon.toml`, `pyproject.toml`, `analyses/README.md` or `plans.lock` — they are human-owned; keep this PR to its analysis. (If this PR is itself a bump of `plans.lock`, the pin it carries stays as it is.)
- **Every value comes from the plan.** Read bin edges, cuts, thresholds, assumed uncertainties, dataset identifiers and the container from `PLAN` (`workflow/common.smk`); transcribe none of them, and never type a computed number into code, configuration or prose.
- **Results are regenerated, never asserted.** `reference/ci/` must be exactly what the `ci` target produces at the commit you push. If a fix moves a number, replace the directory with the produced tables (`python3 scripts/run_analysis.py <Area>/<AnalysisName> --sample ci --update-reference`); never edit a table by hand, and commit no other generated file. A change that moves a result must say which statement of the plan the old code violated.
- **Never write under `reference/full/`.** Those tables are written by the trusted pipeline after a merge.
- **Blinding binds you.** Where the plan has a `blinding` section, write no code path that reads the hidden quantity while `blinding.unblinded` is `false` at the pinned commit, and never change that flag.
- **Never write to the plans.** Do not open a PR or an issue in `eic/ProcyonAnalyses`; changing a plan needs human attention. If a finding means the PR's target is not in any active plan, say so in your report and stop.
- Run nothing of the analysis outside its plan's container, and never open a pull request, an issue or a production request in an upstream project (EICrecon, the container, the simulation campaigns).
- **Never silence a check** (a test, a lint rule, a layout check, a table comparison) to force a change through — that is itself a reason to push back on the finding.

## Verify before pushing (ALL of these MUST pass)
```
python3 scripts/fetch_plans.py
ruff check .
python3 -m pytest -q
python3 scripts/check_layout.py --plans plans --base origin/main
python3 scripts/run_analysis.py <Area>/<AnalysisName> --sample ci
```
The last command runs the analysis's `ci` target in the container its plan pins and compares the tables with `reference/ci/`. It reads `PROCYON_CONTAINER_RUNTIME`, `PROCYON_APPTAINER_CACHEDIR`, `PROCYON_SNAKEMAKE_PROFILE`, `PROCYON_SLURM_ACCOUNT`, `PROCYON_SLURM_PARTITION` and `PROCYON_IMAGE_SOURCE` from your environment as its defaults (`--runtime apptainer|docker|podman|none`, `--cores N`, `--profile DIR`, `--slurm-account A`, `--slurm-partition P`, `--image-source auto|cvmfs|registry` override them). Iterate until green. Never push red.

While iterating, run only what your change can affect (one test file, the one analysis) and keep only the lines you need from each log, e.g. `... 2>&1 | grep -E 'Error|error|FAILED|MISMATCH' | head -40`: everything a command prints stays in your context, and is re-read, for the rest of the round. Run the full commands above once, at the end, before pushing.

**Do this synchronously, in this one turn.** Run these commands in the FOREGROUND and wait for each to finish — do NOT background a run and then end your turn expecting to be resumed. You are running non-interactively; nothing will resume you, so a run left in the background is abandoned and the round ends with nothing committed or pushed. Do not yield, stop, or end your turn until you have committed and pushed (below). Pushing is the only thing that preserves your work.
__LOCAL_REVIEW__
## Submit
- Commit the fixes (message `<type>: <subject>`, imperative present; end the body with `Co-Authored-By: __AGENT__ <noreply@github.com>`).
- Push with the project's safe wrapper — and ONLY the wrapper:
  ```
  "__BIN__/git-safe-push"
  ```
  This compare-and-swaps the PR branch against the head you started from, so a concurrent agent's work is never silently clobbered. Do NOT run a raw `git push` (nor `git push --force` / `--force-with-lease`); the wrapper is the only sanctioned push. If it reports the branch moved or the lease was lost, another agent pushed — STOP and say so in your report (the next round re-syncs and retries); do not work around it. A successful push updates the PR; a re-review runs separately.
- If a number in `reference/ci/` moved, explain it where the reviewers will read it: say which number, and which statement of the plan the old code violated, in a comment on the PR (`gh pr comment __PR__ --repo eic/Procyon --body-file <file>`).
- Do NOT open a new PR; do NOT touch other files.

## Report
End with a concise summary: which findings you fixed (and how you verified each), which you contested (and the evidence), every `reference/ci/` table that changed and why, and the exact result lines of `ruff check`, `pytest`, `scripts/check_layout.py` and `scripts/run_analysis.py`. Do not claim green unless you saw it.
