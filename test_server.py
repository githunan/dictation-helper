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


class RankCandidatesTest(unittest.TestCase):
    """banana: 有道把「n. 香蕉」放在第 1 位、adj 俚义放第 2 位。"""

    def test_primary_sense_beats_longer_secondary(self):
        banana = [
            {"source": "youdao", "meaning": "香蕉；香蕉树；（Banana）巴纳纳（姓氏）", "order": 0},
            {"source": "youdao", "meaning": "（非正式，通常作 bananas）愚蠢的，发狂的", "order": 1},
        ]
        self.assertEqual(server._rank_candidates(banana)[0]["order"], 0)

    def test_dictionary_beats_machine_translation(self):
        cands = [
            {"source": "google", "meaning": "水，水域，雨水，水面，水位，水路，领海", "order": 0},
            {"source": "youdao", "meaning": "水", "order": 0},
        ]
        self.assertEqual(server._rank_candidates(cands)[0]["source"], "youdao")

    def test_later_sense_wins_when_only_option(self):
        cands = [{"source": "youdao", "meaning": "苹果", "order": 2}]
        self.assertEqual(len(server._rank_candidates(cands)), 1)

    def test_empty(self):
        self.assertEqual(server._rank_candidates([]), [])
        self.assertEqual(server._rank_candidates(None), [])

    def test_missing_fields_tolerated(self):
        self.assertEqual(len(server._rank_candidates([{}, {"meaning": "苹果"}])), 2)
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

        # 神经语音不可用时才走 HTTP 源；首个源出错后必须换下一个
        with mock.patch.object(server, "_tts_edge", lambda *a: None), \
             mock.patch.object(server.urllib.request, "urlopen", fake_urlopen):
            self.assertEqual(server._fetch_tts("你好", "zh-CN"), b"ID3" + b"x" * 600)
        self.assertIn("translate.google.com", urls[0], "Google 排第一：有道是逐字机械朗读")
        self.assertIn("le=zh", urls[1])

    def test_all_sources_fail(self):
        with mock.patch.object(server, "_tts_edge", lambda *a: None), \
             mock.patch.object(server.urllib.request, "urlopen", side_effect=Exception("no net")):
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


class InputValidationTest(unittest.TestCase):
    """非法编码和无实义文本必须在入口拦下，不能变成真实查询或朗读。"""

    def test_query_is_sane(self):
        self.assertTrue(server.query_is_sane("word=%E4%B9%90&lang=zh-CN"))
        self.assertTrue(server.query_is_sane(""))
        self.assertTrue(server.query_is_sane("text=100%25off"))
        self.assertFalse(server.query_is_sane("word=%ZZ"), "非法转义要拒绝")
        self.assertFalse(server.query_is_sane("word=%E4%9"), "截断的转义要拒绝")
        self.assertFalse(server.query_is_sane("word=100%"), "裸百分号要拒绝")

    def test_query_decodes_cleanly(self):
        self.assertTrue(server.query_decodes_cleanly("word=%E8%8B%B9%E6%9E%9C"))
        self.assertTrue(server.query_decodes_cleanly(""))
        self.assertFalse(server.query_decodes_cleanly("title=%E4%90"),
                         "截断的 UTF-8 会解码成替换字符，必须拒绝")

    def test_has_speakable(self):
        self.assertTrue(server.has_speakable("苹果"))
        self.assertTrue(server.has_speakable("apple"))
        self.assertTrue(server.has_speakable("123"))
        self.assertTrue(server.has_speakable("don't"))
        self.assertFalse(server.has_speakable("\x00\x07"))
        self.assertFalse(server.has_speakable("\u200b"))
        self.assertFalse(server.has_speakable("，，。"))
        self.assertFalse(server.has_speakable(""))
        self.assertFalse(server.has_speakable(None))


class HistoryStoreTest(unittest.TestCase):
    """历史记录必须能落盘，否则清一次浏览器缓存就全丢。"""

    def test_clean_items_drops_malformed_rows(self):
        items = server.clean_history_items([
            {"text": "苹果", "sb": "chinese", "name": "第一单元", "time": 1},
            {"text": "   "},
            {"text": "ok", "sb": "unknown"},
            {"text": "x", "mn": {"k": "v", "bad": 1}},
            "junk",
            None,
        ])
        # 存活的是：苹果、ok（栏目非法回落）、x（非字符串释义被丢）
        self.assertEqual(len(items), 3)
        self.assertEqual([x["text"] for x in items], ["苹果", "ok", "x"])
        self.assertEqual(items[1]["sb"], "chinese", "非法栏目回落到语文")
        self.assertEqual(items[2]["mn"], {"k": "v"}, "只保留字符串释义，丢弃 bad")

    def test_clean_items_rejects_non_list(self):
        self.assertIsNone(server.clean_history_items({"a": 1}))
        self.assertIsNone(server.clean_history_items("text"))

    def test_payload_empty_list_means_clear(self):
        items, err = server.history_payload_items([])
        self.assertIsNone(err)
        self.assertEqual(items, [], "显式送 [] 才是清空")

    def test_payload_all_invalid_is_rejected_not_cleared(self):
        # 曾经：全非法 -> 清洗成 [] -> 覆盖服务器历史（一次畸形 POST 就清空数据）
        self.assertIsNone(server.history_payload_items(None)[0])
        self.assertIsNone(server.history_payload_items("oops")[0])
        items, err = server.history_payload_items([{"name": "无正文"}, {"text": "  "}])
        self.assertIsNone(items)
        self.assertTrue(err)

    def test_payload_valid_rows_pass_through(self):
        items, err = server.history_payload_items([{"text": "苹果", "name": "第一单元"}])
        self.assertIsNone(err)
        self.assertEqual(items[0]["text"], "苹果")

    def test_name_and_text_are_bounded(self):
        items = server.clean_history_items([{"text": "长" * 30000, "name": "名" * 100}])
        self.assertEqual(len(items[0]["text"]), 20000)
        self.assertEqual(len(items[0]["name"]), 40)

    def test_item_cap(self):
        many = [{"text": "w%d" % i} for i in range(6000)]
        self.assertEqual(len(server.clean_history_items(many)), server.HISTORY_MAX_ITEMS)

    def test_save_then_load_roundtrip(self):
        import tempfile
        old = server.HISTORY_PATH
        with tempfile.TemporaryDirectory() as tmp:
            server.HISTORY_PATH = os.path.join(tmp, "history.json")
            try:
                self.assertEqual(server.history_load(), [], "文件不存在时返回空列表")
                data = [{"name": "a", "sb": "chinese", "text": "苹果", "mn": {}, "time": 1}]
                self.assertTrue(server.history_save(data))
                self.assertEqual(server.history_load(), data)
                with open(server.HISTORY_PATH, encoding="utf-8") as fh:
                    self.assertIn("苹果", fh.read(), "落盘时保留中文，不转义")
            finally:
                server.HISTORY_PATH = old

    def test_corrupt_file_does_not_crash(self):
        import tempfile
        old = server.HISTORY_PATH
        with tempfile.TemporaryDirectory() as tmp:
            server.HISTORY_PATH = os.path.join(tmp, "history.json")
            try:
                with open(server.HISTORY_PATH, "w", encoding="utf-8") as fh:
                    fh.write("{not json")
                self.assertEqual(server.history_load(), [])
            finally:
                server.HISTORY_PATH = old


class TtsSourceTest(unittest.TestCase):
    """Speech quality regressions: the dictionary source reads word by word."""

    def test_mp3_detection(self):
        self.assertTrue(server._is_mp3(b"ID3" + b"\x00" * 600))
        self.assertTrue(server._is_mp3(b"\xff\xfb" + b"\x00" * 600))
        self.assertFalse(server._is_mp3(b"{\"error\": 1" + b" " * 600))
        self.assertFalse(server._is_mp3(b"ID3" + b"\x00" * 10))

    def test_neural_voice_preferred_over_http_sources(self):
        calls = []

        def fake_edge(text, voice):
            calls.append(("edge", text, voice))
            return b"ID3" + b"\x00" * 800

        def no_http(*a, **k):
            calls.append(("http",))
            raise AssertionError("不应回退到 HTTP 音源")

        with mock.patch.object(server, "_tts_edge", fake_edge), \
             mock.patch.object(server.urllib.request, "urlopen", no_http):
            out = server._fetch_tts("乐趣", "zh-CN")
        self.assertTrue(server._is_mp3(out))
        self.assertEqual(calls, [("edge", "乐趣", server.EDGE_VOICE_ZH)])

    def test_falls_back_to_google_when_neural_unavailable(self):
        seen = []

        class Resp:
            def __init__(self, data):
                self._d = data
            def read(self):
                return self._d
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False

        def fake_urlopen(req, timeout=None):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            seen.append(url)
            if "translate.google" in url:
                return Resp(b"\xff\xfb" + b"\x00" * 900)
            raise AssertionError("Google 可用时不该再试其他源")

        with mock.patch.object(server, "_tts_edge", lambda *a: None), \
             mock.patch.object(server.urllib.request, "urlopen", fake_urlopen):
            out = server._fetch_tts("乐趣", "zh-CN")
        self.assertTrue(server._is_mp3(out))
        self.assertEqual(len(seen), 1)
        self.assertIn("translate.google", seen[0])

    def test_english_uses_english_voice(self):
        used = []

        def fake_edge(text, voice):
            used.append(voice)
            return b"ID3" + b"\x00" * 800

        with mock.patch.object(server, "_tts_edge", fake_edge):
            server._fetch_tts("apple", "en-US")
            server._fetch_tts("乐趣", "zh-CN")

        self.assertEqual(used, [server.EDGE_VOICE_EN, server.EDGE_VOICE_ZH])

    def test_synth_retries_once_before_giving_up(self):
        """首次建立连接常是最慢的一次，重试能避免整词降级换音色。"""
        attempts = []

        class FakeCommunicate:
            def __init__(self, text, voice):
                pass

            def stream(self):
                attempts.append(1)
                if len(attempts) == 1:
                    async def boom():
                        raise TimeoutError("slow first connect")
                        yield  # pragma: no cover
                    return boom()

                async def ok():
                    yield {"type": "audio", "data": b"\xff\xfb" + b"\x00" * 700}

                return ok()

        fake_mod = type("M", (), {"Communicate": FakeCommunicate})
        with mock.patch.object(server, "_edge_tts_module", lambda: fake_mod):
            out = server._tts_edge("乐趣", server.EDGE_VOICE_ZH)
        self.assertTrue(server._is_mp3(out))
        self.assertEqual(len(attempts), 2, "第一次失败后应重试一次再放弃")

    def test_degraded_audio_gets_short_ttl(self):
        key = ("unit-test", "zh-CN", "降级样本")
        server._tts_cache_set(key, b"ID3" + b"\x00" * 800, server.TTS_DEGRADED_TTL)
        base = time.time()
        with mock.patch.object(server.time, "time", lambda: base + server.TTS_DEGRADED_TTL - 5):
            self.assertIsNotNone(server._tts_cache_get(key), "10 分钟内仍可用")
        with mock.patch.object(server.time, "time", lambda: base + server.TTS_DEGRADED_TTL + 5):
            self.assertIsNone(server._tts_cache_get(key), "过期后应重新合成以便换回原音色")

    def test_normal_audio_keeps_long_ttl(self):
        key = ("unit-test", "zh-CN", "正常样本")
        server._tts_cache_set(key, b"ID3" + b"\x00" * 800)
        base = time.time()
        with mock.patch.object(server.time, "time", lambda: base + 86400):
            self.assertIsNotNone(server._tts_cache_get(key), "首选音源结果应长期缓存")

    def test_source_is_recorded_per_synthesis(self):
        with mock.patch.object(server, "_tts_edge", lambda *a: b"ID3" + b"\x00" * 800):
            server._fetch_tts("乐趣", "zh-CN")
        self.assertEqual(server._source_of_last_synthesis(), "edge")

    def test_cache_key_includes_engine_tag(self):
        self.assertTrue(server.TTS_ENGINE_TAG)
        import inspect
        src = inspect.getsource(server.DictationHandler.handle_tts)
        self.assertIn("TTS_ENGINE_TAG", src, "缓存键必须带引擎标记，否则换引擎后仍发旧音色")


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
