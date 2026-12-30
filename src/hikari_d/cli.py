"""Command line interface for HIKARI-D."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .config import ConfigError, ProjectPaths
from .core import Core, UnknownSourceError
from .server.manager import check_bindable


def _ensure_stdout() -> None:
    try:
        sys.stdout.reconfigure(errors="replace")  # type: ignore[attr-defined]
    except (AttributeError, ValueError):
        pass


def _print_json(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


# ---------------------------------------------------------------------- tui / serve / mcp
def _cmd_tui(args: argparse.Namespace, core: Core) -> int:
    from .tui.app import HikariApp

    app = HikariApp(core)
    app.run()
    return 0


def _cmd_serve(args: argparse.Namespace, core: Core) -> int:
    import uvicorn

    from .server.api import create_app

    cfg = core.config.server
    host = args.host or cfg.host
    port = args.port or cfg.port
    if args.host or args.port:
        new_cfg = core.config.model_copy(deep=True)
        new_cfg.server.host = host
        new_cfg.server.port = int(port)
        core = Core(core.paths.root, config=new_cfg)
    error = check_bindable(host, port)
    if error:
        print(f"エラー: {host}:{port} をバインドできません: {error}", file=sys.stderr)
        return 1
    app = create_app(core)
    display = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    prefix = "/" + core.config.server.api_prefix.strip("/") if core.config.server.api_prefix.strip("/") else ""
    print(f"HIKARI-D {__version__} — REST: http://{display}:{port}{prefix}  MCP: http://{display}:{port}{core.config.server.mcp_path}  Docs: http://{display}:{port}/docs")
    print(f"home: {core.paths.root}  (Ctrl+C で停止)")
    try:
        uvicorn.run(app, host=host, port=port, log_level="info")
    except KeyboardInterrupt:
        pass
    return 0


def _cmd_mcp(args: argparse.Namespace, core: Core) -> int:
    from .server.mcp_server import run_stdio

    run_stdio(core)
    return 0


# ---------------------------------------------------------------------- search / sources
def _format_human(response: Any) -> str:
    lines: list[str] = []
    lines.append(
        f"{len(response.results)} 件 / {response.took_ms} ms / 検索ソース: {', '.join(response.sources) or '(なし)'}"
        + ("  [一部キャッシュ]" if response.cached else "")
    )
    for index, item in enumerate(response.results, start=1):
        badge = "手動" if item.kind == "manual" else "Web "
        lines.append(f"\n[{index}] ({badge} / {item.source} / score {item.score:.0f}) {item.title}")
        if item.url:
            lines.append(f"    URL: {item.url}")
        if item.tags:
            lines.append(f"    tags: {', '.join(item.tags)}")
        lines.append(f"    {item.snippet}")
        if item.content and item.content != item.snippet:
            lines.append("    --- content ---")
            for content_line in item.content.splitlines():
                lines.append(f"    {content_line}")
    for error in response.errors:
        lines.append(f"\n! {error.source}: {error.message}")
    return "\n".join(lines)


def _cmd_search(args: argparse.Namespace, core: Core) -> int:
    sources = [part.strip() for part in args.sources.split(",") if part.strip()] if args.sources else None
    try:
        response = asyncio.run(
            core.search(
                args.query,
                sources=sources,
                limit=args.limit,
                include_content=args.include_content,
            )
        )
    except (ValueError, UnknownSourceError) as exc:
        print(f"エラー: {exc}", file=sys.stderr)
        return 2
    if args.json:
        _print_json(response.model_dump(mode="json"))
    else:
        print(_format_human(response))
    return 0


def _cmd_sources(args: argparse.Namespace, core: Core) -> int:
    sources = core.list_sources()
    if args.json:
        _print_json({"sources": [s.model_dump(mode="json") for s in sources]})
        return 0
    print(f"ソース ({len(sources)}):")
    for info in sources:
        marker = "[*]" if info.enabled else "[ ]"
        kind = "手動" if info.kind == "manual" else "Web "
        count = f" {info.item_count}件" if info.item_count is not None else ""
        line = f"{marker} {info.id:<24} ({kind}){count}  {info.name}"
        if info.description:
            line += f" — {info.description}"
        print(line)
        if not info.available and info.reason:
            print(f"      利用不可: {info.reason}")
    return 0


# ---------------------------------------------------------------------- skill
def _cmd_skill(args: argparse.Namespace, core: Core) -> int:
    markdown = core.skill_markdown()
    if args.install:
        target_dir = Path(args.install).expanduser().resolve() / "hikari-info"
        target_dir.mkdir(parents=True, exist_ok=True)
        target = target_dir / "SKILL.md"
        target.write_text(markdown, encoding="utf-8")
        print(f"SKILL.md を書き出しました: {target}")
        print("使い方: エージェントのスキルディレクトリを指定してください（例: --install .opencode/skills / --install .claude/skills / --install ~/.claude/skills）")
        return 0
    print(markdown)
    return 0


# ---------------------------------------------------------------------- doctor
def _cmd_doctor(args: argparse.Namespace, core: Core) -> int:
    cfg = core.config
    print(f"HIKARI-D {__version__}")
    print(f"home       : {core.paths.root}")
    print(f"config     : {core.paths.config_path} ({'あり' if core.paths.config_path.exists() else 'なし — 既定値を使用'})")
    print(f"data dir   : {core.paths.data_dir}")
    print(f"server     : http://{cfg.server.host}:{cfg.server.port}  (MCP path: {cfg.server.mcp_path}, API prefix: {cfg.server.api_prefix})")
    print(f"urls       : REST {core.api_base()}  MCP {core.mcp_url()}  Docs {core.public_base_url()}/docs")
    ok = True
    sources = core.list_sources()
    manual = [s for s in sources if s.kind == "manual"]
    web = [s for s in sources if s.kind == "web"]
    print(f"\n手動ソース ({len(manual)}):")
    if not manual:
        print("  (data/*.json がありません)")
    for info in manual:
        status = "OK" if info.available else f"NG: {info.reason}"
        print(f"  [{'*' if info.enabled else ' '}] {info.id:<28} {info.item_count if info.item_count is not None else '-'}件  {status}")
        if not info.available:
            ok = False
    print(f"\nWeb プロバイダ ({len(web)}):")
    for info in web:
        status = "利用可能" if info.available else f"利用不可: {info.reason}"
        print(f"  [{'*' if info.enabled else ' '}] {info.id:<28} {info.name} — {status}")
    bind_error = check_bindable(cfg.server.host, cfg.server.port)
    print(f"\nポート {cfg.server.host}:{cfg.server.port}: {'空いています' if not bind_error else '使用中/バインド不可 (' + bind_error + ')'}")
    print(f"検索キャッシュ: {core.paths.search_cache_dir} (enabled={cfg.cache.enabled}, ttl={cfg.cache.ttl_sec}s)")
    print(f"読込設定: reader={cfg.fetch.reader}, allow_private={cfg.fetch.allow_private}, max_chars={cfg.fetch.max_chars}")
    return 0 if ok else 1


# ---------------------------------------------------------------------- parser
def _add_home_option(parser: argparse.ArgumentParser, *, suppress: bool) -> None:
    if suppress:
        parser.add_argument("--home", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    else:
        parser.add_argument(
            "--home",
            default=None,
            metavar="DIR",
            help="プロジェクトのホーム (config.json / data/ がある場所)。既定はカレントディレクトリ",
        )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hikari",
        description="HIKARI-D — 手動データ (data/*.json) とネット検索を、TUI・REST API・MCP・Skill でエージェントに渡す情報ハブ",
    )
    parser.add_argument("--version", action="version", version=f"HIKARI-D {__version__}")
    _add_home_option(parser, suppress=False)
    sub = parser.add_subparsers(dest="command", metavar="<command>")

    p_tui = sub.add_parser("tui", help="TUI を起動（既定コマンド）。設定に従い REST+MCP サーバーも同時に起動")
    _add_home_option(p_tui, suppress=True)

    p_serve = sub.add_parser("serve", help="TUI なしで REST API + MCP (Streamable HTTP) サーバーを起動")
    _add_home_option(p_serve, suppress=True)
    p_serve.add_argument("--host", default=None, help="この起動だけ listen ホストを上書き")
    p_serve.add_argument("--port", type=int, default=None, help="この起動だけポートを上書き")

    p_mcp = sub.add_parser("mcp", help="MCP サーバーを stdio で起動（MCP クライアントから子プロセスとして起動される用）")
    _add_home_option(p_mcp, suppress=True)

    p_search = sub.add_parser("search", help="コマンドラインから検索して結果を表示")
    _add_home_option(p_search, suppress=True)
    p_search.add_argument("query", help="検索クエリ")
    p_search.add_argument("--sources", default=None, help="カンマ区切りのソースID（例: manual:notes,wikipedia-ja）")
    p_search.add_argument("--limit", type=int, default=None, help="最大件数 (1-50)")
    p_search.add_argument("--include-content", action="store_true", help="手動アイテムの全文を含める")
    p_search.add_argument("--json", action="store_true", help="JSON で出力")

    p_sources = sub.add_parser("sources", help="ソース一覧を表示")
    _add_home_option(p_sources, suppress=True)
    p_sources.add_argument("--json", action="store_true", help="JSON で出力")

    p_skill = sub.add_parser("skill", help="SKILL.md を表示、または --install DIR で書き出す")
    _add_home_option(p_skill, suppress=True)
    p_skill.add_argument("--install", default=None, metavar="DIR", help="DIR/hikari-info/SKILL.md に書き出す")

    p_doctor = sub.add_parser("doctor", help="設定・データ・ポート・プロバイダの状態を確認")
    _add_home_option(p_doctor, suppress=True)
    return parser


def main(argv: list[str] | None = None) -> None:
    _ensure_stdout()
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        args.command = "tui"

    home = getattr(args, "home", None)
    paths = ProjectPaths.resolve(home)
    try:
        core = Core(paths.root)
    except ConfigError as exc:
        print(f"設定エラー: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc

    handlers = {
        "tui": _cmd_tui,
        "serve": _cmd_serve,
        "mcp": _cmd_mcp,
        "search": _cmd_search,
        "sources": _cmd_sources,
        "skill": _cmd_skill,
        "doctor": _cmd_doctor,
    }
    handler = handlers[args.command]
    try:
        code = handler(args, core)
    except KeyboardInterrupt:
        code = 130
    raise SystemExit(code if code is not None else 0)


if __name__ == "__main__":
    main()
