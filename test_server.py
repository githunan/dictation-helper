#!/usr/bin/env python3
"""Pure-logic regression tests. Run: python3 -m unittest -v test_server"""
import os
import sys
import time
import json
import unittest
import importlib.util
from unittest import mock

# Import server.py without starting the HTTP listener.
spec = importlib.util.spec_from_file_location(
    "dictation_server", os.path.join(os.path.dirname(__file__), "server.py")
)
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)


class WordVariantsTest(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(server._word_variants(""), [])
        self.assertEqual(server._word_variants(None), [])

    def test_simple_plural(self):
        self.assertEqual(server._word_variants("cats"), ["cats", "cat"])

    def test_es_plural(self):
        self.assertEqual(server._word_variants("boxes"), ["boxes", "box"])

    def test_ies(self):
        self.assertEqual(server._word_variants("studies"), ["studies", "study"])

    def test_double_consonant(self):
        v = server._word_variants("running")
        self.assertIn("run", v)
        self.assertNotIn("rune", v)
        v = server._word_variants("stopped")
        self.assertIn("stop", v)
        self.assertNotIn("stoppe", v)

    def test_silent_e(self):
        v = server._word_variants("hoped")
        self.assertLess(v.index("hope"), v.index("hop"))

    def test_no_bogus_stems(self):
        self.assertEqual(server._word_variants("class"), ["class"])
        self.assertEqual(server._word_variants("pies"), ["pies"])

    def test_limit_and_unique(self):
        for w in ["running", "unbelievably", "aaaaaaa"]:
            v = server._word_variants(w)
            self.assertLessEqual(len(v), server.LOOKUP_VARIANTS_LIMIT)
            self.assertEqual(len(v), len(set(v)))


class MeaningTest(unittest.TestCase):
    def test_score_defensive(self):
        self.assertIsInstance(server._meaning_score(None, "youdao"), (int, float))
        self.assertIsInstance(server._meaning_score("", "google"), (int, float))

    def test_source_trust(self):
        self.assertGreater(
            server._meaning_score("苹果", "youdao"),
            server._meaning_score("苹果", "dictionaryapi"),
        )

    def test_meaning_key(self):
        self.assertEqual(server._meaning_key("Hello, World!"), "helloworld")
        self.assertEqual(server._meaning_key("喂，你好。"), "喂你好")
        self.assertEqual(server._meaning_key("a" * 100), "a" * 24)

    def test_clean_meaning(self):
        self.assertEqual(server._clean_meaning("  n.\t apple  "), "apple")
        self.assertEqual(server._clean_meaning(None), "")

    def test_extract_youdao_tr(self):
        self.assertEqual(
            server._extract_youdao_tr({"tr": ["a", "  b ", ""]}),
            "a；b",
        )
        self.assertEqual(
            server._extract_youdao_tr({"tr": [{"l": {"i": ["x", "y"]}}]}),
            "x；y",
        )


class LookupProvidersTest(unittest.TestCase):
    def test_google_translate(self):
        with mock.patch.object(server, "_http_get_json", return_value=[[["你好", "hi"]]]):
            self.assertEqual(server.lookup_google_translate("hi"), "你好")
        with mock.patch.object(server, "_http_get_json", side_effect=Exception("boom")):
            self.assertEqual(server.lookup_google_translate("hi"), "")

    def test_dictionaryapi(self):
        payload = [{
            "meanings": [{
                "partOfSpeech": "n",
                "definitions": [{"definition": "a fruit"}],
            }]
        }]
        with mock.patch.object(server, "_http_get_json", return_value=payload):
            self.assertEqual(server.lookup_dictionaryapi("apple"), ["n. a fruit"])


class CacheTest(unittest.TestCase):
    def setUp(self):
        server.LOOKUP_CACHE.clear()
        server.TTS_CACHE.clear()

    def test_lookup_cache_ttl(self):
        server._lookup_cache_set("w", {"meaning": "x"})
        self.assertIsNotNone(server._lookup_cache_get("w"))
        with mock.patch.object(server.time, "time", return_value=time.time() + 99999):
            self.assertIsNone(server._lookup_cache_get("w"))
        self.assertEqual(len(server.LOOKUP_CACHE), 0)

    def test_lookup_cache_exact_cap(self):
        for i in range(server.LOOKUP_CACHE_MAX + 25):
            server._lookup_cache_set(f"w{i}", {"meaning": str(i)})
        self.assertEqual(len(server.LOOKUP_CACHE), server.LOOKUP_CACHE_MAX)

    def test_tts_cache_exact_cap(self):
        for i in range(server.TTS_CACHE_MAX + 25):
            server._tts_cache_set(("en-US", f"t{i}"), b"ID3" + b"x" * 100)
        self.assertEqual(len(server.TTS_CACHE), server.TTS_CACHE_MAX)


class FetchTtsTest(unittest.TestCase):
    def test_url_selection_and_payload_validation(self):
        class FakeResp:
            def __init__(self, data):
                self._data = data

            def read(self):
                return self._data

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        urls = []

        def fake_urlopen(req, timeout=None):
            urls.append(req.full_url)
            return FakeResp(b"<html>error</html>" if len(urls) == 1 else b"ID3" + b"x" * 600)

        with mock.patch.object(server.urllib.request, "urlopen", fake_urlopen):
            self.assertEqual(server._fetch_tts("你好", "zh-CN"), b"ID3" + b"x" * 600)
        self.assertIn("le=zh", urls[0])
        self.assertIn("translate.google.com", urls[1])

    def test_all_sources_fail(self):
        with mock.patch.object(server.urllib.request, "urlopen", side_effect=Exception("no net")):
            self.assertIsNone(server._fetch_tts("hello", "en-US"))


class SpellEndpointTest(unittest.TestCase):
    """process_spell only touches self.send_json, so a stub is enough."""

    class Stub:
        def __init__(self):
            self.payload = None
            self.code = None

        def send_json(self, data, code=200):
            self.payload = data
            self.code = code

    def test_typos_are_reported(self):
        stub = self.Stub()
        server.DictationHandler.process_spell(stub, ["aple", "apple", "APLE"])
        self.assertEqual(stub.code, 200)
        results = stub.payload["results"]
        self.assertEqual(sorted(results), ["aple", "apple"])
        self.assertEqual(results["aple"]["status"], "typo")
        self.assertIn("apple", results["aple"]["suggestions"])
        self.assertEqual(results["apple"]["status"], "ok")

    def test_invalid_input_rejected(self):
        stub = self.Stub()
        server.DictationHandler.process_spell(stub, "aple")
        self.assertEqual(stub.code, 400)
        self.assertIn("error", stub.payload)

    def test_oversized_and_non_string_words_skipped(self):
        stub = self.Stub()
        server.DictationHandler.process_spell(stub, ["apple", 42, None, "", "x" * 200])
        self.assertEqual(sorted(stub.payload["results"]), ["apple"])

    def test_word_limit(self):
        stub = self.Stub()
        words = ["word%d" % i for i in range(server.SPELL_MAX_WORDS + 50)]
        server.DictationHandler.process_spell(stub, words)
        self.assertEqual(len(stub.payload["results"]), server.SPELL_MAX_WORDS)


class PoemEndpointTest(unittest.TestCase):
    class Stub:
        def __init__(self):
            self.payload = None
            self.code = None

        def send_json(self, data, code=200):
            self.payload = data
            self.code = code

    def setUp(self):
        import tempfile
        import json as _json
        import os as _os
        import sqlite3
        from poems import norm_title
        self.tmp = tempfile.mkdtemp()
        path = _os.path.join(self.tmp, "poems.db")
        db = sqlite3.connect(path)
        db.executescript(
            "CREATE TABLE poems (id INTEGER PRIMARY KEY, title TEXT, title_norm TEXT,"
            " author TEXT, dynasty TEXT, lines TEXT, first_line TEXT,"
            " src TEXT NOT NULL DEFAULT 'corpus', UNIQUE(title_norm, author, lines));"
            "CREATE TABLE aliases (alias TEXT NOT NULL, poem_id INTEGER NOT NULL);")
        db.execute("INSERT INTO poems(title,title_norm,author,dynasty,lines,first_line)"
                   " VALUES('静夜思','静夜思','李白','唐','床前明月光\n疑是地上霜','床前明月光')")
        db.execute("INSERT INTO aliases(alias,poem_id) VALUES('静夜思',1)")
        db.commit()
        db.close()
        with open(_os.path.join(self.tmp, "t2s.json"), "w", encoding="utf-8") as fh:
            _json.dump({"chars": {}, "phrases": {}}, fh)
        server.POEM_STORE = None
        server.POEM_STORE_LOCK = server.POEM_STORE_LOCK

    def tearDown(self):
        server.POEM_STORE = None

    def _stub_with_store(self):
        import poems as _poems
        server.POEM_STORE = _poems.PoemStore(self.tmp + "/poems.db")
        stub = self.Stub()
        return stub

    def test_returns_matches(self):
        stub = self._stub_with_store()
        server.DictationHandler.process_poems(stub, ["静夜思"])
        self.assertEqual(stub.code, 200)
        self.assertEqual(stub.payload["poems"], 1)
        row = stub.payload["results"][0]
        self.assertEqual(row["title"], "静夜思")
        self.assertEqual(row["matches"][0]["author"], "李白")
        self.assertEqual(row["matches"][0]["lines"][1], "疑是地上霜")

    def test_invalid_payload(self):
        stub = self._stub_with_store()
        server.DictationHandler.process_poems(stub, "静夜思")
        self.assertEqual(stub.code, 400)

    def test_filters_and_dedupes(self):
        stub = self._stub_with_store()
        server.DictationHandler.process_poems(stub, ["静夜思", "《静夜思》", "", 42, "x" * 100])
        self.assertEqual(len(stub.payload["results"]), 1)

    def test_missing_db_reports_503(self):
        import poems as _poems
        server.POEM_STORE = _poems.PoemStore(os.path.join(self.tmp, "nope.db"))
        stub = self.Stub()
        server.DictationHandler.process_poems(stub, ["静夜思"])
        self.assertEqual(stub.code, 503)


class HardeningTest(unittest.TestCase):
    def test_log_safe_strips_control_chars(self):
        self.assertEqual(server._log_safe("aple\nINFO fake line"), "apleINFO fake line")
        self.assertEqual(server._log_safe("a\x00b\x1fc"), "abc")
        self.assertEqual(len(server._log_safe("x" * 200, 10)), 10)
        self.assertEqual(server._log_safe(None), "")

    def test_rate_limiter_window_and_buckets(self):
        limiter = server.RateLimiter({"lookup": (2, 60)}, window=60)
        t = 1000.0
        self.assertTrue(limiter.allow("lookup", "1.2.3.4", now=t))
        self.assertTrue(limiter.allow("lookup", "1.2.3.4", now=t + 1))
        self.assertFalse(limiter.allow("lookup", "1.2.3.4", now=t + 2), "第三次应被拒")
        self.assertTrue(limiter.allow("lookup", "5.6.7.8", now=t + 2), "不同客户端互不影响")
        self.assertTrue(limiter.allow("lookup", "1.2.3.4", now=t + 61), "窗口过后重置")

    def test_rate_limiter_unknown_bucket_is_open(self):
        limiter = server.RateLimiter({}, window=60)
        for _ in range(100):
            self.assertTrue(limiter.allow("other", "1.2.3.4"))

    def test_like_escape(self):
        import poems as _poems
        self.assertEqual(_poems.escape_like("100%"), "100\\%")
        self.assertEqual(_poems.escape_like("a_b"), "a\\_b")
        self.assertEqual(_poems.escape_like("静夜思"), "静夜思")

    def test_headers_hide_version(self):
        stub = server.DictationHandler.__new__(server.DictationHandler)
        self.assertEqual(stub.version_string(), "dictation")


class LocalIpTest(unittest.TestCase):
    def test_fallback(self):
        with mock.patch.object(server.socket, "socket", side_effect=OSError("no net")):
            with mock.patch.object(server.socket, "getaddrinfo", side_effect=OSError("no dns")):
                self.assertEqual(server.get_local_ip(), "127.0.0.1")


if __name__ == "__main__":
    unittest.main(verbosity=2)
