#!/usr/bin/env python3
"""Tiny LRU cache shared by the poem and spelling stores.

Both used "clear everything when full", which turns a full cache into a burst
of回源请求 (the exact moment you least want it). This keeps the hot entries.
"""

from collections import OrderedDict
import threading


class LRUCache:
    def __init__(self, maxsize=1024):
        self.maxsize = max(1, int(maxsize))
        self._data = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key, default=None):
        with self._lock:
            if key not in self._data:
                return default
            self._data.move_to_end(key)
            return self._data[key]

    def __contains__(self, key):
        return self.get(key, _MISS) is not _MISS

    def set(self, key, value):
        with self._lock:
            self._data[key] = value
            self._data.move_to_end(key)
            while len(self._data) > self.maxsize:
                self._data.popitem(last=False)

    def __len__(self):
        with self._lock:
            return len(self._data)

    def clear(self):
        with self._lock:
            self._data.clear()


_MISS = object()
