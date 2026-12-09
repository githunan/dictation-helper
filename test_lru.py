#!/usr/bin/env python3
"""LRU cache tests. Run: python3 -m unittest -v test_lru"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from lru import LRUCache  # noqa: E402


class LRUTest(unittest.TestCase):
    def test_keeps_recent_entries(self):
        c = LRUCache(3)
        for k in "abc":
            c.set(k, k.upper())
        c.get("a")            # touch a -> b is now the coldest
        c.set("d", "D")
        self.assertEqual(len(c), 3)
        self.assertIsNone(c.get("b"))
        self.assertEqual(c.get("a"), "A")
        self.assertEqual(c.get("d"), "D")

    def test_get_default(self):
        c = LRUCache(2)
        self.assertIsNone(c.get(("missing", "key")))
        self.assertEqual(c.get("x", "fallback"), "fallback")

    def test_contains(self):
        c = LRUCache(2)
        c.set("k", 0)          # falsy value must still count as present
        self.assertIn("k", c)
        self.assertNotIn("nope", c)

    def test_maxsize_floor(self):
        c = LRUCache(0)
        c.set("a", 1)
        c.set("b", 2)
        self.assertEqual(len(c), 1)

    def test_clear(self):
        c = LRUCache(2)
        c.set("a", 1)
        c.clear()
        self.assertEqual(len(c), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
