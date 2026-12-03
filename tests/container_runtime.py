#!/usr/bin/env python3
"""Where a round's analysis runs: the container runtime and the batch settings (procyon_worker.runtime).

A Procyon analysis runs in the container its plan pins, started by scripts/run_analysis.py in the code
repository. The worker only finds the runtime, reports it, refuses a code-writing host round without
one, and passes the operator's settings to the agent. This harness pins:

  1. $PROCYON_CONTAINER_RUNTIME wins; unset, the first of apptainer, docker, podman on PATH is used;
     `none` is a valid explicit value; anything else is an error naming the variable.
  2. The agent's environment gets the settings that are set, unchanged, plus APPTAINER_CACHEDIR when
     $PROCYON_APPTAINER_CACHEDIR is set, and nothing for a setting that is unset.
     $PROCYON_IMAGE_SOURCE (auto, cvmfs, registry) is one of them; any other value is an error.
  3. `procyon doctor` gets a row for the runtime, the image source (with whether the CVMFS repository
     of unpacked images is readable), the Apptainer cache directory and sbatch.
  4. preflight refuses a code-writing host round with no runtime and no setting, with a message that
     says what to do; a review-only round, a dry run and an explicit `none` are not refused. It also
     refuses a value of $PROCYON_IMAGE_SOURCE the entry point would refuse.

Exit 0 = all assertions hold; 1 = a mismatch.
"""

import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import procyon_worker as tc

rt = tc.runtime
fails = 0


def check(name, got, want=True):
    global fails
    ok = got == want
    fails += not ok
    print(f"[{'OK ' if ok else 'XX '}] {name}" + ("" if ok else f": got={got!r} want={want!r}"))


def on_path(*names):
    """A `which` that finds exactly these executables."""
    return lambda tool: f"/fake/{tool}" if tool in names else None


def dies(fn, *a, **k):
    try:
        fn(*a, **k)
    except tc.Die as e:
        return str(e)
    return None


print("1) which runtime")
check("unset and nothing on PATH -> none found", rt.detect_runtime({}, on_path()), None)
check("unset -> the first on PATH, apptainer first", rt.detect_runtime({}, on_path("podman", "apptainer")), "apptainer")
check("docker before podman", rt.detect_runtime({}, on_path("podman", "docker")), "docker")
check("podman when it is the only one", rt.detect_runtime({}, on_path("podman")), "podman")
check(
    "the setting wins over PATH",
    rt.detect_runtime({rt.RUNTIME_ENV: "podman"}, on_path("apptainer", "docker", "podman")),
    "podman",
)
check("the setting needs nothing on PATH", rt.detect_runtime({rt.RUNTIME_ENV: "docker"}, on_path()), "docker")
check("`none` is a valid explicit value", rt.detect_runtime({rt.RUNTIME_ENV: "none"}, on_path("docker")), "none")
check("a blank setting is unset", rt.detect_runtime({rt.RUNTIME_ENV: "  "}, on_path("docker")), "docker")
bad = dies(rt.detect_runtime, {rt.RUNTIME_ENV: "singularity"}, on_path("docker"))
check("an unknown value is an error, not a fall-through", bad is not None)
check("...naming the variable and the value", rt.RUNTIME_ENV in (bad or "") and "singularity" in (bad or ""))
check("require_runtime returns what was found", rt.require_runtime({}, on_path("docker")), "docker")
check("require_runtime accepts `none`", rt.require_runtime({rt.RUNTIME_ENV: "none"}, on_path()), "none")
missing = dies(rt.require_runtime, {}, on_path()) or ""
check("require_runtime refuses when nothing is found", bool(missing))
check("...naming the three runtimes", all(name in missing for name in rt.RUNTIMES))
check("...and the setting, with `none` as the way out", rt.RUNTIME_ENV in missing and "=none" in missing)

print("2) what the agent's environment gets")
check("nothing set -> nothing added", rt.agent_env({"HOME": "/h"}), {})
full = {
    rt.RUNTIME_ENV: "apptainer",
    rt.APPTAINER_CACHEDIR_ENV: "/scratch/apptainer",
    rt.SNAKEMAKE_PROFILE_ENV: "/etc/snakemake/slurm",
    rt.SLURM_ACCOUNT_ENV: "eic",
    rt.SLURM_PARTITION_ENV: "production",
    rt.IMAGE_SOURCE_ENV: "cvmfs",
}
check(
    "all six settings, unchanged, plus APPTAINER_CACHEDIR",
    rt.agent_env({**full, "HOME": "/h"}),
    {**full, "APPTAINER_CACHEDIR": "/scratch/apptainer"},
)
check(
    "no APPTAINER_CACHEDIR without the setting",
    rt.agent_env({rt.SLURM_ACCOUNT_ENV: "eic"}),
    {rt.SLURM_ACCOUNT_ENV: "eic"},
)
check("a blank setting is not passed on", rt.agent_env({rt.SLURM_PARTITION_ENV: " "}), {})
check("six settings are known", len(rt.SETTINGS), 6)
check("the image source is one of them", rt.IMAGE_SOURCE_ENV, "PROCYON_IMAGE_SOURCE")
prompts = sorted((REPO / "prompts").glob("*.md"))
check(
    "every prompt names every setting the entry point reads",
    [(p.name, name) for p in prompts for name in rt.SETTINGS if f"`{name}`" not in p.read_text()],
    [],
)
check(
    "...and the option that overrides the image source",
    [p.name for p in prompts if "--image-source auto|cvmfs|registry" not in p.read_text()],
    [],
)
check("its values are the entry point's", rt.IMAGE_SOURCES, ("auto", "cvmfs", "registry"))
for value in rt.IMAGE_SOURCES:
    check(
        f"`{value}` is passed on as written", rt.agent_env({rt.IMAGE_SOURCE_ENV: value}), {rt.IMAGE_SOURCE_ENV: value}
    )
check("unset is None: the entry point's own default applies", rt.configured_image_source({}), None)
check("blank is unset", rt.configured_image_source({rt.IMAGE_SOURCE_ENV: " "}), None)
bad_source = dies(rt.configured_image_source, {rt.IMAGE_SOURCE_ENV: "docker"}) or ""
check("an unknown image source is an error", bool(bad_source))
check(
    "...naming the variable, the value and the choices",
    all(w in bad_source for w in (rt.IMAGE_SOURCE_ENV, "docker", "auto, cvmfs, registry")),
)
check(
    "require_runtime refuses it too, with a runtime present",
    "docker-archive" in (dies(rt.require_runtime, {rt.IMAGE_SOURCE_ENV: "docker-archive"}, on_path("docker")) or ""),
)
check(
    "require_runtime accepts a valid one",
    rt.require_runtime({rt.IMAGE_SOURCE_ENV: "registry"}, on_path("docker")),
    "docker",
)

saved_env = dict(os.environ)
try:
    for name in (*rt.SETTINGS, "APPTAINER_CACHEDIR"):
        os.environ.pop(name, None)
    os.environ[rt.APPTAINER_CACHEDIR_ENV] = "/scratch/apptainer"
    os.environ[rt.SNAKEMAKE_PROFILE_ENV] = "/etc/snakemake/slurm"
    os.environ[rt.IMAGE_SOURCE_ENV] = "registry"
    _argv, env = tc.agents.host_agent_argv("PROMPT", tc.resolve_authoring_profile("claude"))
    check("the host agent sees the profile setting", env.get(rt.SNAKEMAKE_PROFILE_ENV), "/etc/snakemake/slurm")
    check("...and APPTAINER_CACHEDIR", env.get("APPTAINER_CACHEDIR"), "/scratch/apptainer")
    check("...and the image source", env.get(rt.IMAGE_SOURCE_ENV), "registry")
    check("...and no runtime it was not given", rt.RUNTIME_ENV in env, False)
    check("...with the wrappers still first on PATH", env["PATH"].startswith(str(tc.paths.HERE / "scripts")), True)
finally:
    os.environ.clear()
    os.environ.update(saved_env)

print("3) procyon doctor")
with tempfile.TemporaryDirectory() as cache:
    rows = {
        name: (ok, note) for name, ok, note in rt.doctor_rows({rt.APPTAINER_CACHEDIR_ENV: cache}, on_path("docker"))
    }
    check("four rows", sorted(rows), ["image cache", "image source", "runtime", "sbatch"])
    check("the detected runtime is reported", (rows["runtime"][0], "docker" in rows["runtime"][1]), (True, True))
    check(
        "the cache directory is reported",
        (rows["image cache"][0], cache in rows["image cache"][1]),
        (True, True),
    )
    check(
        "a missing sbatch is reported, as optional",
        (rows["sbatch"][0], "only needed" in rows["sbatch"][1]),
        (False, True),
    )
rows = {name: (ok, note) for name, ok, note in rt.doctor_rows({}, on_path("apptainer", "sbatch"))}
check("sbatch on PATH is reported", rows["sbatch"][0], True)
check("an unset cache directory is Apptainer's own", "default" in rows["image cache"][1], True)
rows = {name: (ok, note) for name, ok, note in rt.doctor_rows({}, on_path())}
check("no runtime is a failed row", rows["runtime"][0], False)
check("...that says rounds are refused", "refused" in rows["runtime"][1], True)
rows = {name: (ok, note) for name, ok, note in rt.doctor_rows({rt.RUNTIME_ENV: "none"}, on_path())}
check("`none` is reported as a choice, not a failure", (rows["runtime"][0], "none" in rows["runtime"][1]), (True, True))
rows = {name: (ok, note) for name, ok, note in rt.doctor_rows({rt.RUNTIME_ENV: "podman"}, on_path())}
check(
    "a named runtime missing from PATH is flagged",
    (rows["runtime"][0], "not on PATH" in rows["runtime"][1]),
    (False, True),
)
rows = {name: (ok, note) for name, ok, note in rt.doctor_rows({rt.RUNTIME_ENV: "lxc"}, on_path())}
check("an unknown value is a failed row, not a crash", (rows["runtime"][0], "lxc" in rows["runtime"][1]), (False, True))
rows = {name: (ok, note) for name, ok, note in rt.doctor_rows({rt.APPTAINER_CACHEDIR_ENV: "/no/such/dir"}, on_path())}
check("a cache directory that does not exist is flagged", rows["image cache"][0], False)


def source_row(env, cvmfs):
    return {name: (ok, note) for name, ok, note in rt.doctor_rows(env, on_path("apptainer"), cvmfs=cvmfs)}[
        "image source"
    ]


with tempfile.TemporaryDirectory() as present:
    absent = str(Path(present) / "not-mounted")
    ok, note = source_row({}, present)
    check("CVMFS readable, nothing set: reported as auto", (ok, "auto" in note, "unset" in note), (True, True, True))
    check("...saying the directory is readable", f"{present} is readable" in note, True)
    check("...and that the copy must carry the pinned digest", "pinned digest" in note, True)
    ok, note = source_row({}, absent)
    check("CVMFS absent, nothing set: informational, not a failure", ok, True)
    check("...saying it is not readable", f"{absent} is not readable" in note, True)
    check("...and that Apptainer then builds from the registry", "builds the image from the registry" in note, True)
    ok, note = source_row({rt.IMAGE_SOURCE_ENV: "auto"}, absent)
    check("an explicit auto reads the same", (ok, "not readable" in note, "unset" in note), (True, True, False))
    ok, note = source_row({rt.IMAGE_SOURCE_ENV: "registry"}, present)
    check("registry: CVMFS is not consulted", (ok, "registry" in note, present in note), (True, True, False))
    ok, note = source_row({rt.IMAGE_SOURCE_ENV: "cvmfs"}, present)
    check("cvmfs with CVMFS readable: ok", (ok, "readable" in note), (True, True))
    ok, note = source_row({rt.IMAGE_SOURCE_ENV: "cvmfs"}, absent)
    check("cvmfs without CVMFS: a failed row, since every run would fail", (ok, "will fail" in note), (False, True))
    ok, note = source_row({rt.IMAGE_SOURCE_ENV: "oci"}, present)
    check("an unknown value is a failed row, not a crash", (ok, "oci" in note), (False, True))
    a_file = Path(present) / "file"
    a_file.write_text("")
    check(
        "a path that is not a directory is not readable CVMFS", "not readable" in source_row({}, str(a_file))[1], True
    )
check("the default is the repository of unpacked images", rt.CVMFS_IMAGES, "/cvmfs/singularity.opensciencegrid.org")

print("4) preflight")


def opts(only, dry_run=False):
    return tc.RoundOpts(only=only, agent="claude", work_model="claude", sandbox_host=True, dry_run=dry_run)


CFG = SimpleNamespace()  # a host preflight never touches cfg
saved_have = tc.cli._have
saved_env = dict(os.environ)
try:
    tc.cli._have = lambda _tool: True  # gh/git/uvx present, so preflight reaches the runtime gate
    with tempfile.TemporaryDirectory() as empty:
        os.environ["PATH"] = empty  # no apptainer, docker or podman anywhere
        os.environ.pop(rt.RUNTIME_ENV, None)
        check("a host review round needs no runtime", dies(tc.cli.preflight, CFG, opts(["review"])), None)
        refused = dies(tc.cli.preflight, CFG, opts(["fix"])) or ""
        check("a host fix round without one is refused", "no container runtime found" in refused)
        check("...before any work, with the way out", rt.RUNTIME_ENV in refused)
        check("an analysis round too", bool(dies(tc.cli.preflight, CFG, opts(["analysis"]))))
        check("the full cascade too", bool(dies(tc.cli.preflight, CFG, opts([]))))
        check("a dry run is not refused", dies(tc.cli.preflight, CFG, opts(["fix"], dry_run=True)), None)
        os.environ[rt.RUNTIME_ENV] = "none"
        check("an explicit `none` is accepted", dies(tc.cli.preflight, CFG, opts(["fix"])), None)
        os.environ[rt.RUNTIME_ENV] = "lxc"
        check("an unknown value is refused", "lxc" in (dies(tc.cli.preflight, CFG, opts(["fix"])) or ""))
        os.environ.pop(rt.RUNTIME_ENV, None)
        fake = Path(empty) / "podman"
        fake.write_text("#!/bin/sh\n")
        fake.chmod(0o755)
        check("a runtime on PATH is enough", dies(tc.cli.preflight, CFG, opts(["fix"])), None)
        os.environ[rt.IMAGE_SOURCE_ENV] = "squashfs"
        refused = dies(tc.cli.preflight, CFG, opts(["fix"])) or ""
        check(
            "an unknown image source is refused before any work",
            rt.IMAGE_SOURCE_ENV in refused and "squashfs" in refused,
        )
        check(
            "...but not for a review-only round, which runs no analysis",
            dies(tc.cli.preflight, CFG, opts(["review"])),
            None,
        )
        os.environ[rt.IMAGE_SOURCE_ENV] = "cvmfs"
        check("a valid image source is accepted", dies(tc.cli.preflight, CFG, opts(["fix"])), None)
finally:
    tc.cli._have = saved_have
    os.environ.clear()
    os.environ.update(saved_env)

print(f"\n{'PASS' if not fails else 'FAIL'}: {fails} mismatch(es)")
sys.exit(1 if fails else 0)
