# SPDX-License-Identifier: AGPL-3.0-only

"""P14.04 (U-09): project-scoped status text never names an app of a shared account that the project does not
bind, also when no project binds it (``scrub_foreign_parts``, ``hide_other_apps``)."""

import re
from datetime import UTC, datetime

from mia.connectors.base.skips import hide_other_apps, skipped_text
from mia.mcp.untrusted import scrub_foreign_parts
from mia.state.part_names import PartName
from mia.state.projects import Binding, Project, ProjectSnapshot


def _snapshot() -> ProjectSnapshot:
    return ProjectSnapshot(
        projects=(Project("prj-a", "Project A", (), None, None, datetime(2026, 12, 7, tzinfo=UTC)),),
        bindings=(Binding("prj-a", "conn-play", "google_play", "store_app", "pkg.a", "manual"),),
    )


def _named(value: str, name: str) -> PartName:
    return PartName("conn-play", "store_app", value, name, None)


def test_a_discovered_app_bound_to_no_project_is_redacted() -> None:
    names = {
        ("conn-play", "store_app", "pkg.a"): _named("pkg.a", "Alpha"),
        ("conn-play", "store_app", "com.other.app"): _named("com.other.app", "Coin C"),
    }
    text = "HTTP 403 on applications/com.other.app/edits (Coin C); pkg.a is fine (Alpha)"
    out = scrub_foreign_parts(text, _snapshot(), "prj-a", names)
    assert "com.other.app" not in out
    assert "Coin C" not in out
    assert "pkg.a" in out
    assert "Alpha" in out


def test_a_never_discovered_app_in_a_skip_list_is_counted_not_named() -> None:
    text = skipped_text(
        "releases", ["pkg.a", "com.unknown.one", "com.unknown.two"], 17, "com.unknown.one",
        "HTTP 403 on applications/com.unknown.one/edits",
    )  # fmt: skip
    out = scrub_foreign_parts(f"stopped: {text}", _snapshot(), "prj-a", {})
    assert "com.unknown" not in out
    assert "pkg.a and 2 other app(s)" in out
    assert out.startswith("stopped: releases: 3 of 17 app(s) skipped")


def test_hide_other_apps_keeps_own_apps_and_counts_the_rest() -> None:
    text = skipped_text("builds", [f"app{i}" for i in range(12)], 20, "app3", "HTTP 403 for app3")
    assert "and 2 more" in text  # the list shows ten apps
    out = hide_other_apps(text, lambda app: app == "app3")
    assert "(app3 and 11 other app(s) of the account)" in out
    assert out.endswith("; app3: HTTP 403 for app3")
    other = hide_other_apps(text, lambda app: False)
    assert not re.search(r"app\d", other)  # no app id is left
    assert "(12 other app(s) of the account)" in other
    assert other.endswith("; another app: HTTP 403 for [another app]")
    assert hide_other_apps("nothing to hide", lambda app: False) == "nothing to hide"
