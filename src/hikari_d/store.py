"""Manual data store: one JSON file in ``data/*.json`` == one filterable source."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import i18n
from .models import ManualItem
from .util import (
    atomic_write_json,
    make_snippet,
    normalize_tags,
    relevance,
    short_hash,
    slugify,
    utc_now_iso,
)

_BAD_STEM_CHARS = set('\\/:*?"<>|')


class ItemNotFoundError(LookupError):
    """Raised when a manual item id cannot be resolved."""


class SourceNotFoundError(LookupError):
    """Raised when a manual source (file) does not exist."""


class _Unset:
    def __repr__(self) -> str:  # pragma: no cover
        return "UNSET"


UNSET = _Unset()


def validate_source_stem(value: str) -> str:
    """Accept ``notes`` / ``manual:notes`` / ``notes.json`` and return a safe file stem."""
    stem = str(value or "").strip()
    stem = stem.removeprefix("manual:")
    if stem.lower().endswith(".json"):
        stem = stem[: -len(".json")]
    stem = stem.strip()
    if not stem or stem in (".", "..") or stem.startswith("."):
        raise ValueError(i18n.t("err_bad_stem"))
    if len(stem) > 50:
        raise ValueError(i18n.t("err_stem_long"))
    if stem != stem.strip() or any(ch in _BAD_STEM_CHARS for ch in stem):
        raise ValueError(i18n.t("err_stem_chars"))
    if any(ord(ch) < 32 for ch in stem):
        raise ValueError(i18n.t("err_stem_control"))
    return stem


def normalize_source_id(value: str) -> str:
    return f"manual:{validate_source_stem(value)}"


@dataclass
class ManualRecord:
    stem: str
    local_id: str
    title: str
    content: str
    tags: list[str]
    url: str | None
    updated_at: str | None
    raw: dict[str, Any] = field(repr=False, default_factory=dict)

    @property
    def source_id(self) -> str:
        return f"manual:{self.stem}"

    @property
    def id(self) -> str:
        return f"manual:{self.stem}:{self.local_id}"

    def to_public(self) -> ManualItem:
        return ManualItem(
            id=self.id,
            source=self.source_id,
            title=self.title,
            content=self.content,
            tags=list(self.tags),
            url=self.url,
            updated_at=self.updated_at,
        )


@dataclass
class ManualFile:
    stem: str
    path: Path
    name: str
    description: str
    items: list[ManualRecord] = field(default_factory=list)
    original: dict[str, Any] | None = None
    error: str | None = None

    @property
    def source_id(self) -> str:
        return f"manual:{self.stem}"


def _auto_id(title: str, used: set[str]) -> str:
    base = slugify(title) or f"item-{short_hash(title, 6)}"
    candidate = base
    n = 2
    while candidate in used:
        candidate = f"{base}-{n}"
        n += 1
    return candidate


def _norm_item(
    raw_item: Any, index: int, used_ids: set[str]
) -> ManualRecord:
    if not isinstance(raw_item, dict):
        raise ValueError(i18n.t("err_item_not_object", index=index))
    content = ""
    for key in ("content", "body", "text"):
        value = raw_item.get(key)
        if isinstance(value, str) and value.strip():
            content = value.strip()
            break
    if not content:
        raise ValueError(i18n.t("err_item_no_content", index=index))

    title_raw = raw_item.get("title") or raw_item.get("name")
    if isinstance(title_raw, str) and title_raw.strip():
        title = title_raw.strip()
    else:
        title = content.splitlines()[0].strip()[:60]

    local_id = str(raw_item.get("id") or "").strip().replace(":", "-")
    if not local_id:
        local_id = _auto_id(title, used_ids)
    base_id = local_id
    n = 2
    while local_id in used_ids:
        local_id = f"{base_id}-{n}"
        n += 1
    used_ids.add(local_id)

    tags = normalize_tags(raw_item.get("tags"))
    url_raw = raw_item.get("url")
    url = url_raw.strip() if isinstance(url_raw, str) and url_raw.strip() else None
    updated_raw = raw_item.get("updated_at")
    updated_at = updated_raw if isinstance(updated_raw, str) and updated_raw.strip() else None

    raw = dict(raw_item)
    raw["id"] = local_id
    raw["title"] = title
    raw["content"] = content
    if tags:
        raw["tags"] = tags
    else:
        raw.pop("tags", None)
    if url:
        raw["url"] = url
    else:
        raw.pop("url", None)

    return ManualRecord(
        stem="",  # filled by the caller
        local_id=local_id,
        title=title,
        content=content,
        tags=tags,
        url=url,
        updated_at=updated_at,
        raw=raw,
    )


class ManualStore:
    """File-backed manual data. Every call re-reads ``data/*.json`` so edits are instant."""

    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)

    # ------------------------------------------------------------------ loading
    def _load_file(self, path: Path) -> ManualFile:
        stem = path.stem
        try:
            raw = json.loads(path.read_text(encoding="utf-8-sig"))
        except json.JSONDecodeError as exc:
            return ManualFile(stem, path, stem, "", error=i18n.t("err_json_syntax", msg=exc.msg, lineno=exc.lineno))
        except OSError as exc:
            return ManualFile(stem, path, stem, "", error=i18n.t("err_file_unreadable", exc=exc))

        original: dict[str, Any] | None
        if isinstance(raw, list):
            original = None
            items_raw = raw
            name, description = stem, ""
        elif isinstance(raw, dict):
            original = dict(raw)
            if isinstance(raw.get("items"), list):
                items_raw = raw["items"]
                name = str(raw.get("name") or raw.get("title") or stem)
                description = str(raw.get("description") or "")
            elif any(k in raw for k in ("content", "body", "text")):
                items_raw = [raw]
                name = str(raw.get("name") or stem)
                description = ""
                original = {"name": name, "description": ""}
            else:
                return ManualFile(stem, path, stem, "", original=original, error=i18n.t("err_no_items_array"))
        else:
            return ManualFile(
                stem, path, stem, "", error=i18n.t("err_json_shape")
            )

        records: list[ManualRecord] = []
        used: set[str] = set()
        try:
            for index, raw_item in enumerate(items_raw):
                record = _norm_item(raw_item, index, used)
                record.stem = stem
                records.append(record)
        except ValueError as exc:
            return ManualFile(stem, path, name, description, [], original, error=str(exc))
        return ManualFile(stem, path, name, description, records, original)

    def load_files(self) -> list[ManualFile]:
        if not self.data_dir.exists():
            return []
        paths = sorted(
            (p for p in self.data_dir.iterdir() if p.is_file() and p.suffix.lower() == ".json"),
            key=lambda p: p.name.casefold(),
        )
        return [self._load_file(p) for p in paths]

    def list_files(self) -> list[ManualFile]:
        return self.load_files()

    def get_file(self, stem_or_source: str) -> ManualFile | None:
        stem = validate_source_stem(stem_or_source)
        path = self.data_dir / f"{stem}.json"
        if not path.exists():
            return None
        return self._load_file(path)

    # ------------------------------------------------------------------ reading
    def list_items(self, source_id: str | None = None) -> list[ManualRecord]:
        files = self.load_files()
        if source_id is not None:
            wanted = normalize_source_id(source_id)
            for info in files:
                if info.source_id == wanted:
                    if info.error:
                        raise ValueError(i18n.t("err_source_file_error", stem=info.stem, error=info.error))
                    return list(info.items)
            raise SourceNotFoundError(i18n.t("err_source_not_found", source_id=wanted))
        out: list[ManualRecord] = []
        for info in files:
            if not info.error:
                out.extend(info.items)
        return out

    def _locate(self, files: list[ManualFile], item_id: str) -> tuple[ManualFile, ManualRecord]:
        key = (item_id or "").strip()
        if not key:
            raise ItemNotFoundError(i18n.t("err_empty_item_id"))
        exact: list[tuple[ManualFile, ManualRecord]] = []
        by_local: list[tuple[ManualFile, ManualRecord]] = []
        for info in files:
            if info.error:
                continue
            for record in info.items:
                if record.id == key:
                    exact.append((info, record))
                elif record.local_id == key:
                    by_local.append((info, record))
        if len(exact) == 1:
            return exact[0]
        if not exact and len(by_local) == 1:
            return by_local[0]
        if len(by_local) > 1 and not exact:
            raise ItemNotFoundError(i18n.t("err_ambiguous_id", key=key))
        raise ItemNotFoundError(i18n.t("err_item_not_found", key=key))

    def get(self, item_id: str) -> ManualRecord:
        return self._locate(self.load_files(), item_id)[1]

    def search(
        self, query: str, source_ids: set[str] | None = None
    ) -> list[tuple[ManualRecord, float]]:
        hits: list[tuple[ManualRecord, float]] = []
        for info in self.load_files():
            if info.error:
                continue
            if source_ids is not None and info.source_id not in source_ids:
                continue
            for record in info.items:
                raw_score = relevance(query, record.title, record.tags, record.content)
                if raw_score > 0:
                    hits.append((record, raw_score))
        return hits

    @staticmethod
    def snippet(record: ManualRecord, query: str, width: int = 160) -> str:
        return make_snippet(record.content, query, width=width)

    # ------------------------------------------------------------------ writing
    def _write_doc(self, path: Path, doc: dict[str, Any], records: list[ManualRecord]) -> None:
        doc = dict(doc)
        doc["items"] = [dict(r.raw) for r in records]
        atomic_write_json(path, doc)

    def _base_doc(self, info: ManualFile | None, stem: str) -> dict[str, Any]:
        if info is not None and info.original is not None:
            return dict(info.original)
        return {"name": stem, "description": ""}

    def add(
        self,
        source: str,
        title: str,
        content: str,
        tags: list[str] | str | None = None,
        url: str | None = None,
    ) -> ManualRecord:
        stem = validate_source_stem(source)
        title = (title or "").strip()
        content = (content or "").strip()
        if not title:
            raise ValueError(i18n.t("err_title_required"))
        if not content:
            raise ValueError(i18n.t("err_content_required"))
        path = self.data_dir / f"{stem}.json"
        info = self._load_file(path) if path.exists() else None
        if info is not None and info.error:
            raise ValueError(i18n.t("err_file_edit_blocked", stem=stem, error=info.error))
        records = list(info.items) if info is not None else []
        used = {r.local_id for r in records}
        now = utc_now_iso()
        raw: dict[str, Any] = {"id": _auto_id(title, used), "title": title, "content": content}
        clean_tags = normalize_tags(tags)
        if clean_tags:
            raw["tags"] = clean_tags
        clean_url = (url or "").strip()
        if clean_url:
            raw["url"] = clean_url
        raw["updated_at"] = now
        record = ManualRecord(
            stem=stem,
            local_id=raw["id"],
            title=title,
            content=content,
            tags=clean_tags,
            url=clean_url or None,
            updated_at=now,
            raw=raw,
        )
        records.append(record)
        doc = self._base_doc(info, stem)
        if info is None:
            doc = {"name": stem, "description": ""}
        self._write_doc(path, doc, records)
        return record

    def update(
        self,
        item_id: str,
        *,
        title: str | None = None,
        content: str | None = None,
        tags: list[str] | str | None = None,
        url: str | None | _Unset = UNSET,
    ) -> ManualRecord:
        files = self.load_files()
        info, record = self._locate(files, item_id)
        new_title = record.title if title is None else title.strip()
        new_content = record.content if content is None else content.strip()
        if not new_title:
            raise ValueError(i18n.t("err_title_empty"))
        if not new_content:
            raise ValueError(i18n.t("err_content_empty"))
        new_tags = list(record.tags) if tags is None else normalize_tags(tags)

        raw = dict(record.raw)
        raw["title"] = new_title
        raw["content"] = new_content
        if new_tags:
            raw["tags"] = new_tags
        else:
            raw.pop("tags", None)

        if isinstance(url, _Unset):
            new_url = record.url
        else:
            cleaned = (url or "").strip()
            new_url = cleaned or None
            if new_url:
                raw["url"] = new_url
            else:
                raw.pop("url", None)

        now = utc_now_iso()
        raw["updated_at"] = now
        updated = ManualRecord(
            stem=record.stem,
            local_id=record.local_id,
            title=new_title,
            content=new_content,
            tags=new_tags,
            url=new_url,
            updated_at=now,
            raw=raw,
        )
        records = [updated if r.local_id == record.local_id else r for r in info.items]
        self._write_doc(info.path, self._base_doc(info, info.stem), records)
        return updated

    def delete(self, item_id: str) -> ManualRecord:
        files = self.load_files()
        info, record = self._locate(files, item_id)
        remaining = [r for r in info.items if r.local_id != record.local_id]
        self._write_doc(info.path, self._base_doc(info, info.stem), remaining)
        return record
