#!/usr/bin/env python3
"""Poem lookup by title, backed by the local poems.db built by build_poems.py.

The dictation app must survive without internet, so this never calls out at
runtime; it only reads SQLite. Queries arrive as bare titles ("静夜思"), which
is all a parent should have to type.
"""

import json
import logging
import os
import re
import sqlite3
import threading

from lru import LRUCache

LOG = logging.getLogger("dictation")

MAX_MATCHES = 6

# Well-known poets: when a title has several owners (无题, 春晓, 水调歌头...),
# the textbook version should come first. Deterministic, no popularity service.
FAMOUS_AUTHORS = frozenset("""
李白 杜甫 白居易 王维 孟浩然 王之涣 王昌龄 贺知章 李商隐 杜牧 刘禹锡 柳宗元
韩愈 岑参 高适 王勃 骆宾王 李绅 贾岛 韦应物 张继 张九龄 王翰 刘长卿 崔颢
苏轼 王安石 陆游 杨万里 朱熹 叶绍翁 范成大 辛弃疾 李清照 欧阳修 柳永 秦观
晏殊 晏几道 范仲淹 岳飞 文天祥 于谦 郑燮 龚自珍 纳兰性德 陶渊明 曹操 曹植
杜牧 李煜 宋之问 张若虚 崔护 孟郊 元稹 温庭筠 韦庄 李璟 周邦彦 姜夔
""".split())
PUNCT = "《》〈〉「」『』\"'“”‘’ \t\u3000"


# 全唐诗 groups poems under collection names ("辋川集 鹿柴", "新乐府 卖炭翁");
# the bare title a parent types is only one of several useful aliases.
COLLECTION_WORDS = frozenset("""
杂曲歌辞 鼓吹曲辞 相和歌辞 琴曲歌辞 舞曲歌辞 横吹曲辞 清商曲辞 郊庙歌辞
杂歌谣辞 近代曲辞 乐府 新乐府 辋川集 乐府杂曲
""".split())
NUMERAL_RE = re.compile(r"^[一二三四五六七八九十百千零〇\d]+$")


def display_title(title):
    """Human-facing title: drop collection prefix and margin notes."""
    raw = str(title or "").split("\t")[0].strip()
    raw = re.split(r"[（(]", raw)[0].strip()
    parts = [p for p in re.split(r"[ \u3000]+", raw) if p]
    if len(parts) > 1:
        last = parts[-1]
        if NUMERAL_RE.match(last):
            return parts[0] + " " + last
        if last not in COLLECTION_WORDS:
            return last
    return raw


def title_aliases(title):
    """Every form a parent might type for this title."""
    raw = str(title or "").strip()
    out = [raw]
    base = re.split(r"[\t（(]", raw)[0].strip()
    out.append(base)
    parts = [p for p in re.split(r"[ \u3000·]+", base) if p]
    if len(parts) > 1:
        last = parts[-1]
        if not NUMERAL_RE.match(last):
            out.append(last)
        first = parts[0]
        if first not in COLLECTION_WORDS and not NUMERAL_RE.match(first):
            out.append(first)
    if "·" in base:
        out.append(base.split("·")[0])
    seen = []
    for item in out:
        key = norm_title(item)
        if key and key not in seen:
            seen.append(key)
    return seen


class PoemStoreError(RuntimeError):
    """Raised when the poem database itself fails, not when a title is absent."""


def escape_like(text):
    """Neutralise LIKE wildcards so "%" typed by a user is a literal percent."""
    return (str(text or "")
            .replace("\\", "\\\\")
            .replace("%", "\\%")
            .replace("_", "\\_"))


def norm_title(value):
    s = str(value or "").strip()
    for ch in PUNCT:
        s = s.replace(ch, "")
    s = s.replace("，", ",").replace("　", "")
    return s.lower()


def _split_clauses(text):
    parts = [p.strip() for p in re.split(r"[，。！？；、]", str(text or "")) if p.strip()]
    out = []
    buf = ""
    for part in parts:
        if len(part) <= 1:
            # "鹅，鹅，鹅，曲项向天歌" reads as one line, not three blips.
            buf += part
            continue
        if buf:
            part = buf + part
            buf = ""
        out.append(part)
    if buf:
        out.append(buf)
    return out


def split_poem_lines(text):
    """One dictation item per clause: '床前明月光，疑是地上霜' -> two items."""
    out = []
    for raw in str(text or "").split("\n"):
        out.extend(_split_clauses(raw))
    return out


def _copy_match(m):
    # Callers own the returned list; never hand out cached internals.
    return {
        "title": m["title"],
        "author": m["author"],
        "dynasty": m["dynasty"],
        "lines": list(m.get("lines") or []),
        "first": m.get("first", ""),
        "src": m.get("src", "corpus"),
        "exact": bool(m.get("exact")),
    }


def _load_converter(path):
    """Optional 繁->简 converter for queries (titles typed in traditional)."""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        table = {int(k): v for k, v in (data.get("chars") or {}).items()}
        phrases = data.get("phrases") or {}
        regex = None
        if phrases:
            keys = sorted(phrases, key=len, reverse=True)
            regex = re.compile("|".join(re.escape(k) for k in keys))
    except (OSError, ValueError, AttributeError):
        return None

    def convert(text):
        if not text:
            return ""
        if regex is not None:
            text = regex.sub(lambda m: phrases[m.group(0)], text)
        return text.translate(table)

    return convert


class PoemStore:

    def __init__(self, path):
        self.path = path
        self._lock = threading.Lock()
        self._local = threading.local()
        self._cache = LRUCache(2048)
        self._conv = _load_converter(os.path.join(os.path.dirname(path), "t2s.json"))
        self.available = os.path.isfile(path)
        self.count = 0
        if self.available:
            try:
                with self._connect() as db:
                    self.count = db.execute("SELECT COUNT(*) FROM poems").fetchone()[0]
            except sqlite3.Error:
                self.available = False

    def _connect(self):
        """One read-only connection per thread: opening one per query cost
        ~1-3ms and a single title could need three queries."""
        db = getattr(self._local, "db", None)
        if db is None:
            db = sqlite3.connect(self.path, timeout=5)
            db.row_factory = sqlite3.Row
            # Prefix LIKE can only use the index when LIKE is case-sensitive;
            # aliases and queries are already lower-cased.
            db.execute("PRAGMA case_sensitive_like=ON")
            db.execute("PRAGMA query_only=ON")
            self._local.db = db
        return db

    def _rows(self, sql, params):
        """Returns None on a query error so callers can tell "no match" from
        "the database is broken" (a swallowed error once looked like 未找到)."""
        try:
            with self._connect() as db:
                return [dict(r) for r in db.execute(sql, params).fetchall()]
        except sqlite3.Error:
            LOG.warning("poem query failed: %s", sql[:80], exc_info=True)
            return None

    def search(self, title):
        text = self._conv(title) if self._conv else title
        key = norm_title(text)
        if not self.available or not key:
            return []
        cached = self._cache.get(key)
        if cached is not None:
            return [_copy_match(m) for m in cached]

        select = ("SELECT p.title,p.author,p.dynasty,p.lines,p.first_line,p.src"
                  " FROM aliases a JOIN poems p ON p.id=a.poem_id")
        order = (" ORDER BY (p.src='textbook') DESC, (p.author IN (%s)) DESC,"
                 " length(p.lines), p.author LIMIT 200" % ",".join("?" * len(FAMOUS_AUTHORS)))
        famous = tuple(FAMOUS_AUTHORS)

        # Aliases cover collection-prefixed titles ("辋川集 鹿柴" -> 鹿柴), 词牌
        # with subtitles, and volume numbers ("帝京篇十首 一" -> 帝京篇十首).
        rows = self._rows(select + " WHERE a.alias=?" + order, (key,) + famous)
        if rows is None:
            raise PoemStoreError("poem index unavailable")
        if len(rows) < MAX_MATCHES * 4:
            # Widen to prefixed titles ("行路难" -> "行路难三首 一"): the bare
            # title often exists only as a numbered series.
            more = self._rows(select + " WHERE a.alias LIKE ? ESCAPE '\\'" + order,
                              (escape_like(key) + "%",) + famous)
            if more is None:
                raise PoemStoreError("poem index unavailable")
            seen_ids = {(r["title"], r["author"], r["lines"][:16]) for r in rows}
            for r in more:
                sig = (r["title"], r["author"], r["lines"][:16])
                if sig not in seen_ids:
                    seen_ids.add(sig)
                    rows.append(r)
            if not rows:
                rows = more
        if not rows and "·" in key:
            main, _, sub = key.partition("·")
            rows = self._rows(
                select + " WHERE a.alias=? AND p.lines LIKE ? ESCAPE '\\'" + order,
                (main, "%" + escape_like(sub) + "%") + famous)
            if rows is None:
                raise PoemStoreError("poem index unavailable")

        matches = []
        seen = set()
        for r in rows:
            sig = (r["author"], r["lines"][:24])
            if sig in seen:
                continue
            seen.add(sig)
            matches.append({
                "exact": norm_title(display_title(r["title"])) == key,
                "title": display_title(r["title"]),
                "author": r["author"] or "佚名",
                "dynasty": r["dynasty"] or "",
                "lines": split_poem_lines(r["lines"]),
                "first": r["first_line"],
                "src": r.get("src") or "corpus",
            })
            if len(matches) >= MAX_MATCHES:
                break

        # Same title, several poems: canonical authors first, then the shorter
        # text (a 绝句 beats a 长诗), then author name for determinism. The UI
        # still lets the user pick another version.
        # 课本里有的诗只保留课本版：语料库的旧版/异体字版本一律不再出现在面板里。
        textbook = [m for m in matches if m["src"] == "textbook"]
        if textbook:
            matches = textbook

        # 正文完全相同的条目只留一条（语料库对同一首诗常有重复收录或署错作者）。
        deduped = []
        seen_text = set()
        for m in matches:
            sig = re.sub(r"[\s，。！？；、]", "", "".join(m["lines"]))
            if sig in seen_text:
                continue
            seen_text.add(sig)
            deduped.append(m)
        matches = deduped

        matches.sort(key=lambda m: (
            0 if m["src"] == "textbook" else 1,
            0 if m["exact"] else 1,
            0 if m["author"] in FAMOUS_AUTHORS else 1,
            len(m["lines"]),
            m["author"],
        ))
        self._cache.set(key, [_copy_match(m) for m in matches])
        return [_copy_match(m) for m in matches]
