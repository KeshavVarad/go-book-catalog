"""Deterministic, LLM-free harvesters for structured bibliographic APIs (cheap bulk coverage)."""
from __future__ import annotations

import os
import re
from typing import Any, Dict, Iterable, List

from .catalog import Catalog
from .web import http_get

# Subject / keyword queries per language. Open Library uses MARC subject headings.
OPENLIBRARY_QUERIES = [
    'subject:"go (game)"',
    'subject:"go (game) -- problems, exercises, etc"',
    'subject:"wei qi"',
    'subject:"weiqi"',
    'subject:"baduk"',
    'subject:"囲碁"',
    'subject:"围棋"',
    'subject:"바둑"',
    'subject:"go (spiel)"',
    'subject:"go (jeu)"',
    'title:tsumego',
    'title:joseki',
    'title:fuseki',
    'title:baduk',
    'title:weiqi',
]

# Words that show up in false positives for "go" subjects (chess books, programming, etc.).
NEGATIVE = re.compile(r"\b(chess|golang|go programming|programming language|kubernetes|pok[eé]mon|go-?kart|go-go)\b", re.I)
# Titles may use loose terms ("Igo ...", "Go for beginners"); subjects must name the game explicitly, because
# e.g. Japanese "igo" (以後, "after") appears in many unrelated history subject headings.
TITLE_POSITIVE = re.compile(r"(\bgo\b|baduk|paduk|weiqi|wei-?chi|wei qi|^igo|\bigo\b|tsumego|tsume-go|joseki|jōseki|fuseki|"
                            r"囲碁|围棋|圍棋|바둑|碁|go-spiel|jeu de go|tesuji|hikaru)", re.I)
SUBJECT_POSITIVE = re.compile(r"(go \(game\)|go \(spiel\)|go \(jeu\)|weiqi|wei qi|baduk|囲碁|围棋|圍棋|바둑|tsumego|joseki|"
                              r"jeu de go|game of go)", re.I)

OL_FIELDS = ("key,title,subtitle,author_name,language,isbn,first_publish_year,publisher,number_of_pages_median,"
             "subject,edition_count,ebook_access")


def _is_go_book(doc: Dict[str, Any]) -> bool:
    title = " ".join([doc.get("title", ""), doc.get("subtitle", "")])
    if NEGATIVE.search(title):
        return False
    return bool(SUBJECT_POSITIVE.search(" | ".join(doc.get("subject") or [])) or TITLE_POSITIVE.search(title))


def _pick_isbn(isbns: List[str]) -> Dict[str, str]:
    i13 = next((i for i in isbns if len(i) == 13), None)
    i10 = next((i for i in isbns if len(i) == 10), None)
    return {k: v for k, v in (("isbn13", i13), ("isbn10", i10)) if v}


def openlibrary(catalog: Catalog, max_pages: int = 20, log=print) -> Dict[str, int]:
    added = merged = skipped = 0
    for q in OPENLIBRARY_QUERIES:
        for page in range(1, max_pages + 1):
            try:
                r = http_get("https://openlibrary.org/search.json",
                             params={"q": q, "fields": OL_FIELDS, "limit": 100, "page": page}, check_robots=False)
            except Exception as e:  # noqa: BLE001 - keep harvesting other queries
                log(f"  openlibrary {q!r} p{page}: {e}")
                break
            docs = r.json().get("docs", [])
            for d in docs:
                if not _is_go_book(d):
                    skipped += 1
                    continue
                langs = d.get("language") or ["und"]
                rec = {
                    "title": d.get("title"),
                    "subtitle": d.get("subtitle"),
                    "authors": d.get("author_name") or [],
                    "language": "eng" if "eng" in langs else langs[0],
                    "year": d.get("first_publish_year"),
                    "publisher": (d.get("publisher") or [None])[0],
                    "pages": d.get("number_of_pages_median"),
                    "refs": {"openlibrary": "https://openlibrary.org" + d["key"]},
                    **_pick_isbn(d.get("isbn") or []),
                }
                if d.get("ebook_access") in ("public", "borrowable"):
                    rec["offers"] = [{"seller": "Open Library / Internet Archive", "url": rec["refs"]["openlibrary"],
                                      "price": 0, "currency": "USD", "format": "ebook",
                                      "availability": "free to read" if d["ebook_access"] == "public" else "borrow"}]
                res = catalog.upsert(rec, source="openlibrary")
                added += res["status"] == "added"
                merged += res["status"] == "merged"
            log(f"  openlibrary {q!r} page {page}: {len(docs)} docs")
            if len(docs) < 100:
                break
    return {"added": added, "merged": merged, "skipped_non_go": skipped}


GOOGLE_QUERIES = ['subject:"Go (Game)"', "baduk", "weiqi", "tsumego", "joseki", "intitle:go+game+strategy",
                  "囲碁", "围棋", "바둑"]


def google_books(catalog: Catalog, log=print) -> Dict[str, int]:
    """Needs GOOGLE_BOOKS_API_KEY (keyless quota is shared and usually exhausted)."""
    key = os.environ.get("GOOGLE_BOOKS_API_KEY")
    if not key:
        log("  google books: GOOGLE_BOOKS_API_KEY not set, skipping")
        return {"added": 0, "merged": 0}
    added = merged = 0
    for q in GOOGLE_QUERIES:
        for start in range(0, 400, 40):
            try:
                r = http_get("https://www.googleapis.com/books/v1/volumes", check_robots=False,
                             params={"q": q, "startIndex": start, "maxResults": 40, "key": key, "printType": "books"})
            except Exception as e:  # noqa: BLE001
                log(f"  google {q!r} @{start}: {e}")
                break
            items = r.json().get("items", [])
            for it in items:
                v = it.get("volumeInfo", {})
                doc = {"title": v.get("title", ""), "subtitle": v.get("subtitle", ""),
                       "subject": (v.get("categories") or []) + [v.get("description", "")[:300]]}
                if not _is_go_book(doc):
                    continue
                ids = {x["type"]: x["identifier"] for x in v.get("industryIdentifiers", [])}
                sale = it.get("saleInfo", {})
                offers = []
                if sale.get("listPrice"):
                    offers.append({"seller": "Google Play Books", "url": sale.get("buyLink") or v.get("infoLink"),
                                   "price": sale["listPrice"].get("amount"), "currency": sale["listPrice"].get("currencyCode"),
                                   "format": "ebook"})
                rec = {"title": v.get("title"), "subtitle": v.get("subtitle"), "authors": v.get("authors") or [],
                       "language": v.get("language"), "publisher": v.get("publisher"),
                       "year": (v.get("publishedDate") or "")[:4] or None, "pages": v.get("pageCount"),
                       "description": (v.get("description") or "")[:600], "isbn13": ids.get("ISBN_13"),
                       "isbn10": ids.get("ISBN_10"), "refs": {"google_books": v.get("infoLink")}, "offers": offers}
                res = catalog.upsert(rec, source="google_books")
                added += res["status"] == "added"
                merged += res["status"] == "merged"
            if len(items) < 40:
                break
        log(f"  google {q!r}: done")
    return {"added": added, "merged": merged}


def run_all(catalog: Catalog, log=print) -> Dict[str, Any]:
    from .libraries import cinii, ndl
    out = {"openlibrary": openlibrary(catalog, log=log), "google_books": google_books(catalog, log=log),
           "ndl": ndl(catalog, log=log), "cinii": cinii(catalog, log=log)}
    catalog.save()
    return out
