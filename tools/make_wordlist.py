#!/usr/bin/env python3
"""Build wordlist.txt used by the offline spelling checker.

The spell checker wants ~100k plain English words. Instead of committing a
104k-line data file, regenerate it from the system word list:

    sudo apt install wamerican      # Debian/Ubuntu (provides american-english)
    python3 tools/make_wordlist.py

On macOS /usr/share/dict/words works too; it is larger, so entries are
normalised to lowercase ASCII words (plus apostrophes).
"""

import argparse
import os
import re
import sys

CANDIDATES = [
    "/usr/share/dict/american-english",
    "/usr/share/dict/words",
    "/opt/homebrew/share/dict/words",
    "/usr/local/share/dict/words",
]
OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "wordlist.txt")
WORD_RE = re.compile(r"^[A-Za-z][A-Za-z'\-]{1,23}$")


def read(path, strict):
    words = set()
    with open(path, encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            w = line.strip()
            if not w or w.startswith("#"):
                continue
            if strict:
                if WORD_RE.match(w):
                    words.add(w)
                    words.add(w.lower())
            else:
                words.add(w)
    return words


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="src", action="append", default=[], help="word list file")
    args = ap.parse_args()

    sources = args.src or [p for p in CANDIDATES if os.path.isfile(p)]
    if not sources:
        sys.exit("no word list found; install wamerican or pass --from PATH")

    # A distro word list is used verbatim (it is already the right shape);
    # anything else is normalised so the checker stays predictable.
    if len(sources) == 1 and sources[0] == CANDIDATES[0]:
        with open(sources[0], encoding="utf-8") as src, open(OUT, "w", encoding="utf-8") as dst:
            dst.write(src.read())
        total = sum(1 for _ in open(OUT, encoding="utf-8", errors="ignore"))
    else:
        words = set()
        for path in sources:
            words |= read(path, strict=True)
        with open(OUT, "w", encoding="utf-8") as dst:
            for w in sorted(words, key=lambda x: (x.lower(), x)):
                dst.write(w + "\n")
        total = len(words)

    print("wrote %s (%d entries) from %s" % (OUT, total, ", ".join(sources)))


if __name__ == "__main__":
    main()
