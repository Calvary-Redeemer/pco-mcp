"""Find and compare Bible passages written the way people actually type them.

The preaching schedule says "Genesis 4.17-5.32", Planning Center says "Genesis 4:17–5:32",
and both mean the same thing. `passage_key` reduces a passage to one comparable form:
"." becomes ":", every kind of dash becomes "-", spaces and capitals are dropped.
"""
from __future__ import annotations

import re

_BOOKS = [
    "Genesis", "Exodus", "Leviticus", "Numbers", "Deuteronomy", "Joshua", "Judges", "Ruth",
    "1 Samuel", "2 Samuel", "1 Kings", "2 Kings", "1 Chronicles", "2 Chronicles", "Ezra",
    "Nehemiah", "Esther", "Job", "Psalms", "Psalm", "Proverbs", "Ecclesiastes",
    "Song of Solomon", "Song of Songs", "Isaiah", "Jeremiah", "Lamentations", "Ezekiel",
    "Daniel", "Hosea", "Joel", "Amos", "Obadiah", "Jonah", "Micah", "Nahum", "Habakkuk",
    "Zephaniah", "Haggai", "Zechariah", "Malachi",
    "Matthew", "Mark", "Luke", "John", "Acts", "Romans", "1 Corinthians", "2 Corinthians",
    "Galatians", "Ephesians", "Philippians", "Colossians", "1 Thessalonians",
    "2 Thessalonians", "1 Timothy", "2 Timothy", "Titus", "Philemon", "Hebrews", "James",
    "1 Peter", "2 Peter", "1 John", "2 John", "3 John", "Jude", "Revelation",
]
_DASHES = "-‐‑‒–—−"
# Longest names first, so "1 John" wins over "John" and "Song of Solomon" over nothing.
_BOOK_PATTERN = "|".join(
    re.escape(b).replace(r"\ ", r"\s*") for b in sorted(_BOOKS, key=len, reverse=True)
)
_REFERENCE = re.compile(
    rf"(?<![A-Za-z0-9])(?P<book>{_BOOK_PATTERN})\s+"
    rf"(?P<ref>\d+(?:[.:]\d+)?(?:\s*[{_DASHES}]\s*\d+(?:[.:]\d+)?)?)",
    re.IGNORECASE,
)


def find_passage(text: str | None) -> str | None:
    """Return the first Bible reference in `text` as typed ("Isaiah 9.1-7"), or None.

    Works anywhere in the text, so both 'Genesis 4.17-5.32: "Seeds Of Sin & Hope"' and
    'Advent Week 1: Isaiah 9.1-7 - Rejoicing' are handled. A bare book name with no chapter
    ("One Off", "Hebrews") is not a passage.
    """
    match = _REFERENCE.search(text or "")
    return match.group(0).strip() if match else None


def passage_key(text: str | None) -> str | None:
    """Reduce the first passage in `text` to a comparable form, e.g. "genesis4:17-5:32"."""
    match = _REFERENCE.search(text or "")
    if not match:
        return None
    book = re.sub(r"\s+", "", match.group("book")).lower()
    book = "psalm" if book == "psalms" else "songofsolomon" if book == "songofsongs" else book
    ref = re.sub(r"\s+", "", match.group("ref")).replace(".", ":")
    ref = re.sub(f"[{_DASHES}]", "-", ref)
    return f"{book}{ref}"


def mixed_reference(text: str | None) -> str | None:
    """Return the chapter-and-verse part of the first passage in `text` if it is written two ways.

    "Genesis 4:17-5.32" gives "4:17-5.32"; "Genesis 4:17-5:32" and "Genesis 4.17-5.32" give
    None. `passage_key` treats all three as the same passage, which is right for comparing
    systems and wrong for a title people will read, so this is checked separately.
    """
    match = _REFERENCE.search(text or "")
    if not match:
        return None
    ref = match.group("ref").strip()
    return ref if ":" in ref and "." in ref else None


def with_colons(passage: str) -> str:
    """Write a passage the way plan titles do: "Isaiah 9.1-7" becomes "Isaiah 9:1-7"."""
    return re.sub(r"(?<=\d)\.(?=\d)", ":", passage)


_REF_PARTS = re.compile(r"^(\d+)(?::(\d+))?(?:-(\d+)(?::(\d+))?)?$")


def _book_and_ref(key: str) -> tuple[str, str] | None:
    match = re.match(r"^(.*?[a-z])(\d.*)$", key)
    return (match.group(1), match.group(2)) if match else None


def _whole_chapter_holds(chapter_key: str, other_key: str) -> bool:
    """True when `chapter_key` is a whole chapter ("isaiah11") and `other_key` lies inside it
    ("isaiah11:1-16", "isaiah11:3"). A chapter range ("isaiah11-12") is not inside one chapter."""
    a, b = _book_and_ref(chapter_key), _book_and_ref(other_key)
    if not a or not b or a[0] != b[0]:
        return False
    whole, inside = _REF_PARTS.match(a[1]), _REF_PARTS.match(b[1])
    if not whole or not inside or whole.group(2) or whole.group(3):
        return False                    # the first one isn't a bare chapter
    chapter = whole.group(1)
    start_chapter, start_verse, end, end_verse = inside.groups()
    if start_chapter != chapter or not start_verse:
        return False
    if end is None or end_verse is None:
        return True                     # "11:3" or "11:1-16": verses of the same chapter
    return end == chapter               # "11:1-11:16"


def same_or_whole_chapter(a: str | None, b: str | None) -> bool:
    """True when both texts hold a passage and they are the same, or one is a whole chapter
    and the other lies inside it: "Isaiah 11" and "Isaiah 11:1-16" agree. People write the
    chapter on its own when the sermon covers it, so that is not a difference worth a post, and
    it must never be a reason to rewrite a listing that gives the verses."""
    key_a, key_b = passage_key(a), passage_key(b)
    if key_a is None or key_b is None:
        return False
    return key_a == key_b or _whole_chapter_holds(key_a, key_b) or _whole_chapter_holds(key_b, key_a)


def drop_label(title: str | None) -> str:
    """Drop a leading label part from a title with three or more parts separated by bars.

    "Advent Week 2 | Isaiah 11 | The Reign of the Messiah in Righteousness" becomes
    "Isaiah 11 | The Reign of the Messiah in Righteousness". Only when the first part holds no
    Bible passage and the second does, so "Genesis 4:17-5:32 | Seeds of Sin & Hope" and a
    sermon item ("Passage | Title | Preacher") are left as they are.
    """
    title = (title or "").strip()
    parts = [part.strip() for part in title.split("|")]
    if len(parts) >= 3 and not find_passage(parts[0]) and find_passage(parts[1]):
        return " | ".join(parts[1:])
    return title


def same_passage(a: str | None, b: str | None) -> bool:
    """True when both texts contain a passage and the passages are the same."""
    key_a, key_b = passage_key(a), passage_key(b)
    return key_a is not None and key_a == key_b
