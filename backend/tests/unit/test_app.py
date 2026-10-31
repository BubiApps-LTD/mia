# SPDX-License-Identifier: AGPL-3.0-only

"""Acceptance test for P0.02: the app factory serves /healthz."""

import httpx
from hypothesis import given
from hypothesis import strategies as st

from mia.app import create_app


async def test_healthz_returns_ok() -> None:
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_unknown_path_is_404() -> None:
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/does-not-exist")
    assert response.status_code == 404


@given(st.integers(min_value=1, max_value=3))
def test_factory_returns_independent_apps(count: int) -> None:
    apps = [create_app() for _ in range(count)]
    assert len({id(app) for app in apps}) == count
