from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from hikari_d.config import AppConfig
from hikari_d.core import Core
from hikari_d.server.api import create_app


@pytest.fixture
def client(core: Core) -> Iterator[TestClient]:
    app = create_app(core)
    with TestClient(app) as test_client:
        yield test_client


def test_health_root_docs_and_skill(client: TestClient, core: Core) -> None:
    health = client.get("/api/health")
    assert health.status_code == 200
    body = health.json()
    assert body["status"] == "ok" and body["name"] == "HIKARI-D"
    assert body["mcp_endpoint"] == "/mcp"
    assert body["sources_enabled"] == 2

    root = client.get("/").json()
    assert root["api"] == "/api" and root["mcp"] == "/mcp" and root["skill"] == "/api/skill"

    assert client.get("/docs").status_code == 200
    openapi = client.get("/openapi.json")
    assert openapi.status_code == 200
    paths = openapi.json()["paths"]
    assert "/api/search" in paths and "/api/items" in paths and "/api/fetch" in paths

    skill = client.get("/api/skill")
    assert skill.status_code == 200
    assert skill.headers["content-type"].startswith("text/markdown")
    assert "name: hikari-info" in skill.text
    assert core.api_base() in skill.text


def test_sources_and_search(client: TestClient) -> None:
    sources = client.get("/api/sources").json()["sources"]
    ids = [s["id"] for s in sources]
    assert ids[:2] == ["manual:glossary", "manual:notes"]
    assert next(s for s in sources if s["id"] == "manual:glossary")["item_count"] == 2

    response = client.get("/api/search", params={"q": "MCP", "sources": "manual:glossary"})
    assert response.status_code == 200
    data = response.json()
    assert data["query"] == "MCP"
    assert data["sources"] == ["manual:glossary"]
    assert [r["id"] for r in data["results"]] == [
        "manual:glossary:mcp",
        "manual:glossary:streamable-http",
    ]
    assert data["results"][0]["content"] is None
    assert data["errors"] == [] and data["cached"] is False

    full = client.get(
        "/api/search", params={"q": "MCP", "sources": "manual:glossary", "include_content": "true"}
    ).json()
    assert "オープンプロトコル" in full["results"][0]["content"]

    # omitted sources -> enabled sources (manual only in this test config)
    default = client.get("/api/search", params={"q": "MCP", "limit": 2}).json()
    assert default["sources"] == ["manual:glossary", "manual:notes"]
    assert len(default["results"]) == 2

    # empty sources parameter behaves like omitted
    default2 = client.get("/api/search", params={"q": "MCP", "sources": "  "}).json()
    assert default2["sources"] == ["manual:glossary", "manual:notes"]


def test_search_validation_errors(client: TestClient) -> None:
    missing_q = client.get("/api/search")
    assert missing_q.status_code == 422

    blank_q = client.get("/api/search", params={"q": "   "})
    assert blank_q.status_code == 400
    assert blank_q.json()["code"] == "bad_request"

    bad_source = client.get("/api/search", params={"q": "MCP", "sources": "nope,brave"})
    assert bad_source.status_code == 400
    body = bad_source.json()
    assert body["code"] == "unknown_source"
    assert body["unknown_sources"] == ["nope"]
    assert "brave" in body["unavailable_sources"]
    assert "manual:glossary" in body["available_sources"]

    bad_limit = client.get("/api/search", params={"q": "MCP", "limit": 0})
    assert bad_limit.status_code == 422


def test_items_crud_and_errors(client: TestClient, core: Core, home: Path) -> None:
    created = client.post(
        "/api/items",
        json={
            "source": "notes",
            "title": "API Note",
            "content": "A note created through the REST API about zebras.",
            "tags": ["api", "zebra"],
            "url": "https://example.com/api-note",
        },
    )
    assert created.status_code == 201
    item = created.json()
    assert item["id"] == "manual:notes:api-note"
    assert item["source"] == "manual:notes" and item["tags"] == ["api", "zebra"]
    assert (home / "data" / "notes.json").exists()
    assert any(i["id"] == item["id"] for i in client.get("/api/items").json()["items"])

    listed = client.get("/api/items", params={"source": "manual:notes"}).json()
    assert [i["id"] for i in listed["items"]] == ["manual:notes:welcome", "manual:notes:api-note"]

    got = client.get(f"/api/items/{item['id']}")
    assert got.status_code == 200 and got.json()["title"] == "API Note"
    encoded = client.get("/api/items/" + item["id"].replace(":", "%3A"))
    assert encoded.status_code == 200 and encoded.json()["id"] == item["id"]

    updated = client.put(
        f"/api/items/{item['id']}",
        json={"content": "Updated via PUT", "url": ""},
    )
    assert updated.status_code == 200
    body = updated.json()
    assert body["content"] == "Updated via PUT"
    assert body["title"] == "API Note" and body["url"] is None
    assert core.get_item(item["id"]).url is None

    # omitted fields stay untouched
    kept = client.put(f"/api/items/{item['id']}", json={"title": "API Note Renamed"}).json()
    assert kept["title"] == "API Note Renamed" and kept["content"] == "Updated via PUT"

    search = client.get("/api/search", params={"q": "Updated via PUT", "sources": "manual:notes"}).json()
    assert search["results"][0]["id"] == item["id"]

    deleted = client.delete(f"/api/items/{item['id']}")
    assert deleted.status_code == 200
    assert deleted.json() == {"deleted": True, "id": item["id"], "source": "manual:notes"}
    missing = client.get(f"/api/items/{item['id']}")
    assert missing.status_code == 404
    assert missing.json()["code"] == "item_not_found"

    bad_source = client.post("/api/items", json={"source": "../evil", "title": "x", "content": "y"})
    assert bad_source.status_code == 400 and bad_source.json()["code"] == "bad_request"

    reserved = client.post(
        "/api/items", json={"source": "wikipedia-ja", "title": "x", "content": "y"}
    )
    assert reserved.status_code == 400

    assert client.get("/api/items", params={"source": "manual:nope"}).status_code == 404
    assert client.get("/api/items", params={"source": "wikipedia-ja"}).status_code == 400

    invalid = client.post("/api/items", json={"source": "notes", "title": "", "content": ""})
    assert invalid.status_code == 422


def test_fetch_route_errors_without_network(client: TestClient) -> None:
    bad_scheme = client.post("/api/fetch", json={"url": "ftp://example.com/file"})
    assert bad_scheme.status_code == 400
    assert bad_scheme.json()["code"] == "fetch_failed"

    missing = client.get("/api/fetch")
    assert missing.status_code == 422

    private = client.get("/api/fetch", params={"url": "http://127.0.0.1:9/secret"})
    assert private.status_code == 400
    assert "ローカル" in private.json()["error"] or "プライベート" in private.json()["error"]

    too_small = client.post("/api/fetch", json={"url": "https://example.com", "max_chars": 10})
    assert too_small.status_code == 422


def test_custom_prefix_and_mcp_path(home: Path) -> None:
    cfg = AppConfig()
    for provider in cfg.providers.values():
        provider.enabled = False
    cfg.server.api_prefix = "/v1/"
    cfg.server.mcp_path = "/mcp-http"
    core = Core(home, config=cfg)
    app = create_app(core)
    with TestClient(app) as client:
        assert client.get("/v1/health").status_code == 200
        assert client.get("/api/health").status_code == 404
        root = client.get("/").json()
        assert root["api"] == "/v1" and root["mcp"] == "/mcp-http" and root["skill"] == "/v1/skill"
        assert client.get("/v1/skill").status_code == 200
        assert "http://127.0.0.1:8787/v1" in client.get("/v1/skill").text
        assert "http://127.0.0.1:8787/mcp-http" in client.get("/v1/skill").text
