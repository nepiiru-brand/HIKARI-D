from __future__ import annotations

import json
from pathlib import Path

import pytest

from hikari_d.store import (
    ItemNotFoundError,
    ManualStore,
    SourceNotFoundError,
    normalize_source_id,
    validate_source_stem,
)


def _data(tmp_path: Path) -> Path:
    data = tmp_path / "data"
    data.mkdir(parents=True, exist_ok=True)
    return data


def test_loads_object_array_and_single_object_formats(tmp_path: Path) -> None:
    data = _data(tmp_path)
    (data / "a.json").write_text(
        json.dumps(
            {
                "name": "Alpha",
                "description": "desc",
                "items": [
                    {
                        "id": "one",
                        "title": "One",
                        "content": "First content",
                        "tags": ["t1", "t1", " t2 "],
                        "url": "https://example.com",
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (data / "b.json").write_text(
        json.dumps([{"title": "List Note", "content": "From an array file"}], ensure_ascii=False),
        encoding="utf-8",
    )
    (data / "c.json").write_text(
        json.dumps({"title": "Single", "content": "Single object file"}, ensure_ascii=False),
        encoding="utf-8",
    )

    store = ManualStore(data)
    files = store.load_files()
    assert [f.stem for f in files] == ["a", "b", "c"]
    assert files[0].name == "Alpha" and files[0].description == "desc"
    record = files[0].items[0]
    assert record.id == "manual:a:one"
    assert record.source_id == "manual:a"
    assert record.tags == ["t1", "t2"]
    assert record.url == "https://example.com"

    assert files[1].name == "b"
    assert files[1].items[0].local_id == "list-note"
    assert files[2].name == "c"
    assert files[2].items[0].local_id == "single"


def test_reports_errors_without_crashing(tmp_path: Path) -> None:
    data = _data(tmp_path)
    (data / "bad.json").write_text("{not json", encoding="utf-8")
    (data / "noitems.json").write_text('{"name": "x"}', encoding="utf-8")
    (data / "nocontent.json").write_text(
        json.dumps({"items": [{"title": "x"}]}), encoding="utf-8"
    )
    (data / "good.json").write_text(
        json.dumps({"items": [{"title": "ok", "content": "fine"}]}), encoding="utf-8"
    )

    store = ManualStore(data)
    files = {f.stem: f for f in store.load_files()}
    assert files["bad"].error and "JSON" in files["bad"].error
    assert files["noitems"].error and "items" in files["noitems"].error
    assert files["nocontent"].error and "content" in files["nocontent"].error
    assert files["good"].error is None
    assert [r.id for r in store.list_items(None)] == ["manual:good:ok"]


def test_duplicate_and_unicode_ids(tmp_path: Path) -> None:
    data = _data(tmp_path)
    (data / "notes.json").write_text(
        json.dumps(
            {
                "items": [
                    {"title": "日本語のタイトル", "content": "本文1"},
                    {"id": "dup", "title": "A", "content": "one"},
                    {"id": "dup", "title": "B", "content": "two"},
                    {"id": "has:colon", "title": "C", "content": "three"},
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    store = ManualStore(data)
    info = store.load_files()[0]
    ids = [r.local_id for r in info.items]
    assert ids[0].startswith("item-") and len(ids[0]) > 5
    assert ids[1:] == ["dup", "dup-2", "has-colon"]
    assert info.items[0].title == "日本語のタイトル"


def test_add_update_delete_preserve_document(tmp_path: Path) -> None:
    data = _data(tmp_path)
    notes = data / "notes.json"
    notes.write_text(
        json.dumps(
            {
                "name": "メモ",
                "description": "desc",
                "custom": 123,
                "items": [{"id": "a", "title": "A", "content": "alpha"}],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    store = ManualStore(data)
    record = store.add(
        "notes", "New Title", "Body zebra", tags="a, b, a", url="https://example.com/x"
    )
    assert record.id == "manual:notes:new-title"

    doc = json.loads(notes.read_text(encoding="utf-8"))
    assert doc["name"] == "メモ" and doc["custom"] == 123
    assert [i["id"] for i in doc["items"]] == ["a", "new-title"]
    assert doc["items"][1]["tags"] == ["a", "b"]

    updated = store.update(record.id, title="Updated", content="new body", tags=[], url=None)
    assert updated.title == "Updated"
    assert updated.tags == [] and updated.url is None
    assert "tags" not in updated.raw and "url" not in updated.raw
    assert updated.raw["updated_at"]

    # omitted url keeps it, empty string clears it
    kept = store.update(record.id, url="https://example.com/y")
    assert kept.url == "https://example.com/y"
    still = store.update(record.id, content="changed again")
    assert still.url == "https://example.com/y"
    cleared = store.update(record.id, url="")
    assert cleared.url is None

    with pytest.raises(ValueError):
        store.update(record.id, title="   ")
    with pytest.raises(ValueError):
        store.update(record.id, content="")

    deleted = store.delete(record.id)
    assert deleted.id == record.id
    with pytest.raises(ItemNotFoundError):
        store.get(record.id)
    final_doc = json.loads(notes.read_text(encoding="utf-8"))
    assert [i["id"] for i in final_doc["items"]] == ["a"]

    # adding into a brand-new file creates a canonical object document
    record2 = store.add("新規メモ", "Title", "Content", tags=["x"])
    assert record2.id == "manual:新規メモ:title"
    new_path = data / "新規メモ.json"
    assert new_path.exists()
    doc2 = json.loads(new_path.read_text(encoding="utf-8"))
    assert doc2["name"] == "新規メモ" and doc2["items"][0]["content"] == "Content"


def test_search_scores_and_source_filter(tmp_path: Path) -> None:
    data = _data(tmp_path)
    (data / "a.json").write_text(
        json.dumps(
            {
                "items": [
                    {"id": "title", "title": "Zebra facts", "content": "nothing here"},
                    {"id": "tag", "title": "Other", "content": "nothing", "tags": ["zebra"]},
                    {"id": "body", "title": "Plain", "content": "All about zebras and stripes"},
                    {"id": "none", "title": "Unrelated", "content": "nothing"},
                ]
            }
        ),
        encoding="utf-8",
    )
    (data / "b.json").write_text(
        json.dumps({"items": [{"id": "b1", "title": "Zebra in B", "content": "zebra"}]}),
        encoding="utf-8",
    )
    store = ManualStore(data)
    hits = store.search("zebra")
    scores = {record.local_id: score for record, score in hits}
    assert "none" not in scores
    assert scores["title"] > scores["tag"] > scores["body"] > 0
    assert "b1" in scores

    filtered = store.search("zebra", {"manual:b"})
    assert [record.id for record, _ in filtered] == ["manual:b:b1"]

    # multi-token query finds items matching at least one token
    multi = store.search("zebra stripes")
    multi_ids = {record.local_id for record, _ in multi}
    assert {"title", "tag", "body", "b1"} <= multi_ids

    with pytest.raises(SourceNotFoundError):
        store.list_items("manual:missing")


def test_get_by_unique_local_id_and_ambiguity(tmp_path: Path) -> None:
    data = _data(tmp_path)
    (data / "a.json").write_text(
        json.dumps({"items": [{"id": "same", "title": "A", "content": "a"}]}), encoding="utf-8"
    )
    (data / "b.json").write_text(
        json.dumps({"items": [{"id": "other", "title": "B", "content": "b"}]}), encoding="utf-8"
    )
    store = ManualStore(data)
    assert store.get("manual:b:other").local_id == "other"
    assert store.get("other").id == "manual:b:other"
    with pytest.raises(ItemNotFoundError):
        store.get("missing")

    # duplicate local id across files is ambiguous without the full id
    (data / "c.json").write_text(
        json.dumps({"items": [{"id": "other", "title": "C", "content": "c"}]}), encoding="utf-8"
    )
    with pytest.raises(ItemNotFoundError) as excinfo:
        store.get("other")
    assert "複数" in str(excinfo.value)


def test_source_stem_validation() -> None:
    assert validate_source_stem("notes") == "notes"
    assert validate_source_stem("manual:notes") == "notes"
    assert validate_source_stem("notes.json") == "notes"
    assert validate_source_stem(" メモ ") == "メモ"
    assert normalize_source_id("notes.json") == "manual:notes"
    for bad in ("", "   ", "../evil", "a/b", "a\\b", ".hidden", "bad:name", "a?b", "a*b", "x" * 51):
        with pytest.raises(ValueError):
            validate_source_stem(bad)
