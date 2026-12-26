# SPDX-License-Identifier: AGPL-3.0-only

"""scn_demo_sandbox_write (P22.06, critical path): the approval loop end to end on the demo's fake platforms.

On a demo install through the real app (the panel's admin setup, then "Try with demo data", which holds the
master key and seals each demo ad connection's sandbox write record), in the order an owner and an agent go:

1. after the load the master switch is off and no action type is enabled (S-05), every demo ad connection has
   its write record (D-13), ``demo_only()`` still holds and the setup principal's ``sql_query`` answers;
2. the agent's ``actions_propose`` (``set_status: paused``) on the puzzle game's TikTok ``sea`` Android
   campaign is refused with "writes are off";
3. the panel turns the master switch on and enables the action type; the proposal is ``pending_approval``;
4. an approval with a wrong re-authentication password is refused and sends nothing; with the right one the
   fake TikTok platform applies it and ``actions_get`` shows ``applied`` with the read-back;
5. isolation: a campaign bound to another demo project is refused without naming it (U-09); a credential for
   a demo connection is refused (panel and MCP); a non-demo connection of the same source with no credential
   takes today's ``LookupError`` path and never the fake; a demo connection whose write record is removed
   sends nothing (D-13); sealing a fake read key for a non-demo connection closes the setup principal's reads;
6. a fresh app on the same data folder reads the campaign as paused (``demo.sandbox_state``).

P24.89: an approved pause of the puzzle game's Apple Ads campaign reads ``serving_status`` NOT_RUNNING on
``live_entity_get``, before and after the restart.

``run_journey`` is the whole scenario; ``tests/gates/test_egress.py`` runs it again under the socket guard.
"""

import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import anyio
import pytest
from fastapi.testclient import TestClient
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from sqlalchemy import Engine

from mia.app import create_app
from mia.demo.identity import ADS_PROJECT_ID, PROJECT_NAMES, REFUND_PROJECT_ID, build_identity
from mia.demo.sandbox import DemoSandbox
from mia.mcp.tokens import SetupTokenStore, StateTokenVerifier, TokenStore
from mia.panel_api.security import CSRF_HEADER, SESSION_COOKIE, csrf_token
from mia.state.connections import writes_enabled
from mia.state.demo import DEMO_CREDENTIAL_REFUSAL, demo_only
from mia.state.projects import ProjectStore
from mia.state.records import SqliteRecordStore, credential_record_id
from mia.vault import Vault
from tests._admin_setup import setup_code
from tests.scenarios._mcp_agent import McpAgent

ORIGIN = "http://127.0.0.1:8790"
PASSWORD = "a panel password for the demo sandbox"  # noqa: S105 - a test password
DEMO_LOAD_LIMIT_S = 300.0  # a hang guard (J-01's demo budget), not a speed test
TIKTOK = "conn-tiktok_ads"
AD_CONNECTIONS = ("conn-apple_ads", "conn-google_ads", "conn-meta_ads", "conn-tiktok_ads")


def _campaign(name: str, source: str = "tiktok_ads") -> str:
    [found] = [c.campaign_id for c in build_identity().campaigns if c.source == source and c.name == name]
    return found


PUZZLE_SEA = _campaign(f"{PROJECT_NAMES[0]} android sea")
PUZZLE_SEA_IOS = _campaign(f"{PROJECT_NAMES[0]} ios sea")
# bound to the habit tracker, not the puzzle game
OTHER_PROJECT_SEA = _campaign(f"{PROJECT_NAMES[1]} android sea")
PUZZLE_APPLE = _campaign(f"{PROJECT_NAMES[0]} ios org", "apple_ads")


@dataclass
class DemoSite:
    client: TestClient
    folder: Path
    key: Path

    @property
    def app(self) -> Any:
        return self.client.app

    @property
    def engine(self) -> Engine:
        return self.app.state.state_engine  # type: ignore[no-any-return]

    @property
    def sandbox(self) -> DemoSandbox:
        return self.app.state.demo_sandbox  # type: ignore[no-any-return]

    def csrf(self) -> dict[str, str]:
        token = self.client.cookies.get(SESSION_COOKIE)
        assert token is not None
        return {CSRF_HEADER: csrf_token(token)}

    def post(self, path: str, body: object | None = None) -> Any:
        return self.client.post(path, json=body, headers=self.csrf())

    def put(self, path: str, body: object) -> Any:
        return self.client.put(path, json=body, headers=self.csrf())

    def delete(self, path: str) -> Any:
        return self.client.delete(path, headers=self.csrf())


@contextmanager
def demo_site(tmp_path: Path) -> Iterator[DemoSite]:
    """A clean install loaded with the demo through the panel (the load that holds the master key)."""
    folder, key = tmp_path / "data", tmp_path / "secrets" / "mia_master_key"
    key.parent.mkdir(parents=True)
    with TestClient(create_app(master_key_path=key, data_dir=folder), base_url=ORIGIN) as client:
        site = DemoSite(client, folder, key)
        setup = client.post("/api/auth/setup", json={"password": PASSWORD, "code": setup_code(client)})
        assert setup.status_code == 201, setup.text
        assert site.post("/api/setup/mode", {"mode": "demo"}).status_code == 200
        deadline = time.monotonic() + DEMO_LOAD_LIMIT_S
        while (state := client.get("/api/setup").json())["demo"]["status"] == "running":
            assert time.monotonic() < deadline, "the demo load did not finish in time"
            time.sleep(0.2)
        assert (state["demo"]["status"], state["demo"]["error"]) == ("done", None)
        yield site


def _pause(campaign: str, status: str = "paused", source: str = "tiktok_ads") -> dict[str, Any]:
    return {"source": source, "entity": f"campaign/{campaign}", "action_type": "set_status",
            "params": {"status": status}}  # fmt: skip


def _apple_live(agent: McpAgent) -> dict[str, Any]:
    live = agent.call(
        "live_entity_get",
        {"project": ADS_PROJECT_ID, "source": "apple_ads", "entity": f"campaign/{PUZZLE_APPLE}"},
    )
    assert not live.get("isError"), live
    fields: dict[str, Any] = live["structuredContent"]["fields"]
    return fields


def _propose(agent: McpAgent, *actions: dict[str, Any]) -> dict[str, Any]:
    return agent.call(
        "actions_propose",
        {"project": ADS_PROJECT_ID, "actions": list(actions), "rationale": "Pause the sea Android campaign."},
    )


def _error_text(result: dict[str, Any]) -> str:
    return " ".join(str(c.get("text", "")) for c in result.get("content", []))


def _setup_principal_reads(site: DemoSite) -> bool:
    """Whether the setup principal's ``sql_query`` on the puzzle game answers rows (P21.04 demo reads)."""
    token = SetupTokenStore(site.engine).issue().token

    async def read() -> bool:
        access = await StateTokenVerifier(lambda: site.engine).verify_token(token)
        assert access is not None
        marker = auth_context_var.set(AuthenticatedUser(access))
        try:
            sql = "SELECT campaign_id FROM core.ad_perf_campaign_country_daily LIMIT 5"
            result = await site.app.state.mcp_server.call_tool(
                "sql_query", {"project": ADS_PROJECT_ID, "sql": sql, "budget": 100}
            )
        except Exception:  # a ToolError: the principal is refused
            return False
        finally:
            auth_context_var.reset(marker)
        return not result.is_error and bool((result.structured_content or {}).get("rows"))

    return anyio.run(read)


def run_journey(tmp_path: Path) -> dict[str, Any]:
    """The whole scenario; returns what the egress gate checks besides the socket guard."""
    with demo_site(tmp_path) as site:
        engine = site.engine
        api = site.sandbox.platform(TIKTOK).api

        # 1. the demo load sealed the sandbox write records; writes stay off (S-05); the demo reads still work
        assert all(writes_enabled(engine, c) for c in AD_CONNECTIONS)
        settings = site.client.get("/api/actions/settings").json()
        assert settings["master_switch"] is False
        assert not [a for p in settings["platforms"] for a in p["actions"] if a["enabled"]]
        assert demo_only(engine)
        assert _setup_principal_reads(site)

        token = TokenStore(engine).create("agent", scopes=("read", "propose", "secrets")).token
        agent = McpAgent(site.client, token)

        # 2. refused while the master switch is off; nothing reaches the fake
        refused = _propose(agent, _pause(PUZZLE_SEA))
        assert refused.get("isError"), refused
        assert "writes are off" in _error_text(refused)

        # 3. the human turns writes on in the panel; the proposal waits for the human's approval
        assert site.put("/api/actions/settings/master-switch", {"on": True}).status_code == 200
        enable = {"platform": "tiktok_ads", "action_type": "set_status", "enabled": True}
        assert site.put("/api/actions/settings/enablement", enable).status_code == 200
        made = _propose(agent, _pause(PUZZLE_SEA))
        assert not made.get("isError"), made
        proposal = made["structuredContent"]
        [action] = proposal["actions"]
        assert action["status"] == "pending_approval"
        assert api.updates == []

        # 4. a wrong re-authentication is refused and sends nothing; the right one applies on the fake
        wrong = site.post(f"/api/actions/{action['action_id']}/approve", {"password": "not the password"})
        assert wrong.status_code in (401, 403), wrong.text
        assert api.updates == []
        done = site.post(f"/api/actions/{action['action_id']}/approve", {"password": PASSWORD})
        assert done.status_code == 200, done.text
        assert done.json()["status"] == "applied", done.json()
        assert len(api.updates) == 1
        assert api.find("campaign", PUZZLE_SEA)["operation_status"] == "DISABLE"
        got = agent.call("actions_get", {"project": ADS_PROJECT_ID, "proposal_id": proposal["proposal_id"]})
        assert not got.get("isError"), got
        [shown] = got["structuredContent"]["actions"]
        assert shown["status"] == "applied"
        assert shown["diff"] == [{"field": "status", "before": "ENABLE", "after": "DISABLE"}]
        [read_back] = [e for e in got["structuredContent"]["events"] if e["to_status"] == "applied"]
        assert "read-back" in read_back["detail"]
        assert "matches every changed field" in read_back["detail"]

        # P24.89: an approved Apple Ads pause reads NOT_RUNNING, as the fake's seeded paused records do
        apple = site.sandbox.platform("conn-apple_ads").api
        assert _apple_live(agent)["serving_status"] == "RUNNING"
        enable = {"platform": "apple_ads", "action_type": "set_status", "enabled": True}
        assert site.put("/api/actions/settings/enablement", enable).status_code == 200
        made = _propose(agent, _pause(PUZZLE_APPLE, source="apple_ads"))
        assert not made.get("isError"), made
        [apple_action] = made["structuredContent"]["actions"]
        approved = site.post(f"/api/actions/{apple_action['action_id']}/approve", {"password": PASSWORD})
        assert approved.status_code == 200, approved.text
        assert approved.json()["status"] == "applied", approved.json()
        assert apple.find("campaigns", PUZZLE_APPLE)["displayStatus"] == "PAUSED"
        paused = _apple_live(agent)
        assert (paused["status"], paused["serving_status"]) == ("PAUSED", "NOT_RUNNING")

        # 5. U-09: a campaign bound to another demo project is refused without naming it
        other = _propose(agent, _pause(OTHER_PROJECT_SEA))
        assert other.get("isError"), other
        assert REFUND_PROJECT_ID not in _error_text(other)
        assert PROJECT_NAMES[1] not in _error_text(other)
        assert len(api.updates) == 1

        # a credential for a demo connection is refused, panel and MCP alike
        for path, body in (
            (
                f"/api/connections/{TIKTOK}/credential",
                {"values": {"access_token": "x", "advertiser_id": "1"}},
            ),
            (f"/api/connections/{TIKTOK}/writes", {"values": {"access_token": "x", "advertiser_id": "1"}}),
        ):
            answer = site.put(path, body)
            assert answer.status_code == 409, (path, answer.text)
            assert DEMO_CREDENTIAL_REFUSAL in answer.text
        link = agent.call(
            "connection_credential_link",
            {"project": ADS_PROJECT_ID, "connection": TIKTOK, "purpose": "write"},
        )
        assert link.get("isError"), link
        assert DEMO_CREDENTIAL_REFUSAL in _error_text(link)

        # D-13: without the write record (Disable writes after the proposal) the dispatch sends nothing, and
        # a new proposal is refused at once
        again = _propose(agent, _pause(PUZZLE_SEA_IOS))
        assert not again.get("isError"), again
        [resume] = again["structuredContent"]["actions"]
        assert site.delete(f"/api/connections/{TIKTOK}/writes").status_code == 200
        later = _propose(agent, _pause(PUZZLE_SEA_IOS))
        assert later.get("isError"), later
        blocked = site.post(f"/api/actions/{resume['action_id']}/approve", {"password": PASSWORD})
        assert blocked.status_code == 200, blocked.text
        assert blocked.json()["status"] == "failed", blocked.json()
        assert "no write credential, D-13); nothing was sent" in str(blocked.json()["detail"])
        assert len(api.updates) == 1

        # a non-demo connection of the same source with no credential: today's LookupError, never the fake
        seen_before = len(api.seen)
        ProjectStore(engine).add_connection(
            "conn-tiktok-own", source="tiktok_ads", level="account", display_name="Own TikTok"
        )
        assert not site.sandbox.handles("conn-tiktok-own")
        live_read = site.app.state.proposals._live_read

        async def own_read() -> None:
            await live_read("conn-tiktok-own", "tiktok_ads", f"campaign/{PUZZLE_SEA}")

        with pytest.raises(LookupError):
            anyio.run(own_read)
        assert len(api.seen) == seen_before

        # sealing a fake read key for a non-demo connection closes the setup principal's reads
        vault = Vault(site.app.state.master_key.key, SqliteRecordStore(engine))
        vault.put(credential_record_id("conn-tiktok-own"), '{"access_token": "fake"}')
        assert not demo_only(engine)
        assert not _setup_principal_reads(site)
        sent = len(api.updates)

    # 6. a fresh app on the same data folder reads the campaign as paused
    with TestClient(create_app(master_key_path=site.key, data_dir=site.folder), base_url=ORIGIN) as client:
        live = McpAgent(client, token).call(
            "live_entity_get",
            {"project": ADS_PROJECT_ID, "source": "tiktok_ads", "entity": f"campaign/{PUZZLE_SEA}"},
        )
        assert not live.get("isError"), live
        assert live["structuredContent"]["fields"]["status"] == "DISABLE", live["structuredContent"]
        apple_after = _apple_live(McpAgent(client, token))
        assert (apple_after["status"], apple_after["serving_status"]) == ("PAUSED", "NOT_RUNNING")
    return {"updates": sent}


def test_the_approval_loop_runs_end_to_end_on_the_demo_sandbox(tmp_path: Path) -> None:
    assert run_journey(tmp_path) == {"updates": 1}
