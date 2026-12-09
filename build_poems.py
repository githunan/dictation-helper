#!/usr/bin/env python3
"""Build poems.db for the poem-by-title feature.

Data: chinese-poetry dataset (MIT), fetched through jsDelivr because
raw.githubusercontent.com is not reachable everywhere. The Tang/Song source
text is traditional Chinese, so everything is converted to simplified with the
OpenCC dictionary (also fetched once) -- a child's textbook is simplified, and
a parent types simplified titles.

    python3 build_poems.py                 # full build (~340k poems)
    python3 build_poems.py --limit 3       # smoke build
    python3 build_poems.py --no-song       # skip 全宋诗

Raw downloads are cached in .poems_cache/ so rebuilds are cheap.
Run once per deployment; the server only reads poems.db.
"""

import argparse
import json
import os
import re
import shutil
import sqlite3
import sys
import time
import urllib.parse
import urllib.request

from poems import norm_title, split_poem_lines, title_aliases

CDN = "https://cdn.jsdelivr.net/gh/chinese-poetry/chinese-poetry@master/"
OPENCC = "https://cdn.jsdelivr.net/gh/BYVoid/OpenCC@master/data/dictionary/"
HERE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(HERE, "poems.db")
T2S_PATH = os.path.join(HERE, "t2s.json")
CACHE = os.path.join(HERE, ".poems_cache")
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36"

SCHEMA = """
CREATE TABLE IF NOT EXISTS poems (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    title_norm TEXT NOT NULL,
    author TEXT NOT NULL,
    dynasty TEXT NOT NULL,
    lines TEXT NOT NULL,
    first_line TEXT NOT NULL,
    src TEXT NOT NULL DEFAULT 'corpus',
    UNIQUE(title_norm, author, lines)
);
CREATE INDEX IF NOT EXISTS idx_poems_title ON poems(title_norm);
CREATE TABLE IF NOT EXISTS aliases (
    alias TEXT NOT NULL,
    poem_id INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_alias ON aliases(alias);
"""

# Collection-prefixed titles ("辋川集 鹿柴") are handled by title_aliases() in
# poems.py, shared with the query path.
def _get(url, cache_name, timeout=40):
    os.makedirs(CACHE, exist_ok=True)
    path = os.path.join(CACHE, cache_name)
    if os.path.exists(path) and os.path.getsize(path) > 200:
        return open(path, "rb").read()
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = resp.read()
            with open(path, "wb") as fh:
                fh.write(data)
            return data
        except Exception as e:
            if "404" in str(e) or "Not Found" in str(e):
                return None
            time.sleep(0.8 * (attempt + 1))
    return None


def load_t2s():
    """OpenCC 繁 -> 简 tables: phrase map first, then per-character map."""
    phrases, chars = {}, {}
    text = _get(OPENCC + "TSPhrases.txt", "TSPhrases.txt")
    if text:
        for line in text.decode("utf-8", "ignore").splitlines():
            if not line or line.startswith("#") or "\t" not in line:
                continue
            key, val = line.split("\t", 1)
            phrases[key.strip()] = val.split()[0]
    text = _get(OPENCC + "TSCharacters.txt", "TSCharacters.txt")
    if text:
        for line in text.decode("utf-8", "ignore").splitlines():
            if not line or line.startswith("#") or "\t" not in line:
                continue
            key, val = line.split("\t", 1)
            chars[key.strip()] = val.split()[0]
    return phrases, chars


class Converter:
    def __init__(self, phrases, chars):
        self.phrases = phrases
        self.table = {ord(k): v for k, v in chars.items() if len(k) == 1}
        self.re = None
        if phrases:
            keys = sorted(phrases, key=len, reverse=True)
            self.re = re.compile("|".join(re.escape(k) for k in keys))

    def __call__(self, text):
        if not text:
            return ""
        if self.re is not None:
            text = self.re.sub(lambda m: self.phrases[m.group(0)], text)
        return text.translate(self.table)

    def to_json(self):
        return json.dumps({"chars": {k: v for k, v in self.table.items()},
                           "phrases": self.phrases}, ensure_ascii=False)


def split_lines(paragraphs, conv):
    out = []
    for raw in paragraphs or []:
        text = conv(str(raw).strip())
        if text:
            out.extend(split_poem_lines(text))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="files per series (0 = all)")
    ap.add_argument("--no-song", action="store_true", help="skip 全宋诗")
    args = ap.parse_args()

    phrases, chars = load_t2s()
    print("opencc: %d phrases, %d chars" % (len(phrases), len(chars)))
    if not chars:
        sys.exit("OpenCC dictionary unavailable; refusing to build a traditional-only DB")
    conv = Converter(phrases, chars)
    with open(T2S_PATH, "w", encoding="utf-8") as fh:
        fh.write(conv.to_json())

    if os.path.exists(DB_PATH):
        os.remove(DB_PATH)
    db = sqlite3.connect(DB_PATH)
    db.executescript(SCHEMA)
    rows = []

    def add(title, author, dynasty, paragraphs, src="corpus"):
        lines = split_lines(paragraphs, conv)
        clean_title = conv(str(title or "").strip())
        if not clean_title or not lines:
            return
        rows.append((clean_title, norm_title(clean_title), conv(str(author or "").strip()),
                     dynasty, "\n".join(lines), lines[0], src))

    def flush():
        if not rows:
            return
        cur = db.cursor()
        for row in rows:
            cur.execute(
                "INSERT OR IGNORE INTO poems(title,title_norm,author,dynasty,lines,first_line,src)"
                " VALUES(?,?,?,?,?,?,?)", row)
            if cur.rowcount:
                pid = cur.lastrowid
                for alias in title_aliases(row[0]):
                    cur.execute("INSERT INTO aliases(alias,poem_id) VALUES(?,?)", (alias, pid))
        db.commit()
        rows.clear()

    # 课本版诗句（语料库缺的明清/汉魏作品，以及教材通行文本），优先展示
    extra_path = os.path.join(HERE, "poems_extra.json")
    if os.path.isfile(extra_path):
        with open(extra_path, encoding="utf-8") as fh:
            for item in json.load(fh):
                add(item.get("title"), item.get("author"), item.get("dynasty"),
                    item.get("lines"), src="textbook")
        print("课本补充: %d" % len(rows))
        flush()

    # 诗经
    data = _get(CDN + urllib.parse.quote("诗经") + "/shijing.json", "shijing.json")
    if data:
        for item in json.loads(data.decode("utf-8", "ignore")):
            add(item.get("title"), "佚名", "先秦", item.get("content"))
    print("诗经: %d" % len(rows))
    flush()

    series = [
        ("全唐诗/poet.tang.%d.json", "唐", "title", 60000, "唐诗"),
        ("全唐诗/poet.song.%d.json", "宋", "title", 300000, "宋诗"),
        ("宋词/ci.song.%d.json", "宋", "rhythmic", 22000, "宋词"),
    ]
    for pattern, dynasty, field, upper, label in series:
        if label == "宋诗" and args.no_song:
            continue
        files = 0
        total = 0
        misses = 0
        for i in range(0, upper, 1000):
            url = CDN + urllib.parse.quote(pattern.split("/")[0]) + "/" + pattern.split("/")[1] % i
            data = _get(url, "%s.%d.json" % (pattern.split("/")[1].split(".")[0], i))
            if data is None:
                # A single missing index happens (CDN hiccup / numbering gap);
                # only a run of misses means the series really ended.
                misses += 1
                if misses >= 5:
                    break
                continue
            misses = 0
            try:
                items = json.loads(data.decode("utf-8", "ignore"))
            except ValueError:
                continue
            for item in items:
                add(item.get(field), item.get("author"), dynasty, item.get("paragraphs"))
            files += 1
            total += len(items)
            print("%s %3d: %d poems" % (label, files, total), flush=True)
            flush()
            if args.limit and files >= args.limit:
                break
        print("%s done: %d files" % (label, files))

    count = db.execute("SELECT COUNT(*) FROM poems").fetchone()[0]
    db.execute("VACUUM")
    db.commit()
    db.close()
    # Cache is kept on purpose: re-runs then cost seconds instead of minutes.
    print("poems.db: %d poems, %.1f MB" % (count, os.path.getsize(DB_PATH) / 1048576))


if __name__ == "__main__":
    main()
