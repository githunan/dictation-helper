#!/usr/bin/env python3
"""Spell-checker regression tests. Run: python3 -m unittest -v test_spell"""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import spellcheck  # noqa: E402
from spellcheck import SpellChecker, _dl_distance  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
WORDLIST = os.path.join(HERE, "wordlist.txt")


class DistanceTest(unittest.TestCase):
    def test_single_edit(self):
        self.assertEqual(_dl_distance("aple", "apple", 2), 1)
        self.assertEqual(_dl_distance("cat", "cut", 2), 1)

    def test_transposition_counts_once(self):
        self.assertEqual(_dl_distance("recieve", "receive", 2), 1)

    def test_band_rejects_far_apart(self):
        self.assertEqual(_dl_distance("cat", "elephant", 2), 3)
        self.assertEqual(_dl_distance("a", "abcdefgh", 2), 3)


@unittest.skipUnless(os.path.isfile(WORDLIST), "wordlist.txt missing")
class WordListTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sc = SpellChecker(WORDLIST)

    def test_dictionary_loaded(self):
        self.assertGreater(len(self.sc.words), 50000)
        self.assertEqual(self.sc.path, WORDLIST)

    def test_common_words_are_ok(self):
        for w in ["apple", "pencil", "yesterday", "chinese", "tom", "hamburger", "ok"]:
            self.assertEqual(self.sc.check(w)["status"], spellcheck.STATUS_OK, w)

    def test_british_spellings_are_ok(self):
        for w in ["colour", "realise", "centre", "dialogue", "analysed",
                  "theatre", "fibre", "calibre", "defence", "travelled",
                  "favourite", "programme", "encyclopaedia", "manoeuvre"]:
            self.assertEqual(self.sc.check(w)["status"], spellcheck.STATUS_OK, w)

    def test_supplemented_words_are_ok(self):
        for w in ["maths", "aeroplane", "pyjamas", "jewellery", "cheque",
                  "kerb", "aluminium", "dreamt", "sms", "whilst", "learnt"]:
            self.assertEqual(self.sc.check(w)["status"], spellcheck.STATUS_OK, w)

    def test_compounds_and_contractions_are_ok(self):
        for w in ["well-known", "don't", "isn't", "apple's", "can't"]:
            self.assertEqual(self.sc.check(w)["status"], spellcheck.STATUS_OK, w)

    def test_acronyms_and_short_tokens_are_ok(self):
        for w in ["USA", "PPT", "CET", "I", "a", "go"]:
            self.assertEqual(self.sc.check(w)["status"], spellcheck.STATUS_OK, w)

    def test_mixed_content_is_never_flagged(self):
        for w in ["CET4", "2024", "3.14", "苹果", "", "   ", "@#%"]:
            self.assertEqual(self.sc.check(w)["status"], spellcheck.STATUS_OK, repr(w))

    def test_typos_get_the_right_suggestion(self):
        cases = {
            "aple": "apple",
            "recieve": "receive",
            "beleive": "believe",
            "studdy": "study",
            "banan": "banana",
            "enviroment": "environment",
            "definately": "definitely",
            "seperate": "separate",
            "becuase": "because",
            "freind": "friend",
            "tomatos": "tomatoes",
            "quesion": "question",
            "togther": "together",
            "rember": "remember",
            "yestarday": "yesterday",
            "pencel": "pencil",
            "accross": "across",
            "libary": "library",
        }
        for typo, want in cases.items():
            res = self.sc.check(typo)
            self.assertEqual(res["status"], spellcheck.STATUS_TYPO, typo)
            self.assertIn(want, res["suggestions"][:3], f"{typo} -> {res['suggestions']}")
            self.assertEqual(res["suggestion"], res["suggestions"][0])

    def test_school_vocabulary_is_never_flagged(self):
        words = ("bike kite cake duck frog grape juice lion monkey nurse orange "
                 "peach queen rabbit snake tiger umbrella violin water yellow zebra "
                 "football basketball playground keyboard mobile phone internet "
                 "homework classroom teacher student english music science sunday "
                 "breakfast dinner vegetable potato carrot banana pear watermelon "
                 "elephant giraffe panda dolphin butterfly squirrel turtle penguin "
                 "airport station hospital library museum restaurant supermarket "
                 "camera computer television radio fridge bookshelf wardrobe cupboard "
                 "beautiful interesting difficult important delicious wonderful "
                 "exciting boring swim jump climb dance sing draw read write listen "
                 "happy angry tired hungry thirsty afraid excited proud shy brave")
        flagged = [w for w in words.split()
                   if self.sc.check(w)["status"] != spellcheck.STATUS_OK]
        self.assertEqual(flagged, [])

    def test_unknown_names_stay_quiet(self):
        for w in ["xiaomi", "zhaoyang", "qwertyuiopasd"]:
            res = self.sc.check(w)
            self.assertNotEqual(res["status"], spellcheck.STATUS_TYPO, w)
            self.assertEqual(res["suggestions"], [])

    def test_possessives_never_suggested(self):
        for w in ["tomatos", "pencel", "windo"]:
            for cand in self.sc.check(w)["suggestions"]:
                self.assertNotIn("'", cand, f"{w} -> {cand}")

    def test_cache_is_consistent(self):
        first = self.sc.check("aple")
        second = self.sc.check("aple")
        self.assertEqual(first, second)
        first["suggestions"].append("mutated")
        self.assertNotIn("mutated", self.sc.check("aple")["suggestions"])

    def test_batch_is_fast(self):
        words = ["apple", "aple", "recieve", "tomatos", "banan", "studdy",
                 "enviroment", "seperate", "pencil", "window"]
        started = time.monotonic()
        for w in words:
            self.sc.check(w)
        self.assertLess(time.monotonic() - started, 3.0)


class NoWordListTest(unittest.TestCase):
    def test_missing_list_never_nags(self):
        original = SpellChecker.DEFAULT_PATHS
        SpellChecker.DEFAULT_PATHS = ()
        try:
            sc = SpellChecker("/nonexistent/wordlist.txt")
        finally:
            SpellChecker.DEFAULT_PATHS = original
        self.assertEqual(len(sc.words), 0)
        self.assertEqual(sc.check("aple")["status"], spellcheck.STATUS_OK)


if __name__ == "__main__":
    unittest.main(verbosity=2)
