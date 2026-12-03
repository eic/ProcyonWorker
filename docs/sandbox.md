# The sandbox

**`--bubble` is not available in this worker. Every round runs on the host.**

The upstream worker can run a round's checkout, its agent and the agent's git and
`gh` commands inside a [Bubble](https://github.com/kim-em/bubble) container, so
that the operator's `gh` token and host configuration never reach an agent that
is reading an untrusted pull request. That container is built around a Lean
toolchain image. A Procyon round has a different need: its agent must itself
start a container, the one the plan pins, to run the analysis. Nobody has worked
out how that runs inside Bubble, and nothing of the sandbox has been run for
Procyon.

So the sandbox is refused, with one message, before any work starts, however it
is asked for:

- `procyon work --bubble`;
- `PROCYON_SANDBOX=bubble`;
- `sandbox = "bubble"` (or the older `bubble = true`) in `workers.toml`, which
  fails validation;
- `procyon workers add --sandbox bubble`;
- the dashboard's `s` key, which shows the message and leaves the dial on the
  host.

## What that means for you

A round runs with your credentials and your network. A review round reads a pull
request's diff and description, and a fix round runs code from a branch; both
come from whoever opened the pull request. Run the worker as an account, and on
a machine, whose access you are prepared to expose to that, and do not treat the
analysis container as a boundary: it isolates the software an analysis sees, not
the agent that starts it.

## What is kept

The Bubble code is still in `procyon_worker/agents.py` (`run_in_bubble`,
`review_in_bubble`, the credential handoffs) and its tests still run, so that an
upstream change to it can be ported and the sandbox can be adapted later. It is
unreachable from the command line. Parts of it still describe the upstream
arrangement: the review command it would run mounts a checkout of the plans
repository's `main` at `/opt/analysis`, where a Procyon review needs the commit
`plans.lock` pins. Treat it as a starting point, not as something that works.

The Lake build-cache bootstrap upstream ran inside the container, and the proxy
routes for it, are removed.
