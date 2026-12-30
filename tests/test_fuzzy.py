from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from conftest import manual_only_config, write_json
from fastapi.testclient import TestClient
from mcp import Client
from textual.widgets import Input, Static

from hikari_d.core import Core
from hikari_d.server.api import create_app
from hikari_d.server.mcp_server import build_mcp
from hikari_d.store import ManualStore
from hikari_d.tui.app import HikariApp
from hikari_d.util import damerau_levenshtein, normalize_match_text, relevance

SPITZ_DATA: dict[str, Any] = {
    "name": "スピッツ (Spitz)",
    "description": "テスト用のバンドデータ",
    "items": [
        {
            "id": "overview",
            "title": "スピッツ (Spitz) — バンド概要",
            "content": "日本の4人組ロックバンド（英語表記: Spitz / SPITZ）。1987年に結成。",
            "tags": ["スピッツ", "Spitz", "SPITZ", "バンド", "概要"],
            "url": "https://spitz-web.com/",
        },
        {
            "id": "members",
            "title": "メンバー構成",
            "content": "ボーカルは草野マサムネ。サポートにクジヒロコ。",
            "tags": ["スピッツ", "Spitz", "メンバー", "草野マサムネ"],
        },
        {
            "id": "unrelated",
            "title": "無関係なメモ",
            "content": "今日の天気は晴れ。買い物リスト: りんご、みかん。",
            "tags": ["memo"],
        },
    ],
}

TYPO_DATA: dict[str, Any] = {
    "name": "タイポを含むメモ",
    "items": [
        {
            "id": "typo-doc",
            "title": "Spiitzz のメモ",
            "content": "本文に Spiitzz と書かれたメモ。",
            "tags": ["typo"],
        }
    ],
}


def _home(tmp_path: Path) -> Path:
    write_json(tmp_path / "data" / "spitz.json", SPITZ_DATA)
    write_json(tmp_path / "data" / "typo.json", TYPO_DATA)
    return tmp_path


def _core(tmp_path: Path, *, disable_typo_source: bool = False) -> Core:
    cfg = manual_only_config()
    if disable_typo_source:
        cfg.manual.disabled = ["manual:typo"]
    return Core(_home(tmp_path), config=cfg)


# ---------------------------------------------------------------------- unit: distance / normalization
def test_normalize_match_text() -> None:
    assert normalize_match_text("ＳＰＩＴＺ スピッツ") == "spitz すぴっつ"
    assert normalize_match_text("SpItZ") == "spitz"
    assert normalize_match_text("ｽﾋﾟｯﾂ") == "すぴっつ"  # 半角カナ → NFKC → カナ→ひら
    assert normalize_match_text("") == ""


def test_damerau_levenshtein() -> None:
    assert damerau_levenshtein("spitz", "spitz") == 0
    assert damerau_levenshtein("spiitzz", "spitz") == 2  # 挿入2回
    assert damerau_levenshtein("spitz", "spiitzz") == 2
    assert damerau_levenshtein("sptiz", "spitz") == 1  # 隣接 transposition
    assert damerau_levenshtein("kitten", "sitting") == 3
    assert damerau_levenshtein("abc", "") == 3
    # max_distance による早期リターン（長さの差が上限を超える）
    assert damerau_levenshtein("abcdef", "abcd", 1) == 2  # max_distance + 1


# ---------------------------------------------------------------------- unit: relevance
def test_relevance_keeps_exact_and_partial_scoring() -> None:
    tags = ["protocol", "ai"]
    assert relevance("mcp", "MCP (Model Context Protocol)", tags, "body") == 100.0
    assert relevance("zebra", "Other", ["zebra"], "nothing") == 60.0
    assert relevance("zebra", "Plain", [], "All about zebras") == 35.0
    assert relevance("spi", "Spitz", [], "") == 100.0  # 部分一致（前方一致）
    assert relevance("spitz", "Spitz", [], "") == 100.0
    assert relevance("", "Spitz", [], "") == 0.0
    assert relevance("   ", "Spitz", [], "") == 0.0
    assert relevance("!!!", "Spitz", [], "") == 0.0
    # 複数語: 語ごとの部分一致（従来どおり）
    assert relevance("zebra stripes", "Plain", [], "All about zebras and stripes") == 16.0
    assert relevance("zebra stripes", "Zebra facts", [], "nothing") == 25.0
    assert relevance("zebra stripes", "Other", ["zebra"], "nothing") == 15.0


def test_relevance_fuzzy_typos_in_both_directions() -> None:
    # クエリ側のタイポ → 正しいデータにヒット
    assert relevance("Spiitzz", "Spitz", [], "") == 30.0  # 距離2: title fuzzy(30)
    assert relevance("Sptiz", "Spitz", [], "") == 45.0  # transposition 距離1
    assert relevance("mcq", "MCP", [], "") == 45.0  # 3文字でも title は1編集まで許容
    # データ側のタイポ → 正しいクエリにヒット（Spitz -> Spiitzz）
    assert relevance("Spitz", "Spiitzz band", [], "") == 30.0
    assert relevance("SPITZ", "Spiitzz", [], "") == 30.0
    # タグ・本文のタイポ
    assert relevance("Spiitzz", "Other", ["Spitz"], "nothing") == 18.0
    assert relevance("Spiitz", "Other", [], "Spitz is a band") == 15.0  # 距離1: 本文 fuzzy
    assert relevance("Spiitzz", "Other", [], "Spitz is a band") == 10.0  # 距離2: 本文 fuzzy
    # 4文字クエリは本文の1編集まで許容（fuzzy 15 + 逆方向部分一致 10）
    assert relevance("mcpp", "Other", [], "mentions mcp here") == 25.0
    # 同綴りの1文字違い（5文字 vs 5文字、距離2）はしきい値外
    assert relevance("spitz", "spxzz", [], "") == 0.0
    # 長さが離れすぎているものは対象外（部分一致でもしない語）
    assert relevance("spitz", "spxzzzzz", [], "") == 0.0
    # 3文字クエリは長い語の内部と fuzzy 一致しない（"not" が "protocol" 内の "rot" に誤爆しない）
    assert relevance("zzz-not-found", "MCP (Model Context Protocol)", ["protocol", "ai", "agent"], "body") == 0.0
    # 3文字クエリは本文の fuzzy 対象外（ノイズ防止）
    assert relevance("sqi", "スピッツ (Spitz)", ["スピッツ"], "spitz is here") == 0.0
    assert relevance("mcq", "Other", [], "mentions mcp here") == 0.0
    # 完全に無関係
    assert relevance("zzzzqqqq", "スピッツ (Spitz)", ["スピッツ"], "日本のバンド") == 0.0


def test_relevance_fuzzy_japanese_and_kana_folding() -> None:
    # カタカナ/ひらがな・全角/半角の揺れは正規化で完全一致になる
    assert relevance("すぴっつ", "スピッツ (Spitz)", [], "") == 100.0
    assert relevance("ｽﾋﾟｯﾂ", "スピッツ (Spitz)", [], "") == 100.0
    assert relevance("ＳＰＩＴＺ", "Spitz", [], "") == 100.0
    # 日本語のタイポ（1文字多い）
    assert relevance("スピッツツ", "スピッツ", [], "") >= 45.0
    assert relevance("スピッツズ", "スピッツ", [], "") >= 45.0
    # 本文中の日本語ラン（空白なし）でもウィンドウ走査で拾う:
    # fuzzy(距離1) +15 と逆方向部分一致（「すぴっつ」がクエリに含まれる）+10 の合計
    score = relevance("スピッツツ", "無関係", [], "日本のロックバンド「スピッツ」の紹介です。")
    assert score == 25.0
    # 別物の日本語クエリはヒットしない
    assert relevance("ミスチル", "スピッツ", [], "日本のロックバンド。") == 0.0


def test_relevance_reverse_partial_and_multiword_fuzzy() -> None:
    # フィールド側の語がクエリに含まれる（部分一致の逆方向）
    assert relevance("spitzband", "Spitz", [], "") == 30.0
    assert relevance("spitzband", "Other", ["Spitz"], "nothing") == 20.0
    assert relevance("spitzband", "Other", [], "Spitz is a band") == 10.0
    # 複数語クエリ: 1語がタイポでもヒット
    assert relevance("spitz bannd", "SPITZ band", [], "nothing") == 43.0  # 25 + fuzzy 18
    assert relevance("spitz bannd", "Other", ["Spitz", "band"], "nothing") == 27.0  # 15 + fuzzy 12


# ---------------------------------------------------------------------- integration: store / core
def test_store_and_core_fuzzy_search(tmp_path: Path) -> None:
    core = _core(tmp_path)

    response = asyncio.run(core.search("Spiitzz", sources=["manual:spitz"], limit=5))
    ids = [result.id for result in response.results]
    assert ids[0] == "manual:spitz:overview"
    assert "manual:spitz:members" in ids
    assert "manual:spitz:unrelated" not in ids
    assert response.results[0].score > response.results[1].score
    assert response.errors == []

    # 大文字小文字・全角・ひらがな・transposition・日本語タイポ
    for query in ("Spiitzz", "spiitzz", "SPIITZZ", "Ｓｐｉｉｔｚｚ", "Sptiz", "すぴっつ", "スピッツツ"):
        top = asyncio.run(core.search(query, sources=["manual:spitz"], limit=3)).results
        assert top, f"no hit for {query!r}"
        assert top[0].id == "manual:spitz:overview", f"unexpected top for {query!r}: {top[0].id}"

    # 部分一致・逆方向の部分一致
    partial_ids = [r.id for r in asyncio.run(core.search("spi", sources=["manual:spitz"])).results]
    assert "manual:spitz:overview" in partial_ids
    reverse_ids = [r.id for r in asyncio.run(core.search("spitzband", sources=["manual:spitz"])).results]
    assert "manual:spitz:overview" in reverse_ids

    # データ側がタイポしていても、正しいクエリでヒットする（Spitz -> Spiitzz）
    all_ids = [r.id for r in asyncio.run(core.search("Spitz", limit=10)).results]
    assert all_ids[0] == "manual:spitz:overview"
    assert "manual:typo:typo-doc" in all_ids

    # 全く違う語はノイズを返さない
    assert asyncio.run(core.search("zzzzqqqq", sources=["manual:spitz"])).results == []

    # store 直接でも同じ
    store = ManualStore(tmp_path / "data")
    hits = store.search("スピッツツ", {"manual:spitz"})
    assert hits and hits[0][0].id == "manual:spitz:overview"


# ---------------------------------------------------------------------- integration: API / MCP / TUI
def test_fuzzy_search_through_api_mcp_and_tui(tmp_path: Path) -> None:
    core = _core(tmp_path, disable_typo_source=True)
    app = create_app(core)
    with TestClient(app) as client:
        response = client.get("/api/search", params={"q": "Spiitzz", "sources": "manual:spitz"})
        assert response.status_code == 200
        data = response.json()
        assert data["results"][0]["id"] == "manual:spitz:overview"
        assert data["results"][0]["snippet"]  # 抜粋付き

        mcp_result = asyncio.run(
            _call_mcp_search(core, "Spiitzz", ["manual:spitz"])
        )
        assert mcp_result["results"][0]["id"] == "manual:spitz:overview"

    asyncio.run(_tui_search(tmp_path))


async def _call_mcp_search(core: Core, query: str, sources: list[str]) -> dict[str, Any]:
    async with Client(build_mcp(core)) as client:
        result = await client.call_tool("search_info", {"query": query, "sources": sources})
        assert result.is_error is False
        return result.structured_content


async def _tui_search(tmp_path: Path) -> None:
    core = _core(tmp_path, disable_typo_source=True)
    tui = HikariApp(core, autostart=False)
    async with tui.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        tui.query_one("#search-input", Input).value = "Spiitzz"
        await pilot.pause()
        await pilot.press("enter")
        for _ in range(3):
            await pilot.pause()
            await tui.workers.wait_for_complete()
        await pilot.pause()
        assert tui._results and tui._results[0].id == "manual:spitz:overview"
        detail = tui.query_one("#detail", Static).content.plain
        assert "スピッツ" in detail
