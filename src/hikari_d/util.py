"""Small shared helpers (time, text cleanup, ids, atomic writes)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import unicodedata
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from bs4 import BeautifulSoup

_WS_RE = re.compile(r"\s+")
_WORD_RE = re.compile(r"[^\W_]+", re.UNICODE)
# カタカナ (ァ..ヶ) → ひらがな。日本語の表記揺れ（スピッツ / すぴっつ）を吸収する。
_KATA_TO_HIRA = {cp: cp - 0x60 for cp in range(0x30A1, 0x30F7)}


def utc_now_iso() -> str:
    """Return the current UTC time as an ISO-8601 string ending in Z."""
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def collapse_ws(text: str) -> str:
    """Collapse every whitespace run (including newlines) into a single space."""
    return _WS_RE.sub(" ", text or "").strip()


def strip_tags(html: str) -> str:
    """Turn an HTML fragment into plain text."""
    if not html:
        return ""
    if "<" not in html and "&" not in html:
        return collapse_ws(html)
    soup = BeautifulSoup(html, "html.parser")
    return collapse_ws(soup.get_text(" "))


def short_hash(value: str, length: int = 12) -> str:
    return hashlib.sha1(value.encode("utf-8", "replace")).hexdigest()[:length]


def slugify(text: str, max_length: int = 40) -> str:
    """ASCII slug; returns an empty string when nothing ASCII survives (e.g. Japanese)."""
    lowered = (text or "").strip().lower()
    slug = re.sub(r"[^a-z0-9]+", "-", lowered).strip("-")
    return slug[:max_length].strip("-")


def make_snippet(content: str, query: str = "", width: int = 160) -> str:
    """Return a single-line excerpt of ``content`` around the first query match."""
    text = collapse_ws(content)
    if not text:
        return ""
    q = collapse_ws(query).lower()
    if q and len(text) > width:
        idx = text.lower().find(q)
        if idx >= 0:
            start = max(0, idx - width // 3)
            end = min(len(text), start + width)
            start = max(0, end - width)
            piece = text[start:end].strip()
            return ("…" if start > 0 else "") + piece + ("…" if end < len(text) else "")
    if len(text) > width:
        return text[: width - 1].rstrip() + "…"
    return text


def normalize_tags(tags: Iterable[str] | str | None) -> list[str]:
    """Clean a tag list (or a comma separated string), dropping blanks/duplicates."""
    if tags is None:
        return []
    if isinstance(tags, str):
        raw = re.split(r"[,、]", tags)
    else:
        raw = list(tags)
    out: list[str] = []
    seen: set[str] = set()
    for tag in raw:
        value = str(tag).strip()
        if not value:
            continue
        key = value.casefold()
        if key in seen:
            continue
        seen.add(key)
        out.append(value[:40])
    return out[:20]


def atomic_write_text(path: Path, text: str) -> None:
    """Write ``text`` as UTF-8 atomically (temp file + replace) in the same directory."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def atomic_write_json(path: Path, data: Any) -> None:
    """Write pretty-printed UTF-8 JSON (Japanese kept as-is)."""
    atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def normalize_match_text(text: str) -> str:
    """Normalize text for matching: NFKC, casefold, and katakana -> hiragana."""
    normalized = unicodedata.normalize("NFKC", text or "").casefold()
    return normalized.translate(_KATA_TO_HIRA)


def _fuzzy_limit(len_a: int, len_b: int) -> int:
    """Allowed edit distance for strings of these lengths (0 = no fuzzy matching)."""
    shortest = len_a if len_a < len_b else len_b
    longest = len_b if len_a < len_b else len_a
    if shortest < 3:
        return 0
    if longest <= 6:
        return 1
    return 2


def damerau_levenshtein(a: str, b: str, max_distance: int | None = None) -> int:
    """Optimal string alignment distance (adjacent transposition counts as 1 edit)."""
    if a == b:
        return 0
    la, lb = len(a), len(b)
    if max_distance is not None and abs(la - lb) > max_distance:
        return max_distance + 1
    if la == 0:
        return lb
    if lb == 0:
        return la
    prev2: list[int] | None = None
    prev = list(range(lb + 1))
    for i in range(1, la + 1):
        cur = [i] + [0] * lb
        ca = a[i - 1]
        for j in range(1, lb + 1):
            cb = b[j - 1]
            cost = 0 if ca == cb else 1
            value = prev[j] + 1
            left = cur[j - 1] + 1
            if left < value:
                value = left
            diag = prev[j - 1] + cost
            if diag < value:
                value = diag
            if i > 1 and j > 1 and prev2 is not None and ca == b[j - 2] and a[i - 2] == cb:
                transposed = prev2[j - 2] + 1
                if transposed < value:
                    value = transposed
            cur[j] = value
        prev2, prev = prev, cur
    return prev[lb]


def _min_fuzzy_distance(q: str, text_n: str, budget: list[int] | None = None) -> int | None:
    """Smallest positive edit distance (1 or 2) between ``q`` and a substring of ``text_n``.

    Both arguments must already be normalized with :func:`normalize_match_text`.
    Exact substrings (distance 0) are scored by :func:`relevance` and are not reported here.
    """
    m = len(q)
    if m < 3 or not text_n:
        return None
    k_max = 2 if m >= 5 else 1
    best: int | None = None
    q_bigrams: set[str] | None = None

    for token in _WORD_RE.findall(text_n):
        lt = len(token)
        if lt < m - k_max:
            continue
        if lt <= m + k_max:
            if lt == m and token == q:
                continue
            limit = _fuzzy_limit(m, lt)
            if limit == 0 or abs(m - lt) > limit:
                continue
            if budget is not None:
                if budget[0] <= 0:
                    return best
                budget[0] -= 1
            dist = damerau_levenshtein(q, token, limit)
            if 1 <= dist <= limit and (best is None or dist < best):
                best = dist
                if best == 1:
                    return 1
            continue

        if m < 4:
            # 3文字クエリは単語全体との比較だけにする（長い語の一部との一致はノイズになる）。
            continue

        # Long token (typically a Japanese run without spaces): slide windows of length
        # m-k_max .. m+k_max around positions that share a bigram with the query.
        if q_bigrams is None:
            q_bigrams = {q[i : i + 2] for i in range(m - 1)}
        seen: set[tuple[int, int]] = set()
        hits = 0
        for pos in range(lt - 1):
            if token[pos : pos + 2] not in q_bigrams:
                continue
            hits += 1
            for length in range(max(3, m - k_max), m + k_max + 1):
                if length > lt:
                    break
                limit = _fuzzy_limit(m, length)
                if limit == 0:
                    continue
                start_lo = max(0, pos - (length - 2))
                start_hi = min(pos, lt - length)
                for start in range(start_lo, start_hi + 1):
                    key = (start, length)
                    if key in seen:
                        continue
                    seen.add(key)
                    if budget is not None:
                        if budget[0] <= 0:
                            return best
                        budget[0] -= 1
                    window = token[start : start + length]
                    dist = damerau_levenshtein(q, window, limit)
                    if 1 <= dist <= limit and (best is None or dist < best):
                        best = dist
                        if best == 1:
                            return 1
            if hits >= 24:
                break
    return best


def _fuzzy_bonus(
    words: list[str],
    text_n: str,
    weight_d1: float,
    weight_d2: float,
    budget: list[int],
    *,
    min_length: int = 3,
) -> float:
    """Best fuzzy-match bonus for any of ``words`` against ``text_n`` (0 when none)."""
    best: int | None = None
    for word in words:
        if len(word) < min_length or word in text_n:
            continue  # exact substring hits are scored separately
        dist = _min_fuzzy_distance(word, text_n, budget)
        if dist is not None and (best is None or dist < best):
            best = dist
            if best == 1:
                break
    if best == 1:
        return weight_d1
    if best == 2:
        return weight_d2
    return 0.0


def _reverse_partial(q_word: str, text_n: str) -> bool:
    """True when a word inside the field (3+ chars) is contained in the query word."""
    for token in _WORD_RE.findall(text_n):
        if len(token) >= 3 and token != q_word and token in q_word:
            return True
    return False


def relevance(query: str, title: str, tags: Iterable[str], content: str) -> float:
    """Explainable relevance score for curated manual items (0 = no match).

    - Substring matches (partial matching) keep the original weights:
      title 100 / tags 60 / content 35, plus per-word 25 / 15 / 8 for multi-word queries.
    - Typos and near misses are accepted with Damerau-Levenshtein distance:
      1 edit for 3-6 character words, up to 2 edits when the longer side has 7+ characters.
      Title/tag fuzzy hits outrank content fuzzy hits, and both rank below exact hits.
    - Text is normalized with NFKC, case folding and katakana -> hiragana folding first.
    """
    q_raw = collapse_ws(query)
    if not q_raw:
        return 0.0
    q = normalize_match_text(q_raw)
    words = _WORD_RE.findall(q)
    if not words:
        return 0.0

    title_n = normalize_match_text(title)
    tag_list = [normalize_match_text(tag) for tag in tags if tag]
    tags_n = " ".join(tag for tag in tag_list if tag)
    content_n = normalize_match_text(content)

    score = 0.0
    title_exact = q in title_n
    tags_exact = bool(tags_n) and q in tags_n
    content_exact = q in content_n
    if title_exact:
        score += 100.0
    if tags_exact:
        score += 60.0
    if content_exact:
        score += 35.0

    multi = len(words) > 1
    if multi:
        for word in words:
            if word in title_n:
                score += 25.0
            elif word in tags_n:
                score += 15.0
            elif word in content_n:
                score += 8.0

    # Fuzzy budget per item bounds worst-case work on long documents.
    budget = [260]
    if multi:
        if not title_exact:
            score += _fuzzy_bonus(words, title_n, 18.0, 12.0, budget)
        if not tags_exact:
            score += _fuzzy_bonus(words, tags_n, 12.0, 8.0, budget)
        if not content_exact:
            # Content is long, so 3-character queries are too noisy there.
            score += _fuzzy_bonus(words, content_n, 7.0, 5.0, budget, min_length=4)
    else:
        q_word = words[0]
        if not title_exact:
            score += _fuzzy_bonus([q_word], title_n, 45.0, 30.0, budget)
            if _reverse_partial(q_word, title_n):
                score += 30.0
        if not tags_exact:
            score += _fuzzy_bonus([q_word], tags_n, 28.0, 18.0, budget)
            if _reverse_partial(q_word, tags_n):
                score += 20.0
        if not content_exact:
            score += _fuzzy_bonus([q_word], content_n, 15.0, 10.0, budget, min_length=4)
            if _reverse_partial(q_word, content_n):
                score += 10.0
    return score
