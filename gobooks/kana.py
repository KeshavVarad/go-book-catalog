"""Katakana/hiragana -> Hepburn-ish romaji, plus a loose 'roman key' for matching romanized titles across catalogs.

Used to match NDL/CiNii records (Japanese script + kana reading) against Open Library records that only carry
romanized titles such as "Igo kakugenshū".
"""
from __future__ import annotations

import re
import unicodedata

_BASE = {
    "ア": "a", "イ": "i", "ウ": "u", "エ": "e", "オ": "o",
    "カ": "ka", "キ": "ki", "ク": "ku", "ケ": "ke", "コ": "ko", "ガ": "ga", "ギ": "gi", "グ": "gu", "ゲ": "ge", "ゴ": "go",
    "サ": "sa", "シ": "shi", "ス": "su", "セ": "se", "ソ": "so", "ザ": "za", "ジ": "ji", "ズ": "zu", "ゼ": "ze", "ゾ": "zo",
    "タ": "ta", "チ": "chi", "ツ": "tsu", "テ": "te", "ト": "to", "ダ": "da", "ヂ": "ji", "ヅ": "zu", "デ": "de", "ド": "do",
    "ナ": "na", "ニ": "ni", "ヌ": "nu", "ネ": "ne", "ノ": "no",
    "ハ": "ha", "ヒ": "hi", "フ": "fu", "ヘ": "he", "ホ": "ho", "バ": "ba", "ビ": "bi", "ブ": "bu", "ベ": "be", "ボ": "bo",
    "パ": "pa", "ピ": "pi", "プ": "pu", "ペ": "pe", "ポ": "po",
    "マ": "ma", "ミ": "mi", "ム": "mu", "メ": "me", "モ": "mo", "ヤ": "ya", "ユ": "yu", "ヨ": "yo",
    "ラ": "ra", "リ": "ri", "ル": "ru", "レ": "re", "ロ": "ro", "ワ": "wa", "ヰ": "i", "ヱ": "e", "ヲ": "o", "ン": "n",
    "ヴ": "vu", "ァ": "a", "ィ": "i", "ゥ": "u", "ェ": "e", "ォ": "o",
}
_YOON = {"ャ": "ya", "ュ": "yu", "ョ": "yo"}


def to_romaji(s: str) -> str:
    """Convert kana (katakana or hiragana) to romaji; other characters pass through."""
    s = unicodedata.normalize("NFKC", s or "")
    # hiragana -> katakana
    s = "".join(chr(ord(c) + 0x60) if "ぁ" <= c <= "ゖ" else c for c in s)
    out, i = [], 0
    while i < len(s):
        c = s[i]
        nxt = s[i + 1] if i + 1 < len(s) else ""
        if c == "ッ":  # geminate the next consonant
            r = _BASE.get(nxt, "")
            out.append(r[0] if r and r[0] not in "aiueon" else "")
        elif c == "ー":  # long vowel: repeat previous vowel
            prev = out[-1][-1] if out and out[-1] else ""
            out.append(prev if prev in "aiueo" else "")
        elif nxt in _YOON and c in _BASE:
            stem = _BASE[c][:-1]  # キ+ャ -> ki -> k + ya ; シ+ャ -> shi -> sh + a
            y = _YOON[nxt]
            out.append(stem + (y[1:] if stem.endswith(("sh", "ch", "j")) else y))
            i += 1
        else:
            out.append(_BASE.get(c, c))
        i += 1
    return "".join(out)


def roman_key(s: str) -> str:
    """Loose key: no diacritics, no spaces/punctuation, long vowels collapsed (kakugenshū == kakugenshuu)."""
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    s = re.sub(r"[^a-z0-9]", "", s)
    s = re.sub(r"ou|oo", "o", s)
    s = re.sub(r"uu", "u", s)
    s = re.sub(r"aa", "a", s)
    s = re.sub(r"ii", "i", s)
    s = re.sub(r"m(?=[bpm])", "n", s)  # old Hepburn "shimpo" == modern "shinpo"
    return s
