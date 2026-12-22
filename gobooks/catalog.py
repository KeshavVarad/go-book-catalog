"""Git-friendly JSON store for the Go book catalog, with de-duplication and merging."""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
import unicodedata
from typing import Any, Dict, List, Optional

DATA_DIR = os.environ.get("GOBOOKS_DATA_DIR", os.path.join(os.path.dirname(os.path.dirname(__file__)), "data"))
CATALOG_PATH = os.path.join(DATA_DIR, "catalog.json")

# Fields an agent or harvester may set on a book. Anything else is ignored.
BOOK_FIELDS = [
    "title", "subtitle", "original_title", "authors", "translators", "language",
    "publisher", "year", "edition", "isbn13", "isbn10", "format", "pages", "series",
    "topics", "level", "in_print", "description", "notes",
]
LIST_FIELDS = {"authors", "translators", "topics"}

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


def book_key(title: str, authors: List[str], language: str = "") -> str:
    """Fallback identity when there is no ISBN: normalized title + first author surname + language."""
    t = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", title or "")  # drop "(Get Strong at Go Series)" etc.
    t = norm_text(t)
    t = re.sub(r"^(the|a|an) ", "", t)
    t = re.sub(r"\b(volume|vol)\b", "v", t)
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

    def find(self, rec: Dict[str, Any]) -> Optional[str]:
        for isbn in filter(None, [isbn_to_13(rec.get("isbn13") or ""), isbn_to_13(rec.get("isbn10") or "")]):
            if isbn in self.isbn_index:
                return self.isbn_index[isbn]
        k = book_key(rec.get("title", ""), rec.get("authors") or [], rec.get("language", ""))
        return self.key_index.get(k)

    # ------------------------------------------------------------------ mutation
    def upsert(self, rec: Dict[str, Any], source: str) -> Dict[str, Any]:
        """Add or merge one book. Returns {"id", "status": "added"|"merged"|"rejected", ...}."""
        rec = {k: v for k, v in rec.items() if v not in (None, "", [], {})}
        if not rec.get("title"):
            return {"status": "rejected", "reason": "missing title"}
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
                elif not b.get(f):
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
