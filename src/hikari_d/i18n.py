"""Runtime language switching for user-presentable strings (TUI and lower layers).

The active language is resolved per lookup:

- ``"auto"`` / ``""`` / ``None`` -> the OS language (detected at import, ``OS_LANGUAGE``)
- ``"ja"`` -> Japanese
- ``"en"`` -> English
- anything else -> English (safe fallback for an international UI)

``set_language`` stores the raw setting; ``get_language`` resolves it on every call so a
language switch takes effect immediately without rebuilding anything else.
"""

from __future__ import annotations

import os
from typing import Any

_LANGS = ("ja", "en")

#: Raw setting stored by ``set_language`` (None = auto / OS language).
_LANGUAGE: str | None = None


def _detect_os_language() -> str:
    """Detect the OS/UI language from environment variables; fall back to ja.

    The project audience is Japanese-first, so anything unrecognized means Japanese.
    ``locale.getdefaultlocale()`` is deprecated on Python 3.13, hence the env-var chain.
    """
    for var in ("LC_ALL", "LC_MESSAGES", "LANG"):
        value = (os.environ.get(var) or "").lower()
        if value:
            if value.startswith("ja"):
                return "ja"
            if value.startswith("en"):
                return "en"
    return "ja"


#: Language detected at import time (used as the "auto" resolution).
OS_LANGUAGE: str = _detect_os_language()


def resolve_language(code: str | None) -> str:
    """Resolve a raw language setting to ``"ja"`` or ``"en"``."""
    if code is None or code == "" or code == "auto":
        return OS_LANGUAGE
    code = code.strip().lower()
    if code in _LANGS:
        return code
    return "en"


def set_language(code: str | None) -> None:
    """Store the raw language setting (``"auto"`` / ``"ja"`` / ``"en"``)."""
    global _LANGUAGE
    _LANGUAGE = code


def get_language() -> str:
    """Return the currently resolved language (``"ja"`` or ``"en"``)."""
    return resolve_language(_LANGUAGE)


def t(key: str, /, **fmt: Any) -> str:
    """Translate ``key`` into the active language. Missing keys fall back ja -> en -> key.

    The first parameter is positional-only so format fields named ``key`` are allowed.
    """
    lang = get_language()
    table = STRINGS.get(lang) or STRINGS["ja"]
    template = table.get(key)
    if template is None:
        template = STRINGS["ja"].get(key) or STRINGS["en"].get(key) or key
    return template.format(**fmt) if fmt else template


# --------------------------------------------------------------------- string tables
# ja = Japanese (primary), en = English.
STRINGS: dict[str, dict[str, str]] = {
    "ja": {
        # ---- shared / widgets
        "kind_manual": "手動",
        "kind_web": "Web",
        "count_items": "{n}件",
        "unavailable": "利用不可",
        "disabled": "無効",
        # ---- app chrome
        "app_subtitle": "情報ハブ",
        "sidebar_title": "出典 SOURCES (Space: 切替)",
        "search_placeholder": "キーワードを入力すると自動検索（/ でここへ）",
        "results_title": "検索結果 (↑↓: 選択 / Enter: 本文)",
        "detail_title": "詳細",
        "topbar_running": "API :{port} 稼働中",
        "topbar_start_failed": "サーバー起動失敗",
        "topbar_stopped": "サーバー停止",
        "topbar_sources": "出典 {enabled}/{total} 有効",
        "idle_sources_enabled": "有効ソース {n}件",
        "idle_unavailable": " / 利用不可 {n}件（理由は左ペイン）",
        "idle_hint": "  —  出典を絞るには左ペインで Space",
        "status_searching": "検索中… ",
        "status_error_prefix": "エラー: ",
        "status_sources_searched": " · 検索 {n}ソース",
        "status_cached": " · キャッシュ含む",
        "status_partial": " · 一部失敗",
        # ---- app notifications
        "notify_search_empty": "検索キーワードを入力してください",
        "notify_reloaded_data": "データを再読込しました",
        "notify_reloaded_sources": "ソースを再読込しました",
        "notify_source_unavailable": "利用できないため切り替えできません: {reason}",
        "notify_toggle_failed": "ソースを切り替えられません: {exc}",
        "notify_save_failed": "保存に失敗しました: {exc}",
        "notify_saved": "保存しました: {id}",
        "notify_edit_select": "編集する結果を選択してください（先に検索して結果を選んでください）",
        "notify_web_not_editable": "Web の検索結果は編集できません（手動メモのみ）",
        "notify_item_load_failed": "メモを読み込めません: {exc}",
        "notify_update_failed": "更新に失敗しました: {exc}",
        "notify_updated": "更新しました: {id}",
        "notify_delete_select": "削除する手動メモを結果から選択してください",
        "notify_web_not_deletable": "Web の検索結果は削除できません（手動メモのみ）",
        "notify_delete_failed": "削除に失敗しました: {exc}",
        "notify_deleted": "削除しました: {id}",
        "notify_settings_save_failed": "設定を保存できません: {exc}",
        "notify_settings_saved": "設定を保存しました",
        "notify_server_running": "サーバー稼働中: {api_base}  (MCP: {mcp_url})",
        "notify_server_failed": "サーバーの起動に失敗しました",
        "notify_server_title": "HIKARI-D",
        "notify_server_error_title": "サーバー",
        "notify_sources_load_failed": "ソース一覧を読み込めません: {exc}",
        "notify_lang_switched": "表示言語を切り替えました: {lang}",
        "lang_ja_name": "日本語",
        "lang_en_name": "English",
        # ---- detail pane
        "detail_source": "出典: ",
        "detail_url": "URL: ",
        "detail_tags": "タグ: ",
        "detail_date": "日付: ",
        "detail_retrieved": "取得: {ts}   score {score}",
        "detail_no_body": "(本文なし)",
        "detail_no_snippet": "(スニペットなし)",
        "detail_body_error": "本文を取得できませんでした: ",
        "detail_fulltext_failed": "全文を読み込めませんでした: {exc}",
        "detail_snippet_note": "スニペット表示中 — Enter で本文を取得します (read_url)",
        "detail_fetching": "本文を取得中… (read_url)",
        "detail_fetched": "本文取得: {engine} / {final_url} / {fetched_at}",
        "search_error_placeholder": "検索でエラーが発生しました:\n\n{exc}",
        "no_results_message": "「{query}」に一致する結果はありませんでした。\n\nクエリを変えるか、左の出典を増やしてください。",
        "no_results_detail": "一致する結果がありませんでした。\n\n検索ボックス（/ または Esc）でクエリを変えるか、\n左の出典を Space で増やしてみてください。",
        # ---- binding descriptions (footer)
        "binding_search": "検索",
        "binding_add": "追加",
        "binding_edit": "編集",
        "binding_delete": "削除",
        "binding_settings": "設定",
        "binding_reload": "再読込",
        "binding_restart_server": "サーバー再起動",
        "binding_help": "ヘルプ",
        "binding_save": "保存",
        "binding_toggle_language": "言語切替",
        "binding_focus_search": "検索へ",
        "binding_focus_results": "結果へ",
        "binding_close": "閉じる",
        "binding_cancel": "キャンセル",
        "binding_yes": "はい",
        "binding_no": "いいえ",
        # ---- screens
        "confirm_title": "確認",
        "confirm_delete_label": "削除する",
        "confirm_delete_message": "手動メモを削除しますか？\n\n{title}\n{id}",
        "editor_title_add": "メモを追加",
        "editor_title_edit": "メモを編集",
        "editor_label_source": "ソース (data/<名前>.json)",
        "editor_hint_existing": "既存のソース: {sources}",
        "editor_hint_new": "新規ファイル data/<名前>.json を作成します",
        "editor_label_title": "タイトル",
        "editor_ph_title": "タイトル (必須)",
        "editor_label_tags": "タグ (カンマ区切り)",
        "editor_ph_tags": "例: ai, memo",
        "editor_label_url": "URL (任意)",
        "editor_label_body": "本文 (必須)",
        "editor_save": "保存 (Ctrl+S)",
        "editor_cancel": "キャンセル (Esc)",
        "editor_err_title": "タイトルを入力してください",
        "editor_err_body": "本文を入力してください",
        "editor_err_url": "URL は http:// または https:// で始めてください",
        "editor_err_reserved": "「{stem}」は Web プロバイダのIDです。別のソース名を使ってください",
        "settings_title": "設定",
        "settings_section_server": "サーバー",
        "settings_label_host": "ホスト (listen アドレス)",
        "settings_label_port": "ポート (REST API と MCP HTTP で共用 / 1-65535)",
        "settings_autostart": "TUI 起動時にサーバーも起動する",
        "settings_hint_rest": "REST は /api/... 、MCP は /mcp で待ち受けます（パスは config.json の server.api_prefix / server.mcp_path で変更）。",
        "settings_section_search": "検索",
        "settings_section_display": "表示",
        "settings_label_limit": "既定の最大件数 (1-50)",
        "settings_label_ttl": "Web 検索キャッシュ TTL 秒 (0 で無効)",
        "settings_label_reader": "本文取得エンジン (read_url / /api/fetch)",
        "settings_reader_auto": "auto — ローカル抽出、失敗・短い場合は Jina Reader",
        "settings_reader_local": "local — ローカル抽出のみ",
        "settings_reader_jina": "jina — Jina Reader のみ",
        "settings_label_language": "表示言語",
        "settings_lang_auto": "自動（OS の言語）",
        "label_port": "ポート",
        "label_limit": "既定の最大件数",
        "label_ttl": "キャッシュ TTL",
        "settings_section_providers": "Web プロバイダ",
        "settings_hint_keys": "APIキーは config.json に保存されます（環境変数 HIKARI_BRAVE_API_KEY / HIKARI_TAVILY_API_KEY が優先）。キーを入力すると有効チェックが自動で入ります。",
        "settings_brave_enabled": "Brave Search を有効にする",
        "settings_brave_key": "Brave APIキー",
        "settings_ph_brave_key": "環境変数 HIKARI_BRAVE_API_KEY でも可",
        "settings_tavily_enabled": "Tavily を有効にする",
        "settings_tavily_key": "Tavily APIキー",
        "settings_ph_tavily_key": "環境変数 HIKARI_TAVILY_API_KEY でも可",
        "settings_searxng_enabled": "SearXNG を有効にする",
        "settings_searxng_url": "SearXNG base_url (JSON API が有効なインスタンス)",
        "settings_hint_source_toggle": "※ ソースの検索 ON/OFF はメイン画面の左ペイン（Space）でも切り替えられます。",
        "settings_err_host": "ホストを正しく入力してください (例: 127.0.0.1)",
        "settings_err_int": "{label} は整数で入力してください",
        "settings_err_range": "{label} は {low}〜{high} の範囲で入力してください",
        "settings_err_brave": "Brave Search を有効にするには APIキーを入力するか、環境変数 HIKARI_BRAVE_API_KEY を設定してください",
        "settings_err_tavily": "Tavily を有効にするには APIキーを入力するか、環境変数 HIKARI_TAVILY_API_KEY を設定してください",
        "settings_err_searxng_url": "SearXNG を有効にするには base_url を入力するか、環境変数 HIKARI_SEARXNG_URL を設定してください",
        "settings_err_searxng_scheme": "SearXNG の base_url は http:// または https:// で始めてください",
        "help_title": "ヘルプ",
        "help_close": "閉じる (Esc)",
        # ---- core
        "err_unknown_source": "ソースが見つかりません: {source_id}",
        "err_empty_query": "検索クエリが空です",
        "err_limit": "limit は 1 以上にしてください",
        "err_unknown_sources": "存在しないソース: {list}",
        "err_unavailable_sources": "利用できないソース: {list}",
        "err_available": "利用可能: {ids}",
        "err_no_sources": "検索対象のソースがありません。TUIでソースを有効にするか、sources を指定してください。",
        "err_timeout": "タイムアウトしました ({timeout_sec:g}秒)",
        "err_comm": "通信エラー: {exc}",
        "err_unexpected": "予期しないエラー: {exc}",
        "err_max_chars": "max_chars は 200〜50000 の範囲で指定してください",
        "err_provider_stem": "'{stem}' は Web プロバイダのIDです。手動ソース名には別の名前を使ってください",
        "err_web_source": "'{raw}' は Web ソースです。手動データは manual:<名前> を指定してください",
        # ---- config
        "err_config_top_level": "config.json のトップレベルは JSON オブジェクトである必要があります",
        "err_config_invalid": "config.json の内容が不正です: {exc}",
        "err_config_unreadable": "config.json を読み込めません: {exc}",
        # ---- store
        "err_bad_stem": "ソース名が不正です",
        "err_stem_long": "ソース名が長すぎます (50文字以内)",
        "err_stem_chars": "ソース名に使えない文字が含まれています (\\ / : * ? \" < > | は不可)",
        "err_stem_control": "ソース名に制御文字は使えません",
        "err_item_not_object": "items[{index}] がオブジェクトではありません",
        "err_item_no_content": "items[{index}] に content がありません",
        "err_no_items_array": "items 配列がありません",
        "err_json_shape": "JSON は配列またはオブジェクトである必要があります",
        "err_json_syntax": "JSON構文エラー: {msg} (行 {lineno})",
        "err_file_unreadable": "ファイルを読めません: {exc}",
        "err_source_not_found": "手動ソースが見つかりません: {source_id}",
        "err_empty_item_id": "アイテムIDが空です",
        "err_ambiguous_id": "アイテムID '{key}' は複数あります。'manual:<ソース>:<ID>' の形式で指定してください",
        "err_item_not_found": "アイテムが見つかりません: {key}",
        "err_title_required": "title は必須です",
        "err_content_required": "content は必須です",
        "err_file_edit_blocked": "{stem}.json を編集できません: {error}",
        "err_source_file_error": "{stem}.json: {error}",
        "err_title_empty": "title は空にできません",
        "err_content_empty": "content は空にできません",
        # ---- web
        "err_url_empty": "URL が空です",
        "err_url_invalid": "URL が不正です: {exc}",
        "err_url_scheme": "http:// または https:// の URL のみ対応しています",
        "err_url_no_host": "URL にホスト名がありません",
        "err_local_host": "ローカルアドレスへのアクセスは許可されていません ({host})",
        "err_dns": "ホスト名を解決できません: {host}",
        "err_ip": "IP アドレスを解釈できません: {ip}",
        "err_private_ip": "ローカル/プライベートアドレスへのアクセスは許可されていません ({ip})",
        "err_content_type": "未対応の Content-Type です: {ctype}",
        "err_http_status": "HTTP {status} {reason}",
        "err_jina_error": "Jina Reader: {exc}",
        "err_fetch_failed": "取得に失敗しました: {exc}",
        "err_too_many_redirects": "リダイレクトが多すぎます",
        "err_jina_connect": "Jina Reader への接続に失敗しました: {exc}",
        "err_jina_key": "Jina Reader の API キーが無効です (HTTP 401)",
        "err_jina_rate": "Jina Reader にレート制限されました (HTTP 429)",
        "err_jina_status": "Jina Reader が HTTP {code} を返しました",
        "err_empty_body": "空の本文が返されました",
        "err_no_body": "本文を取得できませんでした",
        "err_no_body_both": "本文を取得できませんでした (local: {local}; jina: {jina})",
        # ---- server manager
        "err_bind": "{host}:{port} をバインドできません: {detail}",
        "err_build_server": "サーバーを構築できません: {exc}",
        "err_uvicorn": "uvicorn を設定できません: {exc}",
        "err_start_failed": "サーバーの起動に失敗しました。ログを確認してください: {log}",
        "err_server_exited": "サーバーが終了しました (exit={code})。ログ: {log}",
        "err_server_crashed": "サーバーが異常終了しました: {exc}。ログ: {log}",
        "err_stop_timeout": "サーバーの停止がタイムアウトしました",
        # ---- providers
        "wp_desc": "{lang}.wikipedia.org の記事検索（APIキー不要）",
        "wp_name_ja": "Wikipedia (日本語)",
        "wp_connect": "Wikipedia への接続に失敗しました: {exc}",
        "wp_rate": "Wikipedia にレート制限されました (HTTP 429)。少し待って再試行してください",
        "wp_status": "Wikipedia が HTTP {code} を返しました",
        "wp_not_json": "Wikipedia の応答が JSON ではありません",
        "wp_api_error": "Wikipedia API エラー: {err}",
        "brave_desc": "Brave Search API の Web 検索（APIキーが必要）",
        "brave_avail": "APIキー未設定 (providers.brave.api_key か環境変数 HIKARI_BRAVE_API_KEY)",
        "brave_no_key": "Brave APIキーが設定されていません",
        "brave_connect": "Brave Search への接続に失敗しました: {exc}",
        "brave_auth": "Brave APIキーが無効、または権限がありません (HTTP {code})",
        "brave_rate": "Brave Search のレート制限またはクォータ超過です (HTTP 429)",
        "brave_status": "Brave Search が HTTP {code} を返しました",
        "brave_not_json": "Brave Search の応答が JSON ではありません",
        "tavily_desc": "Tavily Search API（LLM/エージェント向け Web 検索、APIキーが必要）",
        "tavily_avail": "APIキー未設定 (providers.tavily.api_key か環境変数 HIKARI_TAVILY_API_KEY)",
        "tavily_no_key": "Tavily APIキーが設定されていません",
        "tavily_connect": "Tavily への接続に失敗しました: {exc}",
        "tavily_auth": "Tavily APIキーが無効です (HTTP 401)",
        "tavily_rate": "Tavily のレート制限です (HTTP 429)",
        "tavily_limit": "Tavily の利用上限に達しました (HTTP {code})",
        "tavily_status": "Tavily が HTTP {code} を返しました{detail}",
        "tavily_not_json": "Tavily の応答が JSON ではありません",
        "searx_desc": "SearXNG インスタンスの検索 API（base_url が必要。settings.yml で json 形式の有効化が必要）",
        "searx_avail_unset": "base_url 未設定 (providers.searxng.base_url か環境変数 HIKARI_SEARXNG_URL)",
        "searx_avail_scheme": "base_url は http:// または https:// で始まる必要があります",
        "searx_no_url": "SearXNG の base_url が設定されていません",
        "searx_connect": "SearXNG への接続に失敗しました: {exc}",
        "searx_json_403": "SearXNG が JSON 形式を拒否しました (HTTP 403)。インスタンスの settings.yml の search.formats に json を追加してください",
        "searx_rate": "SearXNG にレート制限されました (HTTP 429)",
        "searx_status": "SearXNG が HTTP {code} を返しました",
        "searx_not_json": "SearXNG の応答が JSON ではありません",
        "news_desc": "Google News RSS のニュース検索（APIキー不要）",
        "news_connect": "Google News への接続に失敗しました: {exc}",
        "news_rate": "Google News にレート制限されました (HTTP 429)",
        "news_status": "Google News が HTTP {code} を返しました",
        "news_parse": "Google News の RSS を解析できませんでした",
        # ---- long-form help
        "help_markup": (
            "[bold]操作[/bold]\n"
            "  [bold]/[/bold] または [bold]Esc[/bold]      検索ボックスへ移動\n"
            "  ライブ検索             検索ボックスへの入力が止まると約0.4秒後に自動検索（Enter ですぐ検索）\n"
            "  [bold]Enter[/bold]                検索を実行（検索ボックス） / 結果の本文を表示（結果リスト）\n"
            "  [bold]Tab[/bold] / [bold]Shift+Tab[/bold]    検索ボックス → 結果 → 出典 の順にペイン移動\n"
            "  [bold]↑[/bold] / [bold]↓[/bold]              結果・出典を移動（検索ボックスで ↓ を押すと結果へ）\n"
            "  [bold]Space[/bold] / [bold]Enter[/bold]        出典の有効・無効を切り替える（出典リスト上）\n"
            "  [bold]a[/bold] / [bold]Ctrl+N[/bold]            手動メモを追加（モーダルで Ctrl+S 保存 / Esc キャンセル）\n"
            "  [bold]e[/bold]                    選択中の手動メモを編集（Web の結果は編集できません）\n"
            "  [bold]d[/bold]                    選択中の手動メモを削除（確認あり）\n"
            "  [bold]l[/bold]                    表示言語を切り替える（日本語 ↔ English）\n"
            "  [bold]s[/bold] / [bold]F2[/bold]               設定（ホスト・ポート・既定件数・キャッシュ・Reader・言語・APIキー）\n"
            "  [bold]r[/bold]                    データとソースを再読込（外部で編集した data/*.json も反映）\n"
            "  [bold]Ctrl+R[/bold]               サーバーを再起動\n"
            "  [bold]F1[/bold]                   このヘルプ\n"
            "  [bold]Ctrl+Q[/bold]               終了\n"
            "\n"
            "[bold]出典（ソース）の絞り込み[/bold]\n"
            "  左ペインの \\[x] が有効、\\[ ] が無効です。無効にしたソースは検索対象から外れます。\n"
            "  [bold]\\[!][/bold] は利用不可（APIキー未設定・JSON構文エラーなど）で、理由が横に表示されます。\n"
            "  切り替えは即座に config.json に保存されます。\n"
            "\n"
            "[bold]検索結果[/bold]\n"
            "  スニペットに加えて、出典ID・URL・タグ・取得時刻・スコアを右ペインに表示します。\n"
            "  Enter を押すと、手動メモは全文、Web の結果は read_url で本文を取得して表示します。\n"
            "  Web の結果は TUI からは保存できません。\n"
            "\n"
            "[bold]エージェントへの渡し方[/bold]\n"
            "  REST API : {api}\n"
            "  Swagger  : {docs}\n"
            "  MCP HTTP : {mcp}\n"
            "  MCP stdio: {stdio}\n"
            "  SKILL.md : hikari skill（表示） / hikari skill --install <dir>（書き出し）\n"
            '  例: curl "{api}/search?q=キーワード&sources=manual:notes,wikipedia-ja"\n'
        ),
        "initial_detail": (
            "HIKARI-D 情報ハブ\n"
            "\n"
            "・上の検索ボックスに文字を打つと自動で検索します（Enter ですぐ検索）\n"
            "・左の「出典」で Space を押すと、検索対象のソースを ON / OFF\n"
            "・結果を ↑↓ で選ぶと右にプレビュー、Enter で本文表示（Web は本文を取得）\n"
            "・a: メモ追加 / e: 編集 / d: 削除 / s: 設定 / l: 言語切替 / F1: ヘルプ / Ctrl+Q: 終了\n"
        ),
        "initial_placeholder": (
            "ここに検索結果が表示されます。\n"
            "\n"
            "検索ボックスに文字を打つと自動で検索します（ライブ検索・約0.4秒デバウンス）。\n"
            "左の出典（Space で切替）で検索対象を絞れます。\n"
            "\n"
            "a: メモ追加    l: 言語切替    s: 設定    F1: ヘルプ\n"
        ),
    },
    "en": {
        # ---- shared / widgets
        "kind_manual": "Manual",
        "kind_web": "Web",
        "count_items": "{n} items",
        "unavailable": "Unavailable",
        "disabled": "Disabled",
        # ---- app chrome
        "app_subtitle": "Knowledge Hub",
        "sidebar_title": "SOURCES (Space: toggle)",
        "search_placeholder": "Type to search automatically (/ to focus)",
        "results_title": "Results (↑↓: select / Enter: body)",
        "detail_title": "Detail",
        "topbar_running": "API :{port} running",
        "topbar_start_failed": "Server failed to start",
        "topbar_stopped": "Server stopped",
        "topbar_sources": "Sources {enabled}/{total} enabled",
        "idle_sources_enabled": "{n} sources enabled",
        "idle_unavailable": " / {n} unavailable (see the left pane)",
        "idle_hint": "  —  Press Space in the left pane to filter sources",
        "status_searching": "Searching… ",
        "status_error_prefix": "Error: ",
        "status_sources_searched": " · searched {n} sources",
        "status_cached": " · includes cached",
        "status_partial": " · some failed",
        # ---- app notifications
        "notify_search_empty": "Please enter a search keyword",
        "notify_reloaded_data": "Data reloaded",
        "notify_reloaded_sources": "Sources reloaded",
        "notify_source_unavailable": "Cannot toggle: source is unavailable: {reason}",
        "notify_toggle_failed": "Could not toggle the source: {exc}",
        "notify_save_failed": "Save failed: {exc}",
        "notify_saved": "Saved: {id}",
        "notify_edit_select": "Select a result to edit (search first, then pick a result)",
        "notify_web_not_editable": "Web results cannot be edited (manual notes only)",
        "notify_item_load_failed": "Could not load the note: {exc}",
        "notify_update_failed": "Update failed: {exc}",
        "notify_updated": "Updated: {id}",
        "notify_delete_select": "Select a manual note in the results to delete",
        "notify_web_not_deletable": "Web results cannot be deleted (manual notes only)",
        "notify_delete_failed": "Delete failed: {exc}",
        "notify_deleted": "Deleted: {id}",
        "notify_settings_save_failed": "Could not save settings: {exc}",
        "notify_settings_saved": "Settings saved",
        "notify_server_running": "Server running: {api_base}  (MCP: {mcp_url})",
        "notify_server_failed": "Server failed to start",
        "notify_server_title": "HIKARI-D",
        "notify_server_error_title": "Server",
        "notify_sources_load_failed": "Could not load the source list: {exc}",
        "notify_lang_switched": "Language switched: {lang}",
        "lang_ja_name": "Japanese",
        "lang_en_name": "English",
        # ---- detail pane
        "detail_source": "Source: ",
        "detail_url": "URL: ",
        "detail_tags": "Tags: ",
        "detail_date": "Date: ",
        "detail_retrieved": "Retrieved: {ts}   score {score}",
        "detail_no_body": "(no body)",
        "detail_no_snippet": "(no snippet)",
        "detail_body_error": "Could not fetch the body: ",
        "detail_fulltext_failed": "Could not load the full text: {exc}",
        "detail_snippet_note": "Showing snippet — press Enter to fetch the body (read_url)",
        "detail_fetching": "Fetching body… (read_url)",
        "detail_fetched": "Body fetched: {engine} / {final_url} / {fetched_at}",
        "search_error_placeholder": "Search failed:\n\n{exc}",
        "no_results_message": "No results matched “{query}”.\n\nTry a different query or enable more sources on the left.",
        "no_results_detail": "No matching results.\n\nChange the query in the search box (/ or Esc),\nor press Space on the sources at the left to enable more.\n",
        # ---- binding descriptions (footer)
        "binding_search": "Search",
        "binding_add": "Add",
        "binding_edit": "Edit",
        "binding_delete": "Delete",
        "binding_settings": "Settings",
        "binding_reload": "Reload",
        "binding_restart_server": "Restart server",
        "binding_help": "Help",
        "binding_save": "Save",
        "binding_toggle_language": "Language",
        "binding_focus_search": "To search",
        "binding_focus_results": "To results",
        "binding_close": "Close",
        "binding_cancel": "Cancel",
        "binding_yes": "Yes",
        "binding_no": "No",
        # ---- screens
        "confirm_title": "Confirm",
        "confirm_delete_label": "Delete",
        "confirm_delete_message": "Delete this manual note?\n\n{title}\n{id}",
        "editor_title_add": "Add note",
        "editor_title_edit": "Edit note",
        "editor_label_source": "Source (data/<name>.json)",
        "editor_hint_existing": "Existing sources: {sources}",
        "editor_hint_new": "Creates a new file data/<name>.json",
        "editor_label_title": "Title",
        "editor_ph_title": "Title (required)",
        "editor_label_tags": "Tags (comma separated)",
        "editor_ph_tags": "e.g. ai, memo",
        "editor_label_url": "URL (optional)",
        "editor_label_body": "Body (required)",
        "editor_save": "Save (Ctrl+S)",
        "editor_cancel": "Cancel (Esc)",
        "editor_err_title": "Please enter a title",
        "editor_err_body": "Please enter a body",
        "editor_err_url": "URL must start with http:// or https://",
        "editor_err_reserved": "“{stem}” is a web provider ID. Please use a different source name",
        "settings_title": "Settings",
        "settings_section_server": "Server",
        "settings_label_host": "Host (listen address)",
        "settings_label_port": "Port (shared by REST API and MCP HTTP / 1-65535)",
        "settings_autostart": "Start the server when the TUI starts",
        "settings_hint_rest": "REST is served at /api/... and MCP at /mcp (change the paths via server.api_prefix / server.mcp_path in config.json).",
        "settings_section_search": "Search",
        "settings_section_display": "Display",
        "settings_label_limit": "Default max results (1-50)",
        "settings_label_ttl": "Web search cache TTL in seconds (0 to disable)",
        "settings_label_reader": "Body fetch engine (read_url / /api/fetch)",
        "settings_reader_auto": "auto — local extraction; Jina Reader on failure or short pages",
        "settings_reader_local": "local — local extraction only",
        "settings_reader_jina": "jina — Jina Reader only",
        "settings_label_language": "Language",
        "settings_lang_auto": "Auto (system language)",
        "label_port": "Port",
        "label_limit": "Default max results",
        "label_ttl": "Cache TTL",
        "settings_section_providers": "Web providers",
        "settings_hint_keys": "API keys are stored in config.json (env vars HIKARI_BRAVE_API_KEY / HIKARI_TAVILY_API_KEY take priority). Entering a key checks the enable box automatically.",
        "settings_brave_enabled": "Enable Brave Search",
        "settings_brave_key": "Brave API key",
        "settings_ph_brave_key": "or set env var HIKARI_BRAVE_API_KEY",
        "settings_tavily_enabled": "Enable Tavily",
        "settings_tavily_key": "Tavily API key",
        "settings_ph_tavily_key": "or set env var HIKARI_TAVILY_API_KEY",
        "settings_searxng_enabled": "Enable SearXNG",
        "settings_searxng_url": "SearXNG base_url (an instance with the JSON API enabled)",
        "settings_hint_source_toggle": "※ Source ON/OFF can also be toggled in the left pane of the main screen (Space).",
        "settings_err_host": "Please enter a valid host (e.g. 127.0.0.1)",
        "settings_err_int": "{label} must be an integer",
        "settings_err_range": "{label} must be between {low} and {high}",
        "settings_err_brave": "To enable Brave Search, enter an API key or set the env var HIKARI_BRAVE_API_KEY",
        "settings_err_tavily": "To enable Tavily, enter an API key or set the env var HIKARI_TAVILY_API_KEY",
        "settings_err_searxng_url": "To enable SearXNG, enter a base_url or set the env var HIKARI_SEARXNG_URL",
        "settings_err_searxng_scheme": "SearXNG base_url must start with http:// or https://",
        "help_title": "Help",
        "help_close": "Close (Esc)",
        # ---- core
        "err_unknown_source": "Source not found: {source_id}",
        "err_empty_query": "Search query is empty",
        "err_limit": "limit must be at least 1",
        "err_unknown_sources": "Unknown sources: {list}",
        "err_unavailable_sources": "Unavailable sources: {list}",
        "err_available": "Available: {ids}",
        "err_no_sources": "No searchable sources. Enable a source in the TUI or pass sources.",
        "err_timeout": "Timed out ({timeout_sec:g}s)",
        "err_comm": "Connection error: {exc}",
        "err_unexpected": "Unexpected error: {exc}",
        "err_max_chars": "max_chars must be between 200 and 50000",
        "err_provider_stem": "'{stem}' is a web provider ID. Please use a different name for manual sources",
        "err_web_source": "'{raw}' is a web source. Use manual:<name> for manual data",
        # ---- config
        "err_config_top_level": "config.json must contain a top-level JSON object",
        "err_config_invalid": "config.json is invalid: {exc}",
        "err_config_unreadable": "Could not read config.json: {exc}",
        # ---- store
        "err_bad_stem": "Invalid source name",
        "err_stem_long": "Source name is too long (50 characters max)",
        "err_stem_chars": "Source name contains unusable characters (\\ / : * ? \" < > | are not allowed)",
        "err_stem_control": "Source name cannot contain control characters",
        "err_item_not_object": "items[{index}] is not an object",
        "err_item_no_content": "items[{index}] has no content",
        "err_no_items_array": "No items array",
        "err_json_shape": "JSON must be an array or an object",
        "err_json_syntax": "JSON syntax error: {msg} (line {lineno})",
        "err_file_unreadable": "Could not read the file: {exc}",
        "err_source_not_found": "Manual source not found: {source_id}",
        "err_empty_item_id": "Item ID is empty",
        "err_ambiguous_id": "Item ID '{key}' is ambiguous. Use the format 'manual:<source>:<ID>'",
        "err_item_not_found": "Item not found: {key}",
        "err_title_required": "title is required",
        "err_content_required": "content is required",
        "err_file_edit_blocked": "Cannot edit {stem}.json: {error}",
        "err_source_file_error": "{stem}.json: {error}",
        "err_title_empty": "title cannot be empty",
        "err_content_empty": "content cannot be empty",
        # ---- web
        "err_url_empty": "URL is empty",
        "err_url_invalid": "Invalid URL: {exc}",
        "err_url_scheme": "Only http:// or https:// URLs are supported",
        "err_url_no_host": "URL has no hostname",
        "err_local_host": "Access to local addresses is not allowed ({host})",
        "err_dns": "Cannot resolve hostname: {host}",
        "err_ip": "Cannot parse IP address: {ip}",
        "err_private_ip": "Access to local/private addresses is not allowed ({ip})",
        "err_content_type": "Unsupported Content-Type: {ctype}",
        "err_http_status": "HTTP {status} {reason}",
        "err_jina_error": "Jina Reader: {exc}",
        "err_fetch_failed": "Fetch failed: {exc}",
        "err_too_many_redirects": "Too many redirects",
        "err_jina_connect": "Failed to connect to Jina Reader: {exc}",
        "err_jina_key": "Jina Reader API key is invalid (HTTP 401)",
        "err_jina_rate": "Jina Reader rate limited (HTTP 429)",
        "err_jina_status": "Jina Reader returned HTTP {code}",
        "err_empty_body": "Empty body returned",
        "err_no_body": "Could not fetch the body",
        "err_no_body_both": "Could not fetch the body (local: {local}; jina: {jina})",
        # ---- server manager
        "err_bind": "Cannot bind {host}:{port}: {detail}",
        "err_build_server": "Could not build the server: {exc}",
        "err_uvicorn": "Could not configure uvicorn: {exc}",
        "err_start_failed": "Server failed to start. Check the log: {log}",
        "err_server_exited": "Server exited (exit={code}). Log: {log}",
        "err_server_crashed": "Server crashed: {exc}. Log: {log}",
        "err_stop_timeout": "Server stop timed out",
        # ---- providers
        "wp_desc": "Article search on {lang}.wikipedia.org (no API key needed)",
        "wp_name_ja": "Wikipedia (Japanese)",
        "wp_connect": "Failed to connect to Wikipedia: {exc}",
        "wp_rate": "Wikipedia rate limited (HTTP 429). Please wait a moment and retry",
        "wp_status": "Wikipedia returned HTTP {code}",
        "wp_not_json": "Wikipedia response is not JSON",
        "wp_api_error": "Wikipedia API error: {err}",
        "brave_desc": "Web search via the Brave Search API (API key required)",
        "brave_avail": "API key not set (providers.brave.api_key or env var HIKARI_BRAVE_API_KEY)",
        "brave_no_key": "Brave API key is not set",
        "brave_connect": "Failed to connect to Brave Search: {exc}",
        "brave_auth": "Brave API key is invalid or lacks permission (HTTP {code})",
        "brave_rate": "Brave Search rate limit or quota exceeded (HTTP 429)",
        "brave_status": "Brave Search returned HTTP {code}",
        "brave_not_json": "Brave Search response is not JSON",
        "tavily_desc": "Tavily Search API (web search for LLMs/agents, API key required)",
        "tavily_avail": "API key not set (providers.tavily.api_key or env var HIKARI_TAVILY_API_KEY)",
        "tavily_no_key": "Tavily API key is not set",
        "tavily_connect": "Failed to connect to Tavily: {exc}",
        "tavily_auth": "Tavily API key is invalid (HTTP 401)",
        "tavily_rate": "Tavily rate limited (HTTP 429)",
        "tavily_limit": "Tavily usage limit reached (HTTP {code})",
        "tavily_status": "Tavily returned HTTP {code}{detail}",
        "tavily_not_json": "Tavily response is not JSON",
        "searx_desc": "SearXNG instance search API (base_url required; json format must be enabled in settings.yml)",
        "searx_avail_unset": "base_url not set (providers.searxng.base_url or env var HIKARI_SEARXNG_URL)",
        "searx_avail_scheme": "base_url must start with http:// or https://",
        "searx_no_url": "SearXNG base_url is not set",
        "searx_connect": "Failed to connect to SearXNG: {exc}",
        "searx_json_403": "SearXNG rejected JSON format (HTTP 403). Add json to search.formats in the instance's settings.yml",
        "searx_rate": "SearXNG rate limited (HTTP 429)",
        "searx_status": "SearXNG returned HTTP {code}",
        "searx_not_json": "SearXNG response is not JSON",
        "news_desc": "News search via Google News RSS (no API key needed)",
        "news_connect": "Failed to connect to Google News: {exc}",
        "news_rate": "Google News rate limited (HTTP 429)",
        "news_status": "Google News returned HTTP {code}",
        "news_parse": "Could not parse the Google News RSS",
        # ---- long-form help
        "help_markup": (
            "[bold]Controls[/bold]\n"
            "  [bold]/[/bold] or [bold]Esc[/bold]        Focus the search box\n"
            "  Live search            Auto-search ~0.4s after typing stops (Enter searches immediately)\n"
            "  [bold]Enter[/bold]                Run search (search box) / show body (results list)\n"
            "  [bold]Tab[/bold] / [bold]Shift+Tab[/bold]    Move panes: search → results → sources\n"
            "  [bold]↑[/bold] / [bold]↓[/bold]              Move through results / sources (↓ from the search box goes to results)\n"
            "  [bold]Space[/bold] / [bold]Enter[/bold]        Toggle a source on/off (on the sources list)\n"
            "  [bold]a[/bold] / [bold]Ctrl+N[/bold]            Add a manual note (modal: Ctrl+S save / Esc cancel)\n"
            "  [bold]e[/bold]                    Edit the selected manual note (web results are not editable)\n"
            "  [bold]d[/bold]                    Delete the selected manual note (with confirmation)\n"
            "  [bold]l[/bold]                    Switch the display language (日本語 ↔ English)\n"
            "  [bold]s[/bold] / [bold]F2[/bold]               Settings (host, port, defaults, cache, reader, language, API keys)\n"
            "  [bold]r[/bold]                    Reload data and sources (also picks up external edits to data/*.json)\n"
            "  [bold]Ctrl+R[/bold]               Restart the server\n"
            "  [bold]F1[/bold]                   This help\n"
            "  [bold]Ctrl+Q[/bold]               Quit\n"
            "\n"
            "[bold]Filtering sources[/bold]\n"
            "  In the left pane, [x] is enabled and [ ] is disabled. Disabled sources are excluded from search.\n"
            "  [bold][!][/bold] means unavailable (missing API key, JSON syntax error, …) with the reason shown inline.\n"
            "  Toggling is saved to config.json immediately.\n"
            "\n"
            "[bold]Results[/bold]\n"
            "  Besides the snippet, the right pane shows source ID, URL, tags, retrieval time and score.\n"
            "  Enter shows the full text for manual notes and fetches the body via read_url for web results.\n"
            "  Web results cannot be saved from the TUI.\n"
            "\n"
            "[bold]Handing off to agents[/bold]\n"
            "  REST API : {api}\n"
            "  Swagger  : {docs}\n"
            "  MCP HTTP : {mcp}\n"
            "  MCP stdio: {stdio}\n"
            "  SKILL.md : hikari skill (show) / hikari skill --install <dir> (export)\n"
            '  Example: curl "{api}/search?q=keyword&sources=manual:notes,wikipedia-ja"\n'
        ),
        "initial_detail": (
            "HIKARI-D Knowledge Hub\n"
            "\n"
            "・Type in the search box at the top to search automatically (Enter searches immediately)\n"
            "・Press Space on the sources at the left to toggle them ON / OFF\n"
            "・Select a result with ↑↓ to preview at the right; Enter shows the body (Web fetches the body)\n"
            "・a: add note / e: edit / d: delete / s: settings / l: language / F1: help / Ctrl+Q: quit\n"
        ),
        "initial_placeholder": (
            "Search results will appear here.\n"
            "\n"
            "Type in the search box to search automatically (live search, ~0.4s debounce).\n"
            "Filter sources in the left pane (toggle with Space).\n"
            "\n"
            "a: add note    l: language    s: settings    F1: help\n"
        ),
    },
}