#!/usr/bin/env python3

import asyncio
import http.server
import concurrent.futures
import json
import sys
import urllib.request
import urllib.parse
import os
import socket
import re
import time
import threading
import traceback
import logging

import poems
import spellcheck

STARTED_AT = time.time()
LOG = logging.getLogger("dictation")
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    datefmt="%H:%M:%S",
)

PORT = 2111
LOOKUP_CACHE = {}
LOOKUP_CACHE_LOCK = threading.Lock()
LOOKUP_CACHE_TTL = 60 * 60
LOOKUP_CACHE_MAX = 200
LOOKUP_MAX_WORKERS = 8
LOOKUP_VARIANTS_LIMIT = 3
LOOKUP_WORD_MAX_LEN = 60
# Bounded outbound concurrency: semaphore must be smaller than the pool,
# otherwise it never throttles anything.
LOOKUP_MAX_OUTBOUND = 4
LOOKUP_EXECUTOR = concurrent.futures.ThreadPoolExecutor(
    max_workers=LOOKUP_MAX_WORKERS, thread_name_prefix="lookup"
)
LOOKUP_SEMAPHORE = threading.Semaphore(LOOKUP_MAX_OUTBOUND)
LOOKUP_STAGE1_TIMEOUT = 6.0
LOOKUP_TOTAL_TIMEOUT = 14.0
STATIC_WHITELIST = {
    "/index.html", "/sw.js", "/manifest.webmanifest",
    "/icon-180.png", "/icon-192.png", "/icon-512.png", "/icon-1024.png",
    "/ciyu.json",
}

# Server-side TTS: real audio files avoid the choppy browser speech synthesis.
TTS_CACHE = {}
TTS_CACHE_LOCK = threading.Lock()
TTS_INFLIGHT = {}
TTS_INFLIGHT_LOCK = threading.Lock()
TTS_CACHE_TTL = 60 * 60 * 24 * 7
TTS_CACHE_MAX = 400
TTS_TEXT_MAX_LEN = 200
TTS_TIMEOUT = 10

# 历史记录落盘：浏览器 localStorage 会被「清除网站数据」或换设备清空，
# 服务器留一份才是真正的持久化。
HISTORY_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "history.json")
HISTORY_LOCK = threading.Lock()
HISTORY_MAX_ITEMS = 5000
HISTORY_MAX_BODY = 8 * 1024 * 1024

# 换引擎后旧音频不能继续发：缓存键带上引擎版本号。
TTS_ENGINE_TAG = "v2"
TTS_SYNTH_TIMEOUT = 6
TTS_SYNTH_RETRY_TIMEOUT = 4
# 降级到备用音源的音频只缓存 10 分钟：edge 恢复后能自动换回同一音色，
# 否则一个词会在 7 天里固定成另一种声音。
TTS_DEGRADED_TTL = 600

# 微软神经语音（可选依赖）：词典发音是逐字等时的机械朗读，两字词固定 0.65s，
# 且对部分词直接失败（「高傲」返回 500），会让同一批听写里混进不同音色。
EDGE_VOICE_ZH = os.environ.get("DICT_TTS_VOICE_ZH", "zh-CN-XiaoxiaoNeural")
EDGE_VOICE_EN = os.environ.get("DICT_TTS_VOICE_EN", "en-US-JennyNeural")
_EDGE_TTS = None  # None=未探测，False=不可用，模块=可用
_TTS_SOURCE = threading.local()
TTS_INFLIGHT_WAIT = 12

# Per-client sliding window; a dictation of 30 words x 2 repeats needs ~60 TTS
# calls in a couple of minutes, so the TTS budget is deliberately generous.
# lookup / tts are one request per word or per line, so their budgets must
# cover a whole batch (200 词查词、100 句 × 3 遍朗读) without ever tripping;
# spell / poem are batch endpoints and need far fewer calls.
RATE_LIMITS = {
    "lookup": (600, 60),
    "spell": (120, 60),
    "poem": (120, 60),
    "tts": (900, 60),
    "history": (180, 60),
}
CONNECTION_TIMEOUT = 15
REQUEST_QUEUE_SIZE = 32

# Local spell checking: no network, so "did you mean ...?" works offline too.
SPELL_MAX_WORDS = 200
SPELL_WORD_MAX_LEN = 60
SPELLER = None
SPELLER_LOCK = threading.Lock()

# Poem lookup by title: local SQLite built by build_poems.py, no network.
POEM_MAX_TITLES = 20
POEM_TITLE_MAX_LEN = 40
POEM_STORE = None
POEM_STORE_LOCK = threading.Lock()


def get_speller():
    global SPELLER
    if SPELLER is None:
        with SPELLER_LOCK:
            if SPELLER is None:
                here = os.path.dirname(os.path.abspath(__file__))
                SPELLER = spellcheck.SpellChecker(os.path.join(here, "wordlist.txt"))
                LOG.info("spell dictionary: %s (%d words)",
                         SPELLER.path or "none", len(SPELLER.words))
    return SPELLER


def get_poem_store():
    global POEM_STORE
    if POEM_STORE is None:
        with POEM_STORE_LOCK:
            if POEM_STORE is None:
                here = os.path.dirname(os.path.abspath(__file__))
                POEM_STORE = poems.PoemStore(os.path.join(here, "poems.db"))
                LOG.info("poem db: %s (%d poems, available=%s)",
                         POEM_STORE.path, POEM_STORE.count, POEM_STORE.available)
    return POEM_STORE


def _log_safe(text, limit=60):
    """Keep control characters out of log lines (log injection)."""
    cleaned = re.sub(r"[\x00-\x1f\x7f]", "", str(text or ""))
    return cleaned[:limit]


HEX2 = re.compile(r"^[0-9A-Fa-f]{2}$")


def query_is_sane(qs):
    """Reject malformed percent escapes.

    parse_qs() decodes "%ZZ" to the literal "%ZZ", so a typo used to be looked
    up as a real word and even produced an outbound request.
    """
    i, n = 0, len(qs or "")
    while i < n:
        if qs[i] == "%":
            if i + 2 >= n or not HEX2.match(qs[i + 1:i + 3]):
                return False
            i += 3
        else:
            i += 1
    return True


def query_decodes_cleanly(query):
    """A legal-looking escape can still be an incomplete UTF-8 sequence
    ("%E4%90"), which decodes to U+FFFD and then gets looked up as a title."""
    try:
        values = urllib.parse.parse_qs(query or "", keep_blank_values=True)
    except Exception:
        return False
    for items in values.values():
        for v in items:
            if "\ufffd" in v:
                return False
    return True


def has_speakable(text):
    """True when the text carries at least one letter, digit or Han character.

    Pure control characters, zero-width spaces and bare punctuation used to
    reach the TTS engine and come back as a short silent clip that the UI then
    played as if it were the word.
    """
    return bool(re.search(r"[0-9A-Za-z\u4e00-\u9fff]", str(text or "")))


def clean_history_items(items, max_items=HISTORY_MAX_ITEMS):
    """Keep only records the page can render; drop anything malformed."""
    if not isinstance(items, list):
        return None
    out = []
    for x in items:
        if len(out) >= max_items:
            break
        if not isinstance(x, dict):
            continue
        text = x.get("text")
        if not isinstance(text, str) or not text.strip():
            continue
        sb = x.get("sb")
        if sb not in ("chinese", "english", "poem"):
            sb = "chinese"
        try:
            ts = int(x.get("time") or 0)
        except (TypeError, ValueError):
            ts = 0
        name = x.get("name")
        name = name[:40] if isinstance(name, str) else ""
        raw_mn = x.get("mn")
        mn = {}
        if isinstance(raw_mn, dict):
            for k, v in list(raw_mn.items())[:20]:
                if isinstance(k, str) and isinstance(v, str):
                    mn[k[:40]] = v[:500]
        out.append({
            "name": name,
            "sb": sb,
            "text": text[:20000],
            "mn": mn,
            "time": ts,
        })
    return out


def history_payload_items(raw_items):
    """Normalise POST /api/history into (items, error); one of them is None.

    ``[]`` is the client saying "clear everything". A *non-empty* list that
    cleans down to nothing is a malformed payload, not a clear request -- if we
    treated it as a clear, one buggy POST would silently wipe the history.
    """
    items = clean_history_items(raw_items)
    if items is None:
        return None, "历史数据格式不正确"
    if not items and raw_items:
        return None, "历史数据格式不正确"
    return items, None


def history_load():
    try:
        with open(HISTORY_PATH, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, list) else []
    except FileNotFoundError:
        return []
    except Exception:
        LOG.warning("history load failed", exc_info=True)
        return []


def history_save(items):
    """Write via temp file + replace so a crash cannot truncate the record."""
    tmp = HISTORY_PATH + ".tmp"
    with HISTORY_LOCK:
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(items, fh, ensure_ascii=False)
            os.replace(tmp, HISTORY_PATH)
            return True
        except Exception:
            LOG.warning("history save failed", exc_info=True)
            try:
                os.remove(tmp)
            except OSError:
                pass
            return False


class RateLimiter:
    """Fixed-window counter per client; enough to stop one client flooding
    the outbound lookup/TTS path, small enough to stay dependency-free."""

    def __init__(self, limits, window=60):
        self.limits = limits
        self.default_window = window
        self._lock = threading.Lock()
        self._hits = {}

    def allow(self, bucket, client, now=None):
        limit, window = self.limits.get(bucket, (0, self.default_window))
        if limit <= 0:
            return True
        now = time.time() if now is None else now
        key = (bucket, client)
        with self._lock:
            count, started = self._hits.get(key, (0, now))
            if now - started >= window:
                count, started = 0, now
            count += 1
            self._hits[key] = (count, started)
            if len(self._hits) > 4096:
                for k in [k for k, v in self._hits.items() if now - v[1] >= window]:
                    self._hits.pop(k, None)
            return count <= limit


RATE_LIMITER = RateLimiter(RATE_LIMITS)


def _lookup_job(fn, name, word, cancel_event):
    """Run one source lookup, throttled and cancellable."""
    if cancel_event.is_set():
        return None
    with LOOKUP_SEMAPHORE:
        if cancel_event.is_set():
            return None
        started = time.monotonic()
        try:
            value = fn(word)
            LOG.info("source=%s word=%s %.2fs ok=%s", name, _log_safe(word),
                     time.monotonic() - started, bool(value))
            return value
        except Exception as e:
            LOG.warning("source=%s word=%s %.2fs error=%s", name, _log_safe(word),
                        time.monotonic() - started, e)
            return None


def _has_chinese(results):
    for _, _, value in results:
        items = value if isinstance(value, list) else [value]
        for item in items:
            if re.search(r"[\u4e00-\u9fff]", str(item or "")):
                return True
    return False


def _harvest_lookup(jobs, deadline, want_chinese=True):
    """Collect results within a shared deadline; cancel queued work on exit."""
    out = []
    remaining = list(jobs)
    while remaining:
        left = deadline - time.monotonic()
        if left <= 0:
            break
        done, pending = concurrent.futures.wait(
            [f for _, _, f in remaining],
            timeout=left,
            return_when=concurrent.futures.FIRST_COMPLETED,
        )
        if not done:
            break
        for w, name, fut in list(remaining):
            if fut not in done:
                continue
            try:
                value = fut.result()
            except Exception:
                value = None
            if value:
                out.append((w, name, value))
        remaining = [(w, name, f) for w, name, f in remaining if f in pending]
        if want_chinese and _has_chinese(out):
            break
    for _, _, fut in remaining:
        fut.cancel()
    return out


class DictationHandler(http.server.SimpleHTTPRequestHandler):

    # A stalled client must not pin a worker thread forever.
    timeout = CONNECTION_TIMEOUT

    def version_string(self):
        # Default leaks "SimpleHTTP/0.6 Python/3.x.y".
        return "dictation"

    def end_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        super().end_headers()

    def client_ip(self):
        return self.client_address[0] if self.client_address else "?"

    def too_many(self, bucket):
        if RATE_LIMITER.allow(bucket, self.client_ip()):
            return False
        self.send_json({"error": "请求过于频繁，请稍后再试"}, code=429)
        return True

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path.startswith("/api/") and (
                not query_is_sane(parsed.query) or not query_decodes_cleanly(parsed.query)):
            self.send_json({"error": "请求参数编码不合法"}, code=400)
            return
        if self.path.startswith("/api/lookup"):
            if self.too_many("lookup"):
                return
            self.handle_lookup()
        elif self.path.startswith("/api/spell"):
            if self.too_many("spell"):
                return
            self.handle_spell_get()
        elif self.path.startswith("/api/poem"):
            if self.too_many("poem"):
                return
            self.handle_poem_get()
        elif self.path.startswith("/api/tts"):
            if self.too_many("tts"):
                return
            self.handle_tts()
        elif self.path.startswith("/api/history"):
            if self.too_many("history"):
                return
            self.handle_history_get()
        elif self.path.startswith("/api/health"):
            self.handle_health()
        elif self.path == "/" or self.path.startswith("/?"):
            self.serve_index()
        elif urllib.parse.urlparse(self.path).path in STATIC_WHITELIST:
            super().do_GET()
        else:
            self.send_error(404)

    def do_POST(self):
        if self.path == "/api/lookup":
            if self.too_many("lookup"):
                return
            try:
                cl = int(self.headers.get("Content-Length", 0))
            except (TypeError, ValueError):
                self.send_json({"error": "请求参数不合法"}, code=400)
                return
            if cl <= 0 or cl > 4096:
                self.send_json({"error": "请求参数不合法"}, code=400)
                return
            body = self.rfile.read(cl)
            try:
                data = json.loads(body)
                w = data.get("word", "")
                self.process_lookup(w)
            except Exception:
                self.send_json({"error": "请求参数错误"}, code=400)
        elif self.path == "/api/spell":
            if self.too_many("spell"):
                return
            try:
                cl = int(self.headers.get("Content-Length", 0))
            except (TypeError, ValueError):
                self.send_json({"error": "请求参数不合法"}, code=400)
                return
            if cl <= 0 or cl > 32768:
                self.send_json({"error": "请求参数不合法"}, code=400)
                return
            try:
                data = json.loads(self.rfile.read(cl))
            except Exception:
                self.send_json({"error": "请求参数错误"}, code=400)
                return
            words = data.get("words") if isinstance(data, dict) else None
            self.process_spell(words)
        elif self.path == "/api/history":
            if self.too_many("history"):
                return
            self.handle_history_post()
        elif self.path == "/api/poem":
            if self.too_many("poem"):
                return
            try:
                cl = int(self.headers.get("Content-Length", 0))
            except (TypeError, ValueError):
                self.send_json({"error": "请求参数不合法"}, code=400)
                return
            if cl <= 0 or cl > 4096:
                self.send_json({"error": "请求参数不合法"}, code=400)
                return
            try:
                data = json.loads(self.rfile.read(cl))
            except Exception:
                self.send_json({"error": "请求参数错误"}, code=400)
                return
            titles = data.get("titles") if isinstance(data, dict) else None
            self.process_poems(titles)
        else:
            self.send_error(404)

    def serve_index(self):
        self.path = "/index.html"
        super().do_GET()

    def handle_lookup(self):
        qs = urllib.parse.urlparse(self.path).query
        p = urllib.parse.parse_qs(qs)
        w = p.get("word", [""])[0]
        self.process_lookup(w)

    def handle_history_get(self):
        items = history_load()
        self.send_json({"items": items, "count": len(items)})

    def handle_history_post(self):
        try:
            cl = int(self.headers.get("Content-Length", 0))
        except (TypeError, ValueError):
            self.send_json({"error": "请求参数不合法"}, code=400)
            return
        if cl <= 0:
            self.send_json({"error": "请求参数不合法"}, code=400)
            return
        if cl > HISTORY_MAX_BODY:
            self.send_json({"error": "历史数据过大"}, code=413)
            return
        try:
            data = json.loads(self.rfile.read(cl))
        except Exception:
            self.send_json({"error": "请求参数错误"}, code=400)
            return
        raw_items = data.get("items") if isinstance(data, dict) else None
        items, err = history_payload_items(raw_items)
        if err:
            self.send_json({"error": err}, code=400)
            return
        if not history_save(items):
            self.send_json({"error": "历史保存失败"}, code=500)
            return
        LOG.info("history saved %d items", len(items))
        self.send_json({"ok": True, "count": len(items)})

    def handle_health(self):
        self.send_json({
            "ok": True,
            "uptime": int(time.time() - STARTED_AT),
            "lookup_cache": len(LOOKUP_CACHE),
            "tts_cache": len(TTS_CACHE),
            "tts_engine": ("edge" if _edge_tts_module() else "http"),
            "lookup_pending": LOOKUP_EXECUTOR._work_queue.qsize(),
            "spell_words": len(get_speller().words),
            "poems": get_poem_store().count,
            "history": len(history_load()),
        })

    def handle_spell_get(self):
        qs = urllib.parse.urlparse(self.path).query
        p = urllib.parse.parse_qs(qs)
        raw = p.get("words", [""])[0]
        words = raw.split(",") if raw else []
        self.process_spell(words)

    def process_spell(self, words):
        if not isinstance(words, list):
            self.send_json({"error": "请求参数不合法"}, code=400)
            return
        speller = get_speller()
        results = {}
        for w in words[:SPELL_MAX_WORDS]:
            if not isinstance(w, str):
                continue
            token = w.strip()
            if not token or len(token) > SPELL_WORD_MAX_LEN:
                continue
            key = token.lower()
            if key in results:
                continue
            results[key] = speller.check(token)
        self.send_json({"results": results, "words": len(speller.words)})

    def handle_poem_get(self):
        qs = urllib.parse.urlparse(self.path).query
        p = urllib.parse.parse_qs(qs)
        title = (p.get("title", [""])[0] or "").strip()
        self.process_poems([title])

    def process_poems(self, titles):
        if not isinstance(titles, list):
            self.send_json({"error": "请求参数不合法"}, code=400)
            return
        store = get_poem_store()
        if not store.available:
            self.send_json({"error": "诗句库未安装", "results": [], "poems": 0}, code=503)
            return
        results = []
        seen = set()
        for t in titles[:POEM_MAX_TITLES]:
            if not isinstance(t, str):
                continue
            title = t.strip()
            if not title or len(title) > POEM_TITLE_MAX_LEN:
                continue
            key = poems.norm_title(title)
            if not key or key in seen:
                continue
            seen.add(key)
            try:
                matches = store.search(title)
            except poems.PoemStoreError:
                LOG.error("poem search failed for %s", _log_safe(title), exc_info=True)
                self.send_json({"error": "诗句库查询失败", "results": [], "poems": store.count}, code=500)
                return
            results.append({"title": title, "matches": matches})
        self.send_json({"results": results, "poems": store.count})

    def process_lookup(self, word):
        word = word.strip().lower()
        if not word:
            self.send_json({"error": "请输入单词"}, code=400)
            return
        if len(word) > LOOKUP_WORD_MAX_LEN:
            self.send_json({"error": "单词过长"}, code=400)
            return

        cached = _lookup_cache_get(word)
        if cached is not None:
            LOG.info("lookup %s -> cache hit", _log_safe(word))
            self.send_json(cached)
            return

        rid = os.urandom(3).hex()
        started = time.monotonic()
        cancel_event = threading.Event()
        LOG.info("[%s] lookup %s start", rid, _log_safe(word))
        try:
            tried = _word_variants(word) or [word]
            sources = (
                (lookup_youdao, "youdao"),
                (lookup_google_translate, "google"),
                (lookup_dictionaryapi, "dictionaryapi"),
            )

            def submit(w):
                return [
                    (w, name, LOOKUP_EXECUTOR.submit(
                        _lookup_job, fn, name, w, cancel_event
                    ))
                    for fn, name in sources
                ]

            # Staged lookup: try the exact word first, expand to morphology
            # variants only if no Chinese meaning was found.
            raw = _harvest_lookup(
                submit(word), time.monotonic() + LOOKUP_STAGE1_TIMEOUT
            )
            if not _has_chinese(raw):
                extra = [w for w in tried if w != word]
                if extra:
                    stage2_budget = max(2.0, LOOKUP_TOTAL_TIMEOUT - LOOKUP_STAGE1_TIMEOUT)
                    raw += _harvest_lookup(
                        [job for w in extra for job in submit(w)],
                        time.monotonic() + stage2_budget,
                    )

            candidates = []
            for w, name, value in raw:
                if isinstance(value, str):
                    candidates.append({"source": name, "meaning": value, "via": w, "order": 0})
                else:
                    # 词典内部义项的先后顺序是「常用→生僻」，保留序号参与排序。
                    for idx, m in enumerate(value):
                        candidates.append({"source": name, "meaning": m, "via": w, "order": idx})

            if not candidates:
                LOG.warning("[%s] lookup %s no result (%.2fs)", rid, _log_safe(word),
                            time.monotonic() - started)
                self.send_json({"word": word, "meaning": "", "error": "未查到释义"}, code=404)
                return

            zh_candidates = [
                c for c in candidates
                if re.search(r"[\u4e00-\u9fff]", c.get("meaning", ""))
            ]
            if zh_candidates:
                candidates = zh_candidates

            ranked = _rank_candidates(candidates)
            best = ranked[0]
            alternatives = []
            seen = set([_meaning_key(best["meaning"])])
            for c in ranked[1:]:
                k = _meaning_key(c["meaning"])
                if not k or k in seen:
                    continue
                alternatives.append(c["meaning"])
                seen.add(k)
                if len(alternatives) >= 3:
                    break
            result = {
                "word": word,
                "meaning": best["meaning"],
                "source": best["source"],
                "via": best.get("via", word),
                "alternatives": alternatives,
            }
            _lookup_cache_set(word, result)
            LOG.info("[%s] lookup %s -> %s via %s (%.2fs)", rid, _log_safe(word),
                     best["source"], best.get("via", word), time.monotonic() - started)
            self.send_json(result)
        except Exception:
            LOG.error("[%s] lookup %s failed", rid, _log_safe(word), exc_info=True)
            self.send_json({"word": word, "meaning": "", "error": "查询失败"}, code=500)
        finally:
            cancel_event.set()

    def handle_tts(self):
        qs = urllib.parse.urlparse(self.path).query
        p = urllib.parse.parse_qs(qs)
        text = (p.get("text", [""])[0] or "").strip()
        lang = (p.get("lang", ["en-US"])[0] or "en-US").strip()
        if not text:
            self.send_json({"error": "empty text"}, code=400)
            return
        if not has_speakable(text):
            self.send_json({"error": "text has nothing to read"}, code=400)
            return
        if len(text) > TTS_TEXT_MAX_LEN:
            self.send_json({"error": "text too long"}, code=400)
            return

        key = (TTS_ENGINE_TAG, lang, text)
        audio = _tts_cache_get(key)
        if audio is None:
            event, leader = _tts_fetch_once(text, lang, key)
            if leader:
                try:
                    fetched = _fetch_tts(text, lang)
                    if fetched:
                        # 备用音源的结果不长期缓存，避免音色被锁死
                        ttl = None if _source_of_last_synthesis() == "edge" else TTS_DEGRADED_TTL
                        _tts_cache_set(key, fetched, ttl)
                finally:
                    with TTS_INFLIGHT_LOCK:
                        TTS_INFLIGHT.pop(key, None)
                    event.set()
            else:
                # Wait for the leader's fetch instead of duplicating it.
                event.wait(timeout=TTS_INFLIGHT_WAIT)
            audio = _tts_cache_get(key)
        if not audio:
            # Frontend falls back to browser TTS when server TTS is unavailable.
            self.send_json({"error": "tts_unavailable"}, code=503)
            return
        self.send_audio(audio)

    def send_audio(self, audio):
        self.send_response(200)
        self.send_header("Content-Type", "audio/mpeg")
        self.send_header("Content-Length", str(len(audio)))
        self.send_header("Cache-Control", "public, max-age=604800")
        self.end_headers()
        try:
            self.wfile.write(audio)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def send_json(self, data, code=200):
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        try:
            self.wfile.write(json.dumps(data, ensure_ascii=False).encode("utf-8"))
        except (BrokenPipeError, ConnectionResetError):
            pass

    def log_message(self, fmt, *args):
        first = str(args[0]) if args else ""
        if "/api/" in first:
            super().log_message(fmt, *args)


def get_local_ip():
    # UDP connect doesn't require internet, but try a local-first fallback so
    # the startup banner never tells users to open 127.0.0.1 on their iPad.
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip.startswith(("192.168.", "10.", "172.16.", "172.17.", "172.18.",
                              "172.19.", "172.2", "172.3")):
                return ip
    except OSError:
        pass
    return "127.0.0.1"


def _http_get_json(url, timeout=8):
    if not url:
        raise ValueError("empty url")
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36",
        "Accept": "application/json,text/plain,*/*",
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="ignore")
        return json.loads(raw)


def _mark_source(name):
    _TTS_SOURCE.name = name


def _source_of_last_synthesis():
    return getattr(_TTS_SOURCE, "name", "http")


def _edge_tts_module():
    """Load edge-tts from ./vendor if present; degrade quietly when missing."""
    global _EDGE_TTS
    if _EDGE_TTS is not None:
        return _EDGE_TTS
    vendor = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor")
    if os.path.isdir(vendor) and vendor not in sys.path:
        sys.path.insert(0, vendor)
    try:
        import edge_tts  # type: ignore
        _EDGE_TTS = edge_tts
    except Exception:
        LOG.info("edge-tts unavailable, falling back to http tts sources")
        _EDGE_TTS = False
    return _EDGE_TTS


def _is_mp3(data):
    return len(data) >= 500 and (data[:3] == b"ID3" or data[:2] in
                                 (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2", b"\xff\xfa"))


def _tts_edge(text, voice):
    """Synthesise with the neural voice; None when unavailable or too slow."""
    mod = _edge_tts_module()
    if not mod:
        return None

    async def synth():
        buf = bytearray()
        async for chunk in mod.Communicate(text, voice).stream():
            if chunk.get("type") == "audio":
                buf.extend(chunk["data"])
        return bytes(buf)

    started = time.monotonic()
    last_error = None
    for attempt, timeout in enumerate((TTS_SYNTH_TIMEOUT, TTS_SYNTH_RETRY_TIMEOUT)):
        try:
            data = asyncio.run(asyncio.wait_for(synth(), timeout=timeout))
        except Exception as e:
            last_error = e
            LOG.warning("edge-tts attempt#%d failed %.2fs: %s (%s)", attempt + 1,
                        time.monotonic() - started, _log_safe(text, 30), e)
            continue
        if not _is_mp3(data):
            last_error = "not audio (%dB)" % len(data)
            LOG.warning("edge-tts attempt#%d returned %dB, not audio: %s",
                        attempt + 1, len(data), _log_safe(text, 30))
            continue
        LOG.info("edge-tts ok %dB %.2fs: %s", len(data), time.monotonic() - started,
                 _log_safe(text, 30))
        return data
    LOG.warning("edge-tts gave up after retry: %s (%s)", _log_safe(text, 30), last_error)
    return None


def _fetch_tts(text, lang):
    """Synthesise MP3, preferring the neural voice and degrading gracefully.

    Source order matters: the youdao dictionary voice reads one character at a
    time at a fixed pace (every two-character word came out at exactly 0.648s)
    and answers 500 for some words, which used to drop a single word of a batch
    onto a different engine - audible as tone jumps inside one dictation.
    """
    q = urllib.parse.quote(text)
    is_zh = (lang or "").lower().startswith("zh")

    edge = _tts_edge(text, EDGE_VOICE_ZH if is_zh else EDGE_VOICE_EN)
    if edge:
        _mark_source("edge")
        return edge

    if is_zh:
        urls = [
            "https://translate.google.com/translate_tts?ie=UTF-8&client=tw-ob&tl=zh-CN&q=" + q,
            "https://dict.youdao.com/dictvoice?le=zh&type=2&audio=" + q,
            "https://fanyi.baidu.com/gettts?lan=zh&spd=5&source=web&text=" + q,
        ]
    else:
        urls = [
            "https://translate.google.com/translate_tts?ie=UTF-8&client=tw-ob&tl=en&q=" + q,
            "https://dict.youdao.com/dictvoice?type=2&audio=" + q,
        ]

    for idx, url in enumerate(urls):
        started = time.monotonic()
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36",
                "Accept": "audio/mpeg,*/*",
            })
            with urllib.request.urlopen(req, timeout=TTS_TIMEOUT) as resp:
                data = resp.read()
            if len(data) < 500:
                LOG.warning("tts source#%d returned %dB (too small): %s", idx, len(data), _log_safe(text, 30))
                continue
            if data[:3] == b"ID3" or data[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2", b"\xff\xfa"):
                LOG.info("tts source#%d ok %dB %.2fs: %s", idx, len(data),
                         time.monotonic() - started, _log_safe(text, 30))
                _mark_source("http")
                return data
            LOG.warning("tts source#%d non-audio payload: %s", idx, _log_safe(text, 30))
        except Exception as e:
            LOG.warning("tts source#%d failed %.2fs: %s", idx,
                        time.monotonic() - started, e)
    return None


def _tts_cache_get(key):
    with TTS_CACHE_LOCK:
        item = TTS_CACHE.get(key)
        if not item:
            return None
        ttl = item[2] if len(item) > 2 else TTS_CACHE_TTL
        if time.time() - item[0] > ttl:
            TTS_CACHE.pop(key, None)
            return None
        return item[1]


def _tts_cache_set(key, audio, ttl=None):
    with TTS_CACHE_LOCK:
        TTS_CACHE[key] = (time.time(), audio, ttl or TTS_CACHE_TTL)
        excess = len(TTS_CACHE) - TTS_CACHE_MAX
        if excess <= 0:
            return
        items = sorted(TTS_CACHE.items(), key=lambda kv: kv[1][0])
        for k, _ in items[:excess]:
            TTS_CACHE.pop(k, None)


def _tts_fetch_once(text, lang, key):
    """Single-flight: concurrent requests for the same key share one fetch."""
    with TTS_INFLIGHT_LOCK:
        event = TTS_INFLIGHT.get(key)
        if event is not None:
            return event, False
        event = threading.Event()
        TTS_INFLIGHT[key] = event
    return event, True


def _clean_meaning(text):
    if not text:
        return ""
    text = text.strip()
    text = re.sub(r"^[a-z]+\.\s*", "", text, flags=re.I)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _extract_youdao_tr(tr):
    out = []
    tv = tr.get("tr")
    if isinstance(tv, list):
        for item in tv:
            if isinstance(item, str):
                out.append(item)
                continue
            if not isinstance(item, dict):
                continue
            lv = item.get("l")
            if isinstance(lv, dict):
                iv = lv.get("i")
                if isinstance(iv, list):
                    out.extend([x for x in iv if isinstance(x, str)])
                elif isinstance(iv, str):
                    out.append(iv)
            elif isinstance(lv, list):
                out.extend([x for x in lv if isinstance(x, str)])
            elif isinstance(lv, str):
                out.append(lv)
    elif isinstance(tv, str):
        out.append(tv)
    return "；".join([_clean_meaning(x) for x in out if _clean_meaning(x)])


def lookup_youdao(word):
    try:
        data = _http_get_json("https://dict.youdao.com/jsonapi?q=" + urllib.parse.quote(word), timeout=8)
    except Exception:
        return []

    out = []
    try:
        words = data.get("ec", {}).get("word", [])
        for w in words:
            for tr in w.get("trs", []):
                t = _extract_youdao_tr(tr)
                if t:
                    out.append(t)
    except Exception:
        pass

    try:
        tran = data.get("fanyi", {}).get("tran", "")
        tran = _clean_meaning(tran)
        if tran:
            out.append(tran)
    except Exception:
        pass

    uniq = []
    seen = set()
    for x in out:
        if x in seen:
            continue
        seen.add(x)
        uniq.append(x)
        if len(uniq) >= 6:
            break
    return uniq


def lookup_google_translate(word):
    # Lightweight fallback, often returns concise Chinese translation.
    try:
        url = (
            "https://translate.googleapis.com/translate_a/single"
            "?client=gtx&sl=en&tl=zh-CN&dt=t&q=" + urllib.parse.quote(word)
        )
        data = _http_get_json(url, timeout=6)
        if not isinstance(data, list) or not data:
            return ""
        segs = data[0]
        if not isinstance(segs, list):
            return ""
        txt = "".join([x[0] for x in segs if isinstance(x, list) and len(x) > 0 and isinstance(x[0], str)])
        return _clean_meaning(txt)
    except Exception:
        return ""


def lookup_dictionaryapi(word):
    # English definition fallback when Chinese sources fail.
    try:
        data = _http_get_json("https://api.dictionaryapi.dev/api/v2/entries/en/" + urllib.parse.quote(word), timeout=8)
    except Exception:
        return []
    if not isinstance(data, list):
        return []

    out = []
    for entry in data[:2]:
        for m in entry.get("meanings", [])[:3]:
            pos = m.get("partOfSpeech", "")
            defs = m.get("definitions", [])
            if not defs:
                continue
            d0 = defs[0].get("definition", "")
            if not d0:
                continue
            d0 = _clean_meaning(d0)
            if not d0:
                continue
            if pos:
                out.append(pos + ". " + d0)
            else:
                out.append(d0)
            if len(out) >= 6:
                return out
    return out


def _meaning_key(text):
    # Normalised key for near-duplicate detection in the alternatives list.
    s = re.sub(r"[\s，,；;。.、!！?？/\\|()（）\[\]【】<>《》'\"’“-]+", "", str(text or "")).lower()
    return s[:24]


def _meaning_score(text, source):
    text = str(text or "")
    zh = len(re.findall(r"[\u4e00-\u9fff]", text))
    en = len(re.findall(r"[A-Za-z]", text))
    # Only a tie-breaker inside the same source+sense slot now: length alone is
    # a bad proxy for "the meaning a child needs".
    score = min(zh, 24) * 3 + min(en, 40) * 0.05 + min(len(text), 50) * 0.05
    if source == "youdao":
        score += 3
    elif source == "google":
        score += 1
    elif source == "dictionaryapi":
        score -= 1.5
    return score


# 词典比机器翻译可信；同一部词典里第 1 个义项就是最常用的那个。
LOOKUP_SOURCE_RANK = {"youdao": 3, "google": 2, "dictionaryapi": 1}


def _rank_candidates(candidates):
    """Best sense first: source rank, then sense index, then length score.

    Ranking by Chinese character count alone picked obscure senses over the
    primary one -- youdao lists "n. 香蕉；香蕉树" then "adj. （非正式…）愚蠢的，
    发狂的" for *banana*, and the longer second line used to win. Dictionary
    order is editorial information, so it outranks verbosity.
    """
    def key(c):
        meaning = c.get("meaning", "")
        source = c.get("source", "")
        return (
            -LOOKUP_SOURCE_RANK.get(source, 0),
            c.get("order", 0),
            -_meaning_score(meaning, source),
        )

    return sorted(candidates or [], key=key)


def _lookup_cache_get(word):
    with LOOKUP_CACHE_LOCK:
        item = LOOKUP_CACHE.get(word)
        if not item:
            return None
        if time.time() - item.get("ts", 0) > LOOKUP_CACHE_TTL:
            LOOKUP_CACHE.pop(word, None)
            return None
        return item.get("data")


def _lookup_cache_set(word, data):
    if not word or not isinstance(data, dict):
        return
    with LOOKUP_CACHE_LOCK:
        LOOKUP_CACHE[word] = {
            "ts": time.time(),
            "data": data,
        }
        excess = len(LOOKUP_CACHE) - LOOKUP_CACHE_MAX
        if excess <= 0:
            return
        items = sorted(LOOKUP_CACHE.items(), key=lambda kv: kv[1].get("ts", 0))
        for k, _ in items[:excess]:
            LOOKUP_CACHE.pop(k, None)


def _word_variants(word):
    # Simple morphology fallback to improve "not found" rate.
    w = (word or "").strip().lower()
    if not w:
        return []
    cands = [w]
    # Only high-confidence morphology variants: bogus stems such as
    # "pies" -> "py" or "boxes" -> "boxe" can return wrong meanings.
    if len(w) > 4 and w.endswith("ies"):
        cands.append(w[:-3] + "y")
    if len(w) > 2 and w.endswith("s") and not w.endswith(("ss", "us", "is")):
        if w.endswith(("ses", "xes", "ches", "shes", "zes")):
            cands.append(w[:-2])
        elif not w.endswith("es"):
            cands.append(w[:-1])
    def _stem_variants(base):
        # doubled consonant (running -> run) is the only reliable stem;
        # appending "e" to a doubled base produces bogus "stoppe".
        if (len(base) > 2 and base[-1] == base[-2]
                and base[-1] not in "aeioulsz"):
            return [base[:-1], base]
        out = []
        if len(base) > 2:
            out.append(base + "e")
        out.append(base)
        return out

    if len(w) > 4 and w.endswith("ing"):
        cands.extend(_stem_variants(w[:-3]))
    if len(w) > 3 and w.endswith("ed"):
        cands.extend(_stem_variants(w[:-2]))
    # de-dup keep order
    out = []
    seen = set()
    for x in cands:
        if not x or x in seen:
            continue
        seen.add(x)
        out.append(x)
    return out[:LOOKUP_VARIANTS_LIMIT]


if __name__ == "__main__":
    os.chdir(os.path.dirname(os.path.abspath(__file__)))
    local_ip = get_local_ip()
    class Server(http.server.ThreadingHTTPServer):
        daemon_threads = True
        request_queue_size = REQUEST_QUEUE_SIZE

    srv = Server(("0.0.0.0", PORT), DictationHandler)

    def _warm_tts():
        """Prime the websocket/TLS path so the first dictation word is not slow."""
        if not _edge_tts_module():
            return
        t0 = time.monotonic()
        if _tts_edge("听写", EDGE_VOICE_ZH):
            LOG.info("tts warmup ok %.2fs", time.monotonic() - t0)
        else:
            LOG.warning("tts warmup failed %.2fs", time.monotonic() - t0)

    threading.Thread(target=_warm_tts, daemon=True).start()
    print("=" * 50)
    print("  听写助手已启动！")
    print("=" * 50)
    print(f"  Mac: http://localhost:{PORT}")
    print(f"  iPad: http://{local_ip}:{PORT}")
    print()
    print("  Ctrl+C 停止")
    print("=" * 50)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print()
        srv.server_close()
