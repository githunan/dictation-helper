#!/usr/bin/env python3
"""Poem store tests. Run: python3 -m unittest -v test_poems

Uses a tiny fixture database, so it runs without the 200MB poems.db.
"""
import json
import os
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import poems  # noqa: E402
from poems import PoemStore, norm_title, split_poem_lines  # noqa: E402

SCHEMA = """
CREATE TABLE poems (
    id INTEGER PRIMARY KEY, title TEXT, title_norm TEXT, author TEXT,
    dynasty TEXT, lines TEXT, first_line TEXT, src TEXT NOT NULL DEFAULT 'corpus',
    UNIQUE(title_norm, author, lines)
);
CREATE TABLE aliases (alias TEXT NOT NULL, poem_id INTEGER NOT NULL);
"""

ROWS = [
    ("静夜思", "李白", "唐", ["床前看月光", "疑是地上霜"]),
    ("静夜思", "李白", "唐", ["床前明月光", "疑是地上霜"], "textbook"),
    ("春晓", "孟浩然", "唐", ["春眠不觉晓", "处处闻啼鸟", "夜来风雨声", "花落知多少"]),
    ("春晓曲", "朱敦儒", "宋", ["西楼落月鸡声急"]),
    ("水调歌头", "刘潜", "宋", ["六郡酒泉"]),
    ("水调歌头", "苏轼", "宋", ["明月几时有", "把酒问青天"]),
    ("帝京篇十首 一", "太宗皇帝", "唐", ["秦川雄帝宅", "函谷壮皇居"]),
    ("帝京篇十首 二", "太宗皇帝", "唐", ["绮殿千寻起"]),
    ("辋川集 鹿柴", "王维", "唐", ["空山不见人", "但闻人语响"]),
    ("新乐府 卖炭翁", "白居易", "唐", ["卖炭翁", "伐薪烧炭南山中"]),
]


def build_fixture(path, t2s=None):
    db = sqlite3.connect(path)
    db.executescript(SCHEMA)
    from poems import title_aliases
    for row in ROWS:
        title, author, dynasty, lines = row[:4]
        src = row[4] if len(row) > 4 else "corpus"
        cur = db.execute(
            "INSERT INTO poems(title,title_norm,author,dynasty,lines,first_line,src)"
            " VALUES(?,?,?,?,?,?,?)",
            (title, norm_title(title), author, dynasty, "\n".join(lines), lines[0], src))
        for alias in title_aliases(title):
            db.execute("INSERT INTO aliases(alias,poem_id) VALUES(?,?)",
                       (alias, cur.lastrowid))
    db.commit()
    db.close()
    if t2s:
        with open(os.path.join(os.path.dirname(path), "t2s.json"), "w", encoding="utf-8") as fh:
            json.dump(t2s, fh)


class NormTest(unittest.TestCase):
    def test_strips_book_marks_and_spaces(self):
        self.assertEqual(norm_title("《静夜思》"), "静夜思")
        self.assertEqual(norm_title(" 静夜思　"), "静夜思")
        self.assertEqual(norm_title("水调歌头·明月几时有"), "水调歌头·明月几时有")

    def test_split_lines(self):
        self.assertEqual(split_poem_lines("床前明月光。疑是地上霜。"),
                         ["床前明月光", "疑是地上霜"])
        self.assertEqual(split_poem_lines("第一行\n第二行"), ["第一行", "第二行"])
        self.assertEqual(split_poem_lines(""), [])


class StoreTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.path = os.path.join(cls.tmp, "poems.db")
        build_fixture(cls.path, t2s={"chars": {str(ord("靜")): "静", str(ord("詩")): "诗"},
                                     "phrases": {}})
        cls.store = PoemStore(cls.path)

    def test_loaded(self):
        self.assertTrue(self.store.available)
        self.assertEqual(self.store.count, len(ROWS))

    def test_textbook_version_hides_corpus_version(self):
        ms = self.store.search("静夜思")
        self.assertEqual(len(ms), 1, "课本里有的诗只保留课本版")
        self.assertEqual(ms[0]["author"], "李白")
        self.assertEqual(ms[0]["dynasty"], "唐")
        self.assertEqual(ms[0]["src"], "textbook")
        self.assertEqual(ms[0]["lines"][0], "床前明月光")

    def test_book_marks_and_spaces(self):
        self.assertEqual(self.store.search("《静夜思》")[0]["author"], "李白")

    def test_identical_text_is_deduped(self):
        import sqlite3
        path = os.path.join(self.tmp, "dup.db")
        build_fixture(path)
        db = sqlite3.connect(path)
        ids = []
        for author in ("柳宗元", "佚名"):
            cur = db.execute(
                "INSERT INTO poems(title,title_norm,author,dynasty,lines,first_line,src)"
                " VALUES('江雪','江雪',?,'唐','千山鸟飞绝\n万径人踪灭','千山鸟飞绝','corpus')",
                (author,))
            ids.append(cur.lastrowid)
        for pid in ids:
            db.execute("INSERT INTO aliases(alias,poem_id) VALUES('江雪',?)", (pid,))
        db.commit()
        db.close()
        store = PoemStore(path)
        self.assertEqual(len(store.search("江雪")), 1, "正文完全相同的条目只留一条")

    def test_traditional_title_is_converted(self):
        ms = self.store.search("靜夜思")
        self.assertTrue(ms)
        self.assertEqual(ms[0]["title"], "静夜思")

    def test_prefix_fallback(self):
        ms = self.store.search("帝京篇十首")
        self.assertEqual(len(ms), 2)
        self.assertTrue(all(m["title"].startswith("帝京篇十首") for m in ms))

    def test_collection_prefixed_title_matches_bare_title(self):
        ms = self.store.search("鹿柴")
        self.assertEqual(len(ms), 1)
        self.assertEqual(ms[0]["author"], "王维")
        self.assertEqual(ms[0]["title"], "鹿柴", "display title drops the collection prefix")
        ms = self.store.search("卖炭翁")
        self.assertEqual(ms[0]["author"], "白居易")

    def test_famous_author_first_for_duplicates(self):
        ms = self.store.search("水调歌头")
        self.assertEqual(len(ms), 2)
        self.assertEqual(ms[0]["author"], "苏轼", "famous version must rank first")
        self.assertEqual(ms[0]["lines"][0], "明月几时有")

    def test_unknown_title(self):
        self.assertEqual(self.store.search("不存在的诗"), [])

    def test_empty_query(self):
        self.assertEqual(self.store.search(""), [])
        self.assertEqual(self.store.search(None), [])

    def test_cache_returns_copies(self):
        first = self.store.search("静夜思")
        first[0]["lines"].append("mutated")
        self.assertNotIn("mutated", self.store.search("静夜思")[0]["lines"])

    def test_clause_level_lines(self):
        self.assertEqual(split_poem_lines("床前明月光，疑是地上霜"), ["床前明月光", "疑是地上霜"])
        self.assertEqual(split_poem_lines("鹅，鹅，鹅，曲项向天歌")[0], "鹅鹅鹅曲项向天歌")

    def test_missing_db_is_unavailable(self):
        store = PoemStore(os.path.join(self.tmp, "nope.db"))
        self.assertFalse(store.available)
        self.assertEqual(store.search("静夜思"), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
