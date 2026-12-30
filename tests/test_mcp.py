from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import httpx
import pytest
from conftest import free_port, manual_only_config
from mcp import Client
from mcp.extensions.skills.client import SkillsClientExtension

from hikari_d.core import Core
from hikari_d.server.manager import ServerManager
from hikari_d.server.mcp_server import build_mcp


def test_mcp_tools_and_resources_in_memory(core: Core) -> None:
    async def scenario() -> None:
        async with Client(build_mcp(core), extensions=[SkillsClientExtension()]) as client:
            tools = await client.list_tools()
            names = {tool.name for tool in tools.tools}
            assert names == {
                "search_info",
                "list_sources",
                "get_item",
                "list_items",
                "read_url",
                "add_note",
            }
            search_tool = next(t for t in tools.tools if t.name == "search_info")
            assert search_tool.input_schema["required"] == ["query"]
            annotations = {t.name: t.annotations for t in tools.tools}
            assert annotations["add_note"].read_only_hint is False
            assert annotations["search_info"].read_only_hint is True

            result = await client.call_tool(
                "search_info", {"query": "MCP", "sources": ["manual:glossary"], "limit": 5}
            )
            assert result.is_error is False
            data = result.structured_content
            assert data["query"] == "MCP"
            assert [r["id"] for r in data["results"]] == [
                "manual:glossary:mcp",
                "manual:glossary:streamable-http",
            ]
            assert data["results"][0]["kind"] == "manual" and data["errors"] == []
            # content text also contains the JSON payload for clients that read text only
            assert "manual:glossary:mcp" in result.content[0].text

            full = await client.call_tool(
                "search_info",
                {"query": "MCP", "sources": ["manual:glossary"], "include_content": True},
            )
            assert "オープンプロトコル" in full.structured_content["results"][0]["content"]

            bad = await client.call_tool("search_info", {"query": "x", "sources": ["nope"]})
            assert "error" in bad.structured_content
            assert bad.structured_content["unknown_sources"] == ["nope"]
            assert "manual:glossary" in bad.structured_content["available_sources"]

            sources = await client.call_tool("list_sources", {})
            ids = [s["id"] for s in sources.structured_content["sources"]]
            assert ids[:2] == ["manual:glossary", "manual:notes"]

            got = await client.call_tool("get_item", {"id": "manual:glossary:mcp"})
            assert got.structured_content["title"].startswith("MCP")
            missing = await client.call_tool("get_item", {"id": "manual:glossary:nope"})
            assert "error" in missing.structured_content

            items = await client.call_tool("list_items", {"source": "manual:notes"})
            assert [i["id"] for i in items.structured_content["items"]] == ["manual:notes:welcome"]
            items_bad = await client.call_tool("list_items", {"source": "wikipedia-ja"})
            assert "error" in items_bad.structured_content

            added = await client.call_tool(
                "add_note",
                {
                    "title": "MCP Note",
                    "content": "saved via mcp",
                    "tags": ["mcp"],
                    "source": "mcp-notes",
                },
            )
            item = added.structured_content["item"]
            assert item["id"] == "manual:mcp-notes:mcp-note"
            assert core.get_item(item["id"]).title == "MCP Note"
            added_bad = await client.call_tool(
                "add_note", {"title": "x", "content": "y", "source": "wikipedia-ja"}
            )
            assert "error" in added_bad.structured_content

            read_bad = await client.call_tool("read_url", {"url": "ftp://example.com"})
            assert "error" in read_bad.structured_content

            resources = await client.list_resources()
            uris = {str(r.uri) for r in resources.resources}
            assert {"hikari://sources", "hikari://skill"} <= uris
            sources_text = (await client.read_resource("hikari://sources")).contents[0].text
            assert "manual:glossary" in sources_text
            skill_text = (await client.read_resource("hikari://skill")).contents[0].text
            assert "name: hikari-info" in skill_text

            # MCP Skills extension (io.modelcontextprotocol/skills)
            capabilities = client.server_capabilities
            assert SkillsClientExtension.identifier in (capabilities.extensions or {})
            skills_api = client.extension(SkillsClientExtension)
            listed = await skills_api.list_skills()
            entry = next(s for s in listed.skills if s.name == "hikari-info")
            assert str(entry.uri) == "skill://hikari-info/SKILL.md"
            got = await skills_api.get_skill(str(entry.uri))
            file = await skills_api.read_file(got.skill, "SKILL.md")
            assert "name: hikari-info" in file.text
            assert core.api_base() in file.text

    asyncio.run(scenario())


def test_mcp_over_streamable_http_and_dns_rebinding_guard(home: Path) -> None:
    port = free_port()
    core = Core(home, config=manual_only_config(port=port))
    manager = ServerManager(core)
    assert manager.start(), manager.status()
    try:
        async def scenario() -> dict[str, Any]:
            async with Client(
                f"http://127.0.0.1:{port}/mcp", extensions=[SkillsClientExtension()]
            ) as client:
                assert client.instructions and "search_info" in client.instructions
                tools = await client.list_tools()
                assert "search_info" in {t.name for t in tools.tools}
                skills_api = client.extension(SkillsClientExtension)
                listed = await skills_api.list_skills()
                assert [s.name for s in listed.skills] == ["hikari-info"]
                result = await client.call_tool(
                    "search_info", {"query": "MCP", "sources": ["manual:glossary"], "limit": 3}
                )
                assert result.is_error is False
                return result.structured_content

        data = asyncio.run(scenario())
        assert data["results"][0]["id"] == "manual:glossary:mcp"

        # Foreign Host header on the MCP endpoint is rejected (DNS rebinding protection on localhost).
        rejected = httpx.post(
            f"http://127.0.0.1:{port}/mcp",
            headers={
                "Host": "evil.example",
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
            },
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            timeout=5.0,
        )
        assert rejected.status_code == 421

        health = httpx.get(f"http://127.0.0.1:{port}/api/health", timeout=5.0)
        assert health.status_code == 200 and health.json()["status"] == "ok"
    finally:
        manager.stop()
    assert manager.running is False


def test_manager_reports_port_conflict(home: Path) -> None:
    port = free_port()
    first = ServerManager(Core(home, config=manual_only_config(port=port)))
    assert first.start(), first.status()
    try:
        second = ServerManager(Core(home, config=manual_only_config(port=port)))
        assert second.start() is False
        status = second.status()
        assert status["running"] is False
        assert status["error"] and str(port) in status["error"]
    finally:
        first.stop()


def test_manager_restart_picks_up_new_port_and_config(home: Path) -> None:
    port1 = free_port()
    port2 = free_port()
    core = Core(home, config=manual_only_config(port=port1))
    manager = ServerManager(core)
    assert manager.start()
    try:
        assert httpx.get(f"http://127.0.0.1:{port1}/api/health", timeout=5).status_code == 200
        new_cfg = core.config.model_copy(deep=True)
        new_cfg.server.port = port2
        core.replace_config(new_cfg)
        assert manager.restart()
        assert manager.status()["port"] == port2
        assert httpx.get(f"http://127.0.0.1:{port2}/api/health", timeout=5).status_code == 200
        assert manager.status()["mcp_url"] == f"http://127.0.0.1:{port2}/mcp"
    finally:
        manager.stop()
    with pytest.raises(httpx.TransportError):
        httpx.get(f"http://127.0.0.1:{port2}/api/health", timeout=1.0)
