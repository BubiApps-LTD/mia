# SPDX-License-Identifier: AGPL-3.0-only

"""P11.29: ``raise_nofile()`` lifts the soft open-file limit to the hard one without privilege."""

import json
import resource
import subprocess
import sys

import pytest

from mia import runtime
from mia.runtime import NOFILE_CEILING, NOFILE_RECOMMENDED, OpenFileLimit, raise_nofile
from tests._many_pulls import BACKEND, soft_nofile

PROBE = (
    "import json, resource\n"
    "from mia.runtime import raise_nofile\n"
    "before = resource.getrlimit(resource.RLIMIT_NOFILE)\n"
    "raise_nofile()\n"
    "print(json.dumps([before, resource.getrlimit(resource.RLIMIT_NOFILE)]))\n"
)


def test_a_process_started_at_soft_256_ends_at_the_hard_limit() -> None:
    done = subprocess.run(  # noqa: S603 - our own interpreter
        [sys.executable, "-c", PROBE],
        preexec_fn=soft_nofile(256),
        cwd=BACKEND,
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    (soft_before, hard), (soft, hard_after) = json.loads(done.stdout)
    assert soft_before == 256
    assert hard_after == hard
    expected = NOFILE_CEILING if hard == resource.RLIM_INFINITY else min(hard, NOFILE_CEILING)
    assert soft == expected


def test_a_refused_change_is_logged_not_raised(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(resource, "getrlimit", lambda _kind: (256, 4096))

    def refuse(_kind: int, _limits: tuple[int, int]) -> None:
        raise ValueError("not allowed")

    monkeypatch.setattr(resource, "setrlimit", refuse)
    with caplog.at_level("INFO", logger="mia.runtime"):
        limit = raise_nofile()
    assert limit == OpenFileLimit(256, 4096)
    assert "could not raise the open-file limit" in caplog.text
    assert "open-file limit of this server is 4096" in caplog.text  # hard below 65,536 warns


def test_the_soft_limit_is_never_lowered(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[int, int]] = []
    monkeypatch.setattr(resource, "getrlimit", lambda _kind: (2_000_000, resource.RLIM_INFINITY))
    monkeypatch.setattr(resource, "setrlimit", lambda _kind, limits: calls.append(limits))
    assert raise_nofile().soft == 2_000_000
    assert calls == []


def test_only_a_hard_limit_below_the_recommendation_warns() -> None:
    assert OpenFileLimit(1024, NOFILE_RECOMMENDED - 1).warning is not None
    assert OpenFileLimit(1024, NOFILE_RECOMMENDED).warning is None
    assert OpenFileLimit(1024, resource.RLIM_INFINITY).warning is None
    assert runtime.open_file_limit() == OpenFileLimit(*resource.getrlimit(resource.RLIMIT_NOFILE))
