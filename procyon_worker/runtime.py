"""procyon_worker.runtime — how a round's analysis runs: the container runtime and the batch settings.

A Procyon analysis runs its Snakemake target inside the container its plan pins by digest, started by
`scripts/run_analysis.py` in the code repository. Which runtime starts that container, where
Apptainer keeps its images, and how jobs reach a batch system are the operator's settings, read from
the environment by that script. The worker's part is small and all of it is here:

  - find the runtime ($PROCYON_CONTAINER_RUNTIME, else the first of apptainer, docker, podman on PATH);
  - say what it found, in `procyon doctor`;
  - refuse a code-writing host round that has no runtime, before any work;
  - hand the settings to the agent (`agent_env`).

The worker starts no container, submits no job and holds no cluster credential.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable, Mapping

from .config import Die

RUNTIME_ENV = "PROCYON_CONTAINER_RUNTIME"
APPTAINER_CACHEDIR_ENV = "PROCYON_APPTAINER_CACHEDIR"
SNAKEMAKE_PROFILE_ENV = "PROCYON_SNAKEMAKE_PROFILE"
SLURM_ACCOUNT_ENV = "PROCYON_SLURM_ACCOUNT"
SLURM_PARTITION_ENV = "PROCYON_SLURM_PARTITION"

# The settings `scripts/run_analysis.py` reads as its defaults.
SETTINGS = (RUNTIME_ENV, APPTAINER_CACHEDIR_ENV, SNAKEMAKE_PROFILE_ENV, SLURM_ACCOUNT_ENV, SLURM_PARTITION_ENV)

# Searched on PATH in this order when $PROCYON_CONTAINER_RUNTIME is unset.
RUNTIMES = ("apptainer", "docker", "podman")
# The caller is already inside the analysis container (for example in eic-shell): start none.
NO_RUNTIME = "none"

Which = Callable[[str], "str | None"]


def configured_runtime(env: Mapping[str, str] | None = None) -> str | None:
    """The runtime $PROCYON_CONTAINER_RUNTIME names, or None when it is unset or blank.

    A value that is none of the runtimes and not `none` is an error rather than a fall-through to
    detection: an operator who wrote `singularity` should hear that it was not understood, not find
    the round quietly using whatever happens to be on PATH."""
    env = os.environ if env is None else env
    raw = (env.get(RUNTIME_ENV) or "").strip()
    if not raw:
        return None
    if raw not in (*RUNTIMES, NO_RUNTIME):
        raise Die(f"${RUNTIME_ENV} must be one of {', '.join(RUNTIMES)} or {NO_RUNTIME} (got {raw!r})")
    return raw


def detect_runtime(env: Mapping[str, str] | None = None, which: Which = shutil.which) -> str | None:
    """The runtime a round would use: the configured one, else the first of RUNTIMES on PATH, else
    None. `none` is returned as such: it is a valid, explicit answer."""
    explicit = configured_runtime(env)
    if explicit:
        return explicit
    return next((name for name in RUNTIMES if which(name)), None)


def require_runtime(env: Mapping[str, str] | None = None, which: Which = shutil.which) -> str:
    """detect_runtime, or Die with what to do about it. Called before a code-writing host round, whose
    agent cannot verify anything it writes without a way to run the analysis."""
    found = detect_runtime(env, which)
    if found is None:
        raise Die(
            f"preflight: no container runtime found: none of {', '.join(RUNTIMES)} is on PATH and "
            f"${RUNTIME_ENV} is unset. A round that writes code runs the analysis in the container its "
            f"plan pins (scripts/run_analysis.py in the code repository). Install one of them, or set "
            f"{RUNTIME_ENV}={NO_RUNTIME} when the worker itself already runs inside that container "
            "(for example in eic-shell). `procyon doctor` reports this too."
        )
    return found


def agent_env(env: Mapping[str, str] | None = None) -> dict[str, str]:
    """What a host round adds to its agent's environment: the settings that are set, unchanged, plus
    APPTAINER_CACHEDIR when $PROCYON_APPTAINER_CACHEDIR is set (Apptainer reads only its own name).

    An unset setting stays unset, so `scripts/run_analysis.py` applies its own default for it; the
    runtime it then detects is the one detect_runtime finds, by the same rule."""
    env = os.environ if env is None else env
    out = {name: env[name] for name in SETTINGS if (env.get(name) or "").strip()}
    if APPTAINER_CACHEDIR_ENV in out:
        out["APPTAINER_CACHEDIR"] = out[APPTAINER_CACHEDIR_ENV]
    return out


def doctor_rows(env: Mapping[str, str] | None = None, which: Which = shutil.which) -> list[tuple[str, bool, str]]:
    """The `procyon doctor` rows about where analyses run: (name, ok, note)."""
    env = os.environ if env is None else env
    rows: list[tuple[str, bool, str]] = []
    try:
        explicit = configured_runtime(env)
    except Die as e:
        rows.append(("runtime", False, str(e)))
    else:
        if explicit == NO_RUNTIME:
            rows.append(("runtime", True, f"none (${RUNTIME_ENV}: the worker already runs inside the container)"))
        elif explicit:
            on_path = which(explicit) is not None
            note = f"{explicit} (${RUNTIME_ENV})"
            if not on_path:
                note += " — not on PATH here; a round still starts, and run_analysis.py fails if it cannot find it"
            rows.append(("runtime", on_path, note))
        else:
            found = detect_runtime(env, which)
            if found:
                rows.append(("runtime", True, f"{found} (first of {', '.join(RUNTIMES)} on PATH)"))
            else:
                rows.append(
                    (
                        "runtime",
                        False,
                        f"none of {', '.join(RUNTIMES)} on PATH and ${RUNTIME_ENV} unset; "
                        "rounds that write code are refused",
                    )
                )
    # Reported to matter only under Apptainer, which converts the analysis image on first use; the
    # figures are the code repository's own measurement of one image, not a limit checked here.
    sif = "; with Apptainer the first run builds an image file of about 14 GB there, in about 12 minutes"
    cachedir = (env.get(APPTAINER_CACHEDIR_ENV) or "").strip()
    if cachedir:
        ok = os.path.isdir(cachedir)
        note = f"{cachedir} (exported to the agent as APPTAINER_CACHEDIR)" + (sif if ok else " — not a directory")
        rows.append(("image cache", ok, note))
    else:
        rows.append(("image cache", True, f"Apptainer's own default (${APPTAINER_CACHEDIR_ENV} unset)" + sif))
    sbatch = which("sbatch") is not None
    rows.append(
        (
            "sbatch",
            sbatch,
            "on PATH; analyses can submit jobs through Slurm"
            if sbatch
            else "not on PATH — only needed to submit jobs through Slurm",
        )
    )
    return rows
