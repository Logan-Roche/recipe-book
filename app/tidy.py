"""Formatting-only cleanups: they change how a recipe looks, never what it says.

None of these make a recipe "my version" (CLAUDE.md: abbreviations and
shorthand don't count). Nothing here converts units or changes an amount.
"""

import re

FRACTIONS = {
    "1/2": "½", "1/3": "⅓", "2/3": "⅔", "1/4": "¼", "3/4": "¾",
    "1/5": "⅕", "2/5": "⅖", "3/5": "⅗", "4/5": "⅘", "1/6": "⅙", "5/6": "⅚",
    "1/8": "⅛", "3/8": "⅜", "5/8": "⅝", "7/8": "⅞",
}

# Whole word only, so "T" (sometimes tablespoon) and words like "teaspoonful"
# are left alone rather than guessed at.
UNITS = [
    (re.compile(r"\b(?:tablespoons?|tbsps?|tbs)\b\.?", re.IGNORECASE), "tbsp"),
    (re.compile(r"\b(?:teaspoons?|tsps?)\b\.?", re.IGNORECASE), "tsp"),
]

# "1 1/2" -> "1½", "1/2" -> "½". Not part of a longer number or date like 2/21/2015.
MIXED = re.compile(r"(?<![\d/])(\d+) (\d)/(\d)(?![\d/])")
SIMPLE = re.compile(r"(?<![\d/])(\d)/(\d)(?![\d/])")


def _fractions(s: str) -> str:
    s = MIXED.sub(lambda m: m[1] + FRACTIONS.get(f"{m[2]}/{m[3]}", f" {m[2]}/{m[3]}"), s)
    return SIMPLE.sub(lambda m: FRACTIONS.get(f"{m[1]}/{m[2]}", m[0]), s)


def _units(s: str) -> str:
    for pattern, short in UNITS:
        s = pattern.sub(short, s)
    return s


def text(s: str) -> str:
    """For step text and other prose."""
    return _units(_fractions(s.strip()))


def ingredient(s: str) -> str:
    """Like text(), and drops a trailing period (the book mixes both)."""
    s = text(s)
    return s[:-1].rstrip() if s.endswith(".") and not s.endswith("..") else s
