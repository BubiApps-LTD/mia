# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P20.03: ``MIA_LOCAL_URL``, the host-side address of the panel and ``/mcp``.

An install published on another host port (``-p 127.0.0.1:8791:8790``) sets ``MIA_LOCAL_URL`` so every
link, client line and hint names the port the human's browser and the agent's client really reach. Only a
plain ``http`` loopback origin is accepted (S-09: remote access uses the public URL over HTTPS); anything
else stops startup with one fixed message.
"""

from pathlib import Path

import pytest

from mia.app import create_app
from mia.doctor import check_ports
from mia.mcp.tokens import (
    LOCAL_URL_ENV,
    LOCAL_URL_ERROR,
    LocalUrlError,
    endpoint_url,
    local_endpoint,
    local_origin,
)

DEFAULT = "http://127.0.0.1:8790"


def test_unset_or_empty_means_the_default() -> None:
    assert local_origin({}) == DEFAULT
    assert local_endpoint({}) == f"{DEFAULT}/mcp"
    assert local_origin({LOCAL_URL_ENV: ""}) == DEFAULT
    assert local_origin({LOCAL_URL_ENV: "   "}) == DEFAULT


@pytest.mark.parametrize(
    ("value", "origin"),
    [
        ("http://127.0.0.1:8791/", "http://127.0.0.1:8791"),
        ("http://127.0.0.1:8791", "http://127.0.0.1:8791"),
        ("http://localhost:8791", "http://localhost:8791"),
        ("http://[::1]:8791", "http://[::1]:8791"),
        ("http://127.0.0.1:1", "http://127.0.0.1:1"),
        ("http://127.0.0.1:65535", "http://127.0.0.1:65535"),
    ],
)
def test_a_loopback_origin_is_accepted(value: str, origin: str) -> None:
    env = {LOCAL_URL_ENV: value}
    assert local_origin(env) == origin
    assert local_endpoint(env) == f"{origin}/mcp"


@pytest.mark.parametrize(
    "value",
    [
        "https://127.0.0.1:8791",  # loopback is plain http; HTTPS is the public URL's job
        "http://0.0.0.0:8791",
        "http://192.168.1.5:8791",
        "http://example.com",
        "127.0.0.1:8791",  # no scheme
        "http://127.0.0.1:0",
        "http://127.0.0.1:65536",
        "http://127.0.0.1:8791/panel",
        "http://127.0.0.1:8791//",
        "http://user@127.0.0.1:8791",
        "http://127.0.0.1:8791?x=1",
        "http://127.0.0.1:8791#top",
        "http://127.0.0.1:\uff18\uff17\uff19\uff11",  # full-width digits
        "http://127.0.0.1",  # the port is required
        "http://127.0.0.1:",
        "http://127.0.0.2:8791",
        "http://LOCALHOST.:8791",
        "http://127.0.0.1:8791\n",
    ],
)
def test_anything_else_is_refused_with_the_message(value: str) -> None:
    with pytest.raises(LocalUrlError) as raised:
        local_origin({LOCAL_URL_ENV: value})
    assert str(raised.value) == LOCAL_URL_ERROR
    assert LOCAL_URL_ERROR == (
        "MIA_LOCAL_URL must be http://127.0.0.1:<port> (loopback only; remote access uses the public URL "
        "over HTTPS)"
    )


def test_the_process_environment_drives_the_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(LOCAL_URL_ENV, "http://127.0.0.1:8791/")
    assert local_origin() == "http://127.0.0.1:8791"
    assert endpoint_url(None) == "http://127.0.0.1:8791/mcp"
    assert endpoint_url("https://mia.example.test/") == "https://mia.example.test/mcp"  # a public URL wins
    monkeypatch.delenv(LOCAL_URL_ENV)
    assert endpoint_url(None) == f"{DEFAULT}/mcp"


def test_a_bad_value_stops_startup(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv(LOCAL_URL_ENV, "http://0.0.0.0:8790")
    with pytest.raises(LocalUrlError, match="loopback only"):
        create_app(data_dir=tmp_path)


def test_the_doctor_names_the_published_port(tmp_path: Path) -> None:
    net = tmp_path / "net"
    net.mkdir()
    # one socket listening on 0.0.0.0:8790 (0x2256) inside the container
    (net / "tcp").write_text(
        "  sl  local_address rem_address   st\n   0: 00000000:2256 00000000:0000 0A\n", encoding="utf-8"
    )
    (net / "tcp6").write_text("  sl  local_address rem_address   st\n", encoding="utf-8")
    text = check_ports(tmp_path, local="http://127.0.0.1:8791").detail
    assert "127.0.0.1:8791" in text
    assert "the service listens on 0.0.0.0:8790" in text  # the container port stays 8790
    assert "default 127.0.0.1:8790" not in text
