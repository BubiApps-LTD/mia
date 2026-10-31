# SPDX-License-Identifier: AGPL-3.0-only

"""Binding of the P0.10 gate suites to the real implementation once it exists.

Each data and write gate suite is an executable specification: it holds a small reference model that
satisfies the rule, deliberately broken probes that must be caught, and a hook that runs the same checks
against the real code as soon as the later task (named in each suite) creates it. Until then the hook is
a no-op; from then on a missing entry point or a violation turns the gate red.
"""

import importlib
import importlib.util
from typing import Any


def real_impl(module: str, attr: str, gate: str) -> Any | None:
    """Return ``module.attr`` if ``module`` exists, else ``None``; a module without ``attr`` fails."""
    try:
        spec = importlib.util.find_spec(module)
    except ModuleNotFoundError:  # a parent package does not exist yet
        return None
    if spec is None:
        return None
    found = getattr(importlib.import_module(module), attr, None)
    assert found is not None, f"{module} must expose {attr} for {gate}"
    return found
