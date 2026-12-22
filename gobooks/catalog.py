"""Git-friendly JSON store for the Go book catalog, with de-duplication and merging."""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
import unicodedata

from .kana import roman_key, to_romaji
from typing import Any, Dict, List, Optional

DATA_DIR = os.environ.get("GOBOOKS_DATA_DIR", os.path.join(os.path.dirname(os.path.dirname(__file__)), "data"))
CATALOG_PATH = os.path.join(DATA_DIR, "catalog.json")
EXCLUDED_PATH = os.path.join(DATA_DIR, "excluded.json")

# Other games that libraries sometimes file under "Go (Game)". A title matching this is rejected unless the
# title also names Go itself (e.g. Lasker's "Go and Go-Moku" stays).
OTHER_GAMES = re.compile(
    r"go-?moku|gomoku|renju|gobang|five[- ]in[- ]a[- ]row|五目並べ|(?<![让讓])五子棋|wu ?zi ?qi|連珠|连珠|오목|"
    r"shogi|將棋|将棋|象棋|xiang ?qi|janggi|장기|chess|mah-?jong|麻将|麻雀|backgammon|othello|reversi|checkers|draughts",
    re.I)
GO_IN_TITLE = re.compile(r"\bgo\b|weiqi|wei qi|wei-chi|baduk|paduk|\bigo\b|囲碁|围棋|圍棋|바둑", re.I)


def other_game_title(title: str) -> bool:
    """True if the title is about another game and doesn't also name Go."""
    if not OTHER_GAMES.search(title or ""):
        return False
    return not GO_IN_TITLE.search(OTHER_GAMES.sub(" ", title))

# Fields an agent or harvester may set on a book. Anything else is ignored.
BOOK_FIELDS = [
    "title", "subtitle", "original_title", "authors", "translators", "language",
    "publisher", "year", "edition", "isbn13", "isbn10", "format", "pages", "series",
    "topics", "level", "in_print", "description", "summary", "summary_basis", "notes",
    "title_reading", "author_readings", "list_price", "kind", "relevance",
]
LIST_FIELDS = {"authors", "translators", "topics", "author_readings"}

OFFER_FIELDS = ["seller", "url", "price", "currency", "condition", "format", "availability", "notes"]

LEVELS = {"beginner", "kyu", "dan", "pro", "all", "unknown"}


def today() -> str:
    return _dt.date.today().isoformat()


def norm_text(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "").lower()
    s = re.sub(r"[\s\-_:;,.!?'\"()\[\]/&]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def isbn_to_13(isbn: str) -> Optional[str]:
    d = re.sub(r"[^0-9Xx]", "", isbn or "").upper()
    if len(d) == 13 and d.isdigit():
        return d
    if len(d) == 10:
        core = "978" + d[:9]
        total = sum((1 if i % 2 == 0 else 3) * int(c) for i, c in enumerate(core))
        return core + str((10 - total % 10) % 10)
    return None


# Catalog uses MARC / ISO 639-2/B three-letter codes (what Open Library uses).
_LANG = {
    "en": "eng", "english": "eng", "ja": "jpn", "japanese": "jpn", "zh": "chi", "chinese": "chi", "zho": "chi",
    "ko": "kor", "korean": "kor", "de": "ger", "german": "ger", "deu": "ger", "fr": "fre", "french": "fre",
    "fra": "fre", "es": "spa", "spanish": "spa", "ru": "rus", "russian": "rus", "it": "ita", "italian": "ita",
    "nl": "dut", "dutch": "dut", "nld": "dut", "pl": "pol", "polish": "pol", "cs": "cze", "czech": "cze",
    "ces": "cze", "cmn": "chi", "pt": "por", "portuguese": "por", "sv": "swe", "swedish": "swe", "hu": "hun",
    "hungarian": "hun", "ro": "rum", "romanian": "rum", "ron": "rum", "uk": "ukr", "ukrainian": "ukr",
    "vi": "vie", "vietnamese": "vie", "th": "tha", "fi": "fin", "da": "dan", "no": "nor", "he": "heb",
    "tr": "tur", "id": "ind", "eo": "epo", "esperanto": "epo", "sk": "slo", "slk": "slo", "sl": "slv",
    "hr": "hrv", "sr": "srp", "bg": "bul", "lt": "lit", "lv": "lav", "el": "gre", "ell": "gre",
}


def norm_lang(s: str) -> str:
    s = (s or "").strip().lower()
    if s in _LANG:
        return _LANG[s]
    if len(s) == 3:
        return s
    return _LANG.get(s.split()[0], "und") if s else "und"


def surname(author: str) -> str:
    parts = norm_text(author).split()
    return parts[-1] if parts else ""


_NUMWORDS = {"one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7",
             "eight": "8", "nine": "9", "ten": "10", "i": "1", "ii": "2", "iii": "3", "iv": "4", "v": "5"}


def title_key(title: str) -> str:
    """Normalized title: no parentheticals, no leading article, 'Volume One'/'Vol. 1' -> 'v1'."""
    t = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", title or "")
    t = norm_text(t)
    t = re.sub(r"^(the|a|an) ", "", t)
    t = re.sub(r"\b(?:volume|vol|book|part|no)\s+(\w+)\b", lambda m: "v" + _NUMWORDS.get(m.group(1), m.group(1)), t)
    return t


def author_tokens(authors: List[str]) -> set:
    return {w for a in authors or [] for w in norm_text(a).split() if len(w) > 1}


def roman_title_keys(b: Dict[str, Any]) -> List[str]:
    """Loose romanized keys for a title (and its kana reading), for matching Japanese books across catalogs."""
    keys = []
    t = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", b.get("title") or "")
    if re.search(r"[a-zA-Z]", t):
        keys.append(roman_key(t))
    if b.get("title_reading"):
        keys.append(roman_key(to_romaji(b["title_reading"])))
    return [k for k in keys if len(k) >= 4]


def roman_author_tokens(b: Dict[str, Any]) -> set:
    names = list(b.get("author_readings") or []) + [a for a in b.get("authors") or [] if re.search(r"[a-zA-Z]", a)]
    toks = set()
    for n in names:
        for piece in re.split(r"[,\s・]+", to_romaji(n)):
            k = roman_key(piece)
            if len(k) >= 2 and not k.isdigit():
                toks.add(k)
    return toks


def book_key(title: str, authors: List[str], language: str = "") -> str:
    """Fallback identity when there is no ISBN: normalized title + first author surname + language."""
    t = title_key(title)
    # Author name tokens sorted, so "Kano Yoshinori", "Yoshinori Kano" and "Kano, Yoshinori" match.
    a = " ".join(sorted(norm_text(authors[0]).split())) if authors else ""
    raw = f"{t}|{a}|{(language or '').lower()[:2]}"
    return "k-" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


class Catalog:
    def __init__(self, path: str = CATALOG_PATH):
        self.path = path
        self.books: Dict[str, Dict[str, Any]] = {}
        self.isbn_index: Dict[str, str] = {}
        self.key_index: Dict[str, str] = {}
        self.title_index: Dict[str, List[str]] = {}
        self.roman_index: Dict[str, List[str]] = {}
        self.excluded: List[Dict[str, Any]] = []
        self.excluded_keys: set = set()
        if os.path.exists(EXCLUDED_PATH) and path == CATALOG_PATH:
            with open(EXCLUDED_PATH, encoding="utf-8") as f:
                for e in json.load(f):
                    self._remember_exclusion(e)
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                for b in json.load(f).get("books", []):
                    self._index(b)
                    self.books[b["id"]] = b

    # ------------------------------------------------------------------ indexing
    def _index(self, b: Dict[str, Any]) -> None:
        for isbn in filter(None, [b.get("isbn13"), isbn_to_13(b.get("isbn10") or "")]):
            self.isbn_index[isbn] = b["id"]
        self.key_index[book_key(b.get("title", ""), b.get("authors", []), b.get("language", ""))] = b["id"]
        ids = self.title_index.setdefault(title_key(b.get("title", "")), [])
        if b["id"] not in ids:
            ids.append(b["id"])
        for rk in roman_title_keys(b):
            ids = self.roman_index.setdefault(rk, [])
            if b["id"] not in ids:
                ids.append(b["id"])

    def find(self, rec: Dict[str, Any]) -> Optional[str]:
        for isbn in filter(None, [isbn_to_13(rec.get("isbn13") or ""), isbn_to_13(rec.get("isbn10") or "")]):
            if isbn in self.isbn_index:
                return self.isbn_index[isbn]
        k = book_key(rec.get("title", ""), rec.get("authors") or [], rec.get("language", ""))
        if k in self.key_index:
            return self.key_index[k]
        # Fuzzy: same normalized title, and author/language compatible (a missing value matches anything).
        lang = norm_lang(rec["language"]) if rec.get("language") else "und"
        mine = author_tokens(rec.get("authors") or [])
        for bid in self.title_index.get(title_key(rec.get("title", "")), []):
            b = self.books.get(bid)
            if not b:
                continue
            theirs = author_tokens(b.get("authors") or [])
            if mine and theirs and not (mine & theirs):
                continue
            if "und" not in (lang, b.get("language", "und")) and lang != b.get("language"):
                continue
            if rec.get("isbn13") and b.get("isbn13") and isbn_to_13(rec["isbn13"]) != b["isbn13"]:
                continue  # different edition
            return bid
        # Romanized match for Japanese titles: kana reading / romaji title, plus romanized author overlap.
        mine_r = roman_author_tokens(rec)
        for rk in roman_title_keys(rec):
            for bid in self.roman_index.get(rk, []):
                b = self.books.get(bid)
                if not b or b.get("language", "und") not in ("jpn", "und", rec.get("language") or "jpn"):
                    continue
                theirs_r = roman_author_tokens(b)
                if not (mine_r and theirs_r and mine_r & theirs_r):
                    continue  # titles alone are too generic ("Igo nyumon") to merge on
                if rec.get("isbn13") and b.get("isbn13") and isbn_to_13(rec["isbn13"]) != b["isbn13"]:
                    continue
                return bid
        return None

    # ------------------------------------------------------------------ exclusions
    @staticmethod
    def _exclusion_keys(rec: Dict[str, Any]) -> List[str]:
        keys = [book_key(rec.get("title", ""), rec.get("authors") or [], rec.get("language", "")),
                "t:" + title_key(rec.get("title", "")) + "|" + " ".join(sorted(author_tokens(rec.get("authors") or [])))]
        isbn = isbn_to_13(rec.get("isbn13") or "") or isbn_to_13(rec.get("isbn10") or "")
        if isbn:
            keys.append("isbn:" + isbn)
        return keys

    def _remember_exclusion(self, e: Dict[str, Any]) -> None:
        self.excluded.append(e)
        self.excluded_keys.update(self._exclusion_keys(e))

    def is_excluded(self, rec: Dict[str, Any]) -> bool:
        return any(k in self.excluded_keys for k in self._exclusion_keys(rec))

    def exclude(self, bid: str, reason: str, by: str) -> None:
        """Remove a book from the catalog and remember it so harvests and the agent don't re-add it."""
        b = self.books.pop(bid)
        self._remember_exclusion({"id": bid, "title": b.get("title"), "authors": b.get("authors", []),
                                  "language": b.get("language"), "isbn13": b.get("isbn13"),
                                  "refs": b.get("refs", {}), "reason": reason, "by": by, "date": today(),
                                  "record": b})
        for idx in (self.isbn_index, self.key_index):
            for k in [k for k, v in idx.items() if v == bid]:
                del idx[k]
        for ids in list(self.title_index.values()) + list(self.roman_index.values()):
            if bid in ids:
                ids.remove(bid)

    def restore(self, query: str) -> List[Dict[str, Any]]:
        """Put excluded entries back, matched by exact id or title substring. Returns the matches; only
        restores when exactly one entry matches (or the query is an exact id)."""
        q = query.strip().lower()
        matches = [e for e in self.excluded if e["id"].lower() == q] or \
                  [e for e in self.excluded if q in (e.get("title") or "").lower()]
        if len(matches) != 1:
            return matches
        e = matches[0]
        self.excluded.remove(e)
        self.excluded_keys = set()
        for other in self.excluded:
            self.excluded_keys.update(self._exclusion_keys(other))
        rec = dict(e.get("record") or {k: e.get(k) for k in ("title", "authors", "language", "isbn13", "refs")})
        srcs = rec.pop("sources", None) or ["restored"]
        res = self.upsert(rec, source=srcs[0])
        b = self.books[res["id"]]
        b["review"] = {"verdict": "go", "by": "user", "date": today()}  # never auto-removed again
        e["restored_id"] = res["id"]
        return [e]

    # ------------------------------------------------------------------ mutation
    def upsert(self, rec: Dict[str, Any], source: str) -> Dict[str, Any]:
        """Add or merge one book. Returns {"id", "status": "added"|"merged"|"rejected", ...}."""
        rec = {k: v for k, v in rec.items() if v not in (None, "", [], {})}
        if not rec.get("title"):
            return {"status": "rejected", "reason": "missing title"}
        if other_game_title(rec["title"]):
            return {"status": "rejected", "reason": "title is about another game (gomoku, chess, shogi, ...), not Go"}
        if self.is_excluded(rec):
            return {"status": "rejected", "reason": "previously excluded as not a Go book"}
        for f in LIST_FIELDS:
            if f in rec and isinstance(rec[f], str):
                rec[f] = [x.strip() for x in re.split(r"[;,]| and ", rec[f]) if x.strip()]
        if rec.get("isbn13") or rec.get("isbn10"):
            rec["isbn13"] = isbn_to_13(rec.get("isbn13") or "") or isbn_to_13(rec.get("isbn10") or "")
            if not rec["isbn13"]:
                rec.pop("isbn13")
        if "language" in rec:
            rec["language"] = norm_lang(str(rec["language"]))
        if "year" in rec:
            m = re.search(r"\d{4}", str(rec["year"]))
            if m:
                rec["year"] = int(m.group())
            else:
                rec.pop("year")
        if rec.get("level") and rec["level"] not in LEVELS:
            rec["level"] = "unknown"

        existing_id = self.find(rec)
        if existing_id:
            b = self.books[existing_id]
            changed = []
            for f in BOOK_FIELDS:
                if f not in rec:
                    continue
                if f in LIST_FIELDS:
                    merged = list(dict.fromkeys((b.get(f) or []) + list(rec[f])))
                    if merged != (b.get(f) or []):
                        b[f] = merged
                        changed.append(f)
                elif not b.get(f) or (f == "language" and b.get(f) == "und"):
                    if b.get(f) != rec[f]:
                        b[f] = rec[f]
                        changed.append(f)
            offers_added = self._add_offers(b, rec.get("offers") or [])
            refs_added = self._add_refs(b, rec.get("refs") or {})
            if source not in b["sources"]:
                b["sources"].append(source)
            if changed or offers_added or refs_added:
                b["updated"] = today()
            self._index(b)
            return {"id": b["id"], "status": "merged", "fields_filled": changed, "offers_added": offers_added}

        bid = "isbn-" + rec["isbn13"] if rec.get("isbn13") else book_key(rec["title"], rec.get("authors") or [], rec.get("language", ""))
        b: Dict[str, Any] = {"id": bid}
        for f in BOOK_FIELDS:
            if f in rec:
                b[f] = rec[f]
        b.setdefault("authors", [])
        b.setdefault("language", "und")
        b["offers"] = []
        b["refs"] = {}
        b["sources"] = [source]
        b["first_seen"] = b["updated"] = today()
        self._add_offers(b, rec.get("offers") or [])
        self._add_refs(b, rec.get("refs") or {})
        self.books[bid] = b
        self._index(b)
        return {"id": bid, "status": "added", "offers_added": len(b["offers"])}

    def _add_offers(self, b: Dict[str, Any], offers: List[Dict[str, Any]]) -> int:
        added = 0
        for o in offers:
            o = {k: o[k] for k in OFFER_FIELDS if o.get(k) not in (None, "")}
            if not (o.get("seller") or o.get("url")):
                continue
            o["checked"] = today()
            # Replace an older offer from the same seller+url+condition; otherwise append.
            same = [i for i, x in enumerate(b["offers"])
                    if x.get("url") == o.get("url") and x.get("seller") == o.get("seller")
                    and x.get("condition") == o.get("condition")]
            if same:
                b["offers"][same[0]] = o
            else:
                b["offers"].append(o)
                added += 1
        return added

    @staticmethod
    def _add_refs(b: Dict[str, Any], refs: Dict[str, str]) -> int:
        n = 0
        for k, v in refs.items():
            if v and b["refs"].get(k) != v:
                b["refs"][k] = v
                n += 1
        return n

    def rebuild(self) -> int:
        """Re-merge every record through upsert (collapses duplicates after matching rules improve)."""
        old = sorted(self.books.values(), key=lambda b: (not b.get("isbn13"), b.get("first_seen", ""), b["id"]))
        self.books, self.isbn_index, self.key_index, self.title_index, self.roman_index = {}, {}, {}, {}, {}
        for b in old:
            srcs = b.get("sources") or ["unknown"]
            res = self.upsert(dict(b), source=srcs[0])
            nb = self.books[res["id"]]
            for s_ in srcs[1:]:
                if s_ not in nb["sources"]:
                    nb["sources"].append(s_)
            nb["first_seen"] = min(nb.get("first_seen", "9999"), b.get("first_seen", "9999"))
        return len(old) - len(self.books)

    # ------------------------------------------------------------------ queries
    def search(self, query: str, limit: int = 10) -> List[Dict[str, Any]]:
        q = norm_text(query)
        isbn = isbn_to_13(query)
        out = []
        for b in self.books.values():
            hay = norm_text(" ".join([b.get("title", ""), b.get("subtitle", ""), b.get("original_title", ""),
                                      " ".join(b.get("authors", []))]))
            if (isbn and b.get("isbn13") == isbn) or all(w in hay for w in q.split()):
                out.append(self.brief(b))
                if len(out) >= limit:
                    break
        return out

    @staticmethod
    def brief(b: Dict[str, Any]) -> Dict[str, Any]:
        return {"id": b["id"], "title": b.get("title"), "authors": b.get("authors"), "language": b.get("language"),
                "year": b.get("year"), "isbn13": b.get("isbn13"), "n_offers": len(b.get("offers", []))}

    def stats(self) -> Dict[str, Any]:
        langs: Dict[str, int] = {}
        for b in self.books.values():
            langs[b.get("language", "und")] = langs.get(b.get("language", "und"), 0) + 1
        return {
            "books": len(self.books),
            "with_offers": sum(1 for b in self.books.values() if b.get("offers")),
            "with_price": sum(1 for b in self.books.values() if any(o.get("price") for o in b.get("offers", []))),
            "relevant_to_play": sum(1 for b in self.books.values() if b.get("relevance") != "not_relevant"),
            "by_language": dict(sorted(langs.items(), key=lambda x: -x[1])),
        }

    def save(self) -> None:
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        books = sorted(self.books.values(), key=lambda b: (b.get("language") != "eng", norm_text(b.get("title", ""))))
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"generated": today(), "count": len(books), "books": books}, f, ensure_ascii=False, indent=1, sort_keys=True)
            f.write("\n")
        os.replace(tmp, self.path)
        if self.path == CATALOG_PATH:
            with open(EXCLUDED_PATH, "w", encoding="utf-8") as f:
                json.dump(sorted(self.excluded, key=lambda e: e["id"]), f, ensure_ascii=False, indent=1)
                f.write("\n")
