#!/usr/bin/env python3
"""Offline English spell checking for the dictation helper.

The word list ships with the app (``wordlist.txt``); system dictionaries are
only a fallback. Everything runs locally, because "is this word spelled
wrong?" must not depend on a translation service -- that is exactly how the
old behaviour went wrong: machine translation happily returned a Chinese
gloss for "aple" ("平均功率激光实验") and for "banan" ("巴南区").

Suggestion ranking combines Damerau-Levenshtein distance, an insertion /
deletion bias (children miss letters far more often than they add them) and a
character-bigram language model built from the word list itself, so that
"hello" outranks "helot". A confidence gate keeps the hint quiet when the
evidence is weak: a questionable suggestion is worse than none.
"""

import logging
import math
import os
import re

from lru import LRUCache

WORD_RE = re.compile(r"^[a-z][a-z'\-]{0,59}$")

# The shipped list is American English; without these rules "colour" and
# "realise" would be reported as misspelled.
BRITISH_RULES = (
    ("isation", "ization"),
    ("ising", "izing"),
    ("ise", "ize"),
    ("yse", "yze"),
    ("our", "or"),
    ("re", "er"),      # centre / fibre / calibre -> center / fiber / caliber
    ("ogue", "og"),
    ("ence", "ense"),
    ("lled", "led"),
    ("lling", "ling"),
    ("ller", "ler"),
    ("mme", "m"),
    ("ae", "e"),
    ("oe", "e"),
)

STATUS_OK = "ok"
STATUS_TYPO = "typo"
STATUS_UNKNOWN = "unknown"

# Legitimate words absent from the American SCOWL list but used in the school
# English children actually study (British / international forms, common
# abbreviations). Reporting these as typos would be the worst failure mode.
EXTRA_WORDS = {
    "aluminium",
    "aeroplane",
    "cheque",
    "dreamt",
    "jewellery",
    "kerb",
    "manoeuvre",
    "maths",
    "pyjamas",
    "sms",
}

# Missing letters read as "typing too fast"; extra letters as "double tap".
_INS_BONUS = 1.2
_DEL_BONUS = 0.8


def _dl_distance(a, b, maxd):
    """Damerau-Levenshtein distance with early exit above ``maxd``.

    A transposition (recieve -> receive) counts as one edit, which is what a
    child expects: swapping two letters is a single mistake.
    """
    la, lb = len(a), len(b)
    if abs(la - lb) > maxd:
        return maxd + 1
    prev2 = None
    prev = list(range(lb + 1))
    for i in range(1, la + 1):
        cur = [i] + [0] * lb
        row_min = i
        ai = a[i - 1]
        for j in range(1, lb + 1):
            cost = 0 if ai == b[j - 1] else 1
            v = prev[j] + 1
            if cur[j - 1] + 1 < v:
                v = cur[j - 1] + 1
            if prev[j - 1] + cost < v:
                v = prev[j - 1] + cost
            if (prev2 is not None and i > 1 and j > 1
                    and ai == b[j - 2] and a[i - 2] == b[j - 1]):
                if prev2[j - 2] + 1 < v:
                    v = prev2[j - 2] + 1
            cur[j] = v
            if v < row_min:
                row_min = v
        if row_min > maxd:
            return maxd + 1
        prev2, prev = prev, cur
    d = prev[lb]
    return d if d <= maxd else maxd + 1


def british_variants(word):
    """American candidates for a British spelling: colour -> color."""
    out = []
    for a, b in BRITISH_RULES:
        if a in word:
            out.append(word.replace(a, b))
    return out


def _is_subsequence(short, long):
    it = iter(long)
    return all(ch in it for ch in short)


class SpellChecker:
    """Existence check plus ranked, confidence-gated suggestions."""

    DEFAULT_PATHS = (
        "/usr/share/dict/american-english",
        "/usr/share/dict/words",
        "/usr/share/dict/english",
    )

    def __init__(self, path=None):
        self.words = set()
        self.path = None
        self._by_len = {}
        self._bigram = {}
        self._bigram_total = 0
        self._bg_floor = -6.0
        self._bg_cache = {}
        self._cache = LRUCache(4096)
        candidates = [path] if path else []
        candidates.extend(self.DEFAULT_PATHS)
        for p in candidates:
            if p and os.path.isfile(p):
                try:
                    self._load(p)
                    self.path = p
                    break
                except OSError:
                    continue

    def _load(self, path):
        words = set()
        with open(path, "r", encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                w = line.strip().lower()
                if w and WORD_RE.match(w):
                    words.add(w)
        self.words = words
        by_len = {}
        for w in words:
            # Possessives ("tomato's") are valid but never the intended answer.
            if "'" in w:
                continue
            by_len.setdefault(len(w), []).append(w)
        self._by_len = by_len

    # -- language model --------------------------------------------------
    def _ensure_bigram(self):
        if self._bigram or not self.words:
            return
        counts = {}
        total = 0
        for words in self._by_len.values():
            for w in words:
                s = "^" + w + "$"
                for i in range(len(s) - 1):
                    bg = s[i:i + 2]
                    counts[bg] = counts.get(bg, 0) + 1
                    total += 1
        self._bigram = {k: math.log10(v / total) for k, v in counts.items()} if total else {}
        self._bigram_total = total
        self._bg_floor = math.log10(0.4 / total) if total else -6.0

    def _bg_score(self, word):
        hit = self._bg_cache.get(word)
        if hit is not None:
            return hit
        self._ensure_bigram()
        s = "^" + word + "$"
        if not self._bigram:
            self._bg_cache[word] = 0.0
            return 0.0
        total = 0.0
        for i in range(len(s) - 1):
            total += self._bigram.get(s[i:i + 2], self._bg_floor)
        score = total / max(1, len(s) - 1)
        self._bg_cache[word] = score
        return score

    # -- existence -------------------------------------------------------
    @staticmethod
    def _in_dict(word, words):
        return word in words or word in EXTRA_WORDS

    def is_known(self, word):
        if self._in_dict(word, self.words):
            return True
        if any(self._in_dict(v, self.words) for v in british_variants(word)):
            return True
        if "'" in word:
            if word.endswith("n't") and len(word) > 3:
                base = word[:-3]
            else:
                base = word.split("'")[0]
            if base and (self._in_dict(base, self.words)
                         or any(self._in_dict(v, self.words) for v in british_variants(base))):
                return True
        if "-" in word:
            parts = [p for p in word.split("-") if p]
            if parts and all(
                self._in_dict(p, self.words)
                or any(self._in_dict(v, self.words) for v in british_variants(p))
                for p in parts
            ):
                return True
        return False

    # -- suggestions -----------------------------------------------------
    def suggest(self, word, limit=3):
        w = word.lower()
        n = len(w)
        if n < 3 or n > 40:
            return []
        maxd = 1 if n <= 4 else (2 if n <= 8 else 3)
        pool = []
        for length in range(max(1, n - maxd), n + maxd + 1):
            pool.extend(self._by_len.get(length, ()))
        # Same opening letter keeps suggestions plausible ("study", not "sturdy")
        # and bounds the work to a few thousand candidates.
        same_head = [c for c in pool if c[0] == w[0]]
        return self._rank(w, same_head, maxd, limit)

    def _rank(self, w, pool, maxd, limit):
        scored = []
        for cand in pool:
            d = _dl_distance(w, cand, maxd)
            if d > maxd:
                continue
            if _is_subsequence(w, cand):
                eff = d - _INS_BONUS
            elif _is_subsequence(cand, w):
                eff = d - _DEL_BONUS
            else:
                eff = float(d)
            prefix = 0
            for x, y in zip(w, cand):
                if x != y:
                    break
                prefix += 1
            scored.append((
                round(eff, 3), abs(len(cand) - len(w)), -prefix,
                -round(self._bg_score(cand), 4), cand,
            ))
        scored.sort()
        out = []
        for item in scored:
            cand = item[-1]
            if not self._confident(w, cand, maxd):
                continue
            out.append(cand)
            if len(out) >= limit:
                break
        return out

    @staticmethod
    def _confident(word, cand, maxd):
        """Reject weak matches; a wrong "did you mean" is worse than none."""
        d = _dl_distance(word, cand, maxd)
        if d <= 1:
            return True
        prefix = 0
        for x, y in zip(word, cand):
            if x != y:
                break
            prefix += 1
        if d == 2:
            return len(word) >= 5 and prefix >= 2
        return d == 3 and len(word) >= 8 and prefix >= 3

    # -- public ----------------------------------------------------------
    @staticmethod
    def _copy(res):
        # Callers may mutate the returned list; never hand out the cached one.
        return {
            "status": res["status"],
            "suggestion": res["suggestion"],
            "suggestions": list(res.get("suggestions") or []),
        }

    def check(self, word):
        raw = str(word or "").strip()
        key = raw.lower().strip("'\".,!?;:()[]{}").strip()
        if not key:
            return {"status": STATUS_OK, "suggestion": "", "suggestions": []}
        cached = self._cache.get(key)
        if cached is not None:
            return self._copy(cached)
        result = self._classify(raw, key)
        self._cache.set(key, self._copy(result))
        return result

    def _classify(self, raw, key):
        ok = {"status": STATUS_OK, "suggestion": "", "suggestions": []}
        # Numbers, symbols, mixed scripts: nothing to judge, never nag the user.
        if not self.words or not WORD_RE.match(key):
            return ok
        if len(key) <= 2:
            return ok
        # Short all-caps tokens are acronyms (CET, PPT, USA) as often as typos.
        if raw.isupper() and len(raw) <= 5:
            return ok
        if self.is_known(key):
            return ok
        suggestions = self.suggest(key)
        if suggestions:
            return {
                "status": STATUS_TYPO,
                "suggestion": suggestions[0],
                "suggestions": suggestions,
            }
        return {"status": STATUS_UNKNOWN, "suggestion": "", "suggestions": []}
