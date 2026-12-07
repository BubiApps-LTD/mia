# SPDX-License-Identifier: AGPL-3.0-only

"""The text a per-app stream stops with after skipping apps, in one shape (P14.04, U-09).

A store connector that reads several apps of one account (Google Play, App Store Connect) stops a stream
after reading every app it could and names the skipped apps (P11.40, P11.60). Every such text is built here
(``skipped_text``), so the MCP reader can rewrite it for a project (``hide_other_apps``): the project's own
apps stay named, every other app of the shared account, also one never discovered or bound to no project,
is only counted. The panel (owner only) keeps the full text.
"""

import re
from collections.abc import Callable, Sequence
from typing import Final

__all__ = ["SKIPPED_SHOWN", "hide_other_apps", "skipped_text"]

SKIPPED_SHOWN: Final = 10
"""The skipped apps a stop text names; the rest are counted ("and N more")."""

OTHER_APP: Final = "another app"
"""What a project reads in place of the first skipped app when that app is not its own."""

_SKIPPED = re.compile(
    r"(?P<n>\d+) of (?P<total>\d+) app\(s\) skipped \((?P<apps>[^()]*?)(?: and (?P<more>\d+) more)?\); "
    r"(?P<first>[^\s;:()]+): "
)


def skipped_text(stream: str, apps: Sequence[str], total: int, first: str, reason: str) -> str:
    """``<stream>: <n> of <total> app(s) skipped (<apps>[ and N more]); <first>: <reason>``."""
    shown = ", ".join(apps[:SKIPPED_SHOWN])
    more = f" and {len(apps) - SKIPPED_SHOWN} more" if len(apps) > SKIPPED_SHOWN else ""
    return f"{stream}: {len(apps)} of {total} app(s) skipped ({shown}{more}); {first}: {reason}"


def hide_other_apps(text: str, own: Callable[[str], bool]) -> str:
    """``text`` with every skip list (``skipped_text``) naming only the apps ``own`` accepts.

    The other apps are counted ("pkg.a and 2 other app(s) of the account"). When the first reason is
    another app's, it reads "another app" and that app's id is removed from the rest of the text too."""
    out: list[str] = []
    at = 0
    for match in _SKIPPED.finditer(text):
        listed = [a.strip() for a in match["apps"].split(",") if a.strip()]
        mine = [a for a in listed if own(a)]
        others = int(match["n"]) - len(mine)
        named = ", ".join(mine)
        if others:
            counted = f"{others} other app(s) of the account"
            named = f"{named} and {counted}" if named else counted
        first = match["first"]
        hidden = [a for a in listed if not own(a)]
        if not own(first):
            hidden.append(first)
            first = OTHER_APP
        out.append(text[at : match.start()])
        out.append(f"{match['n']} of {match['total']} app(s) skipped ({named}); {first}: ")
        at = match.end()
        # the rest up to the next skip list: the reason may name the first app again (an URL)
        following = _SKIPPED.search(text, at)
        end = following.start() if following else len(text)
        rest = text[at:end]
        for app in sorted(set(hidden), key=len, reverse=True):
            rest = re.sub(rf"(?<![\w.]){re.escape(app)}(?![\w])", f"[{OTHER_APP}]", rest)
        out.append(rest)
        at = end
    out.append(text[at:])
    return "".join(out)
