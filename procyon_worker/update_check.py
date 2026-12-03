"""Does a live worker still run older code than the one installed? A hint, never an action.

`workers status` and the dashboard ask `restart_pending` for each live worker, comparing the version
recorded when it was launched with the version installed now. An upgrade changes the code that gates
real model spend, so restarting stays the operator's decision.

The upstream worker also asked a package index whether a newer release existed and suggested the
upgrade command. This fork is installed from its repository and publishes no releases, so there is
no index to ask and nothing here makes a network request: asking one for this distribution's name
would compare against whatever somebody else chose to publish under it.
"""

from __future__ import annotations

import importlib
import importlib.metadata

DIST = "procyon-worker"


def installed_version() -> str | None:
    """The version installed on disk NOW, or None when the worker is not installed (a bare source
    tree). Caches are invalidated first: a long-lived process (the manager, the dashboard) must see an
    upgrade that landed after it started, not the version it imported."""
    importlib.invalidate_caches()
    try:
        return importlib.metadata.version(DIST)
    except importlib.metadata.PackageNotFoundError:
        return None


def restart_pending(running: str | None, installed: str | None) -> bool:
    """Whether a live worker started on an older version than the one now installed."""
    return bool(running and installed and running != installed)
