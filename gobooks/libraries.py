"""Harvesters for national/academic library catalogs (no LLM). Japanese first: NDL and CiNii Books.

- NDL Search SRU API: everything the National Diet Library holds classed NDC 795 (囲碁 = Go). ~5,200 books,
  fetched 200 at a time in one pass.
- CiNii Books (Japanese university libraries): keyword search for 囲碁/围棋/圍棋 to list NCIDs, then one detail
  fetch per record, a few hundred per run (progress kept in data/harvest_state.json).
"""
from __future__ import annotations

import json
import os
import re
import time
import xml.etree.ElementTree as ET
from typing import Any, Callable, Dict, List, Optional

from .catalog import DATA_DIR, Catalog, today
from .web import http_get

STATE_PATH = os.path.join(DATA_DIR, "harvest_state.json")

NS = {
    "srw": "http://www.loc.gov/zing/srw/",
    "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "rdfs": "http://www.w3.org/2000/01/rdf-schema#",
    "dc": "http://purl.org/dc/elements/1.1/",
    "dcterms": "http://purl.org/dc/terms/",
    "dcndl": "http://ndl.go.jp/dcndl/terms/",
    "foaf": "http://xmlns.com/foaf/0.1/",
}
CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff]")
ROLE_SUFFIX = re.compile(r"\s*(著|編著|編|編集|編輯|監修|訳|共著|著者|作|述|解説|講述|校訂|撰|輯|画|他)+\s*$")


def _load_state() -> Dict[str, Any]:
    try:
        with open(STATE_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return {}


def _save_state(state: Dict[str, Any]) -> None:
    with open(STATE_PATH, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1, sort_keys=True)
        f.write("\n")


def _person(name: str) -> str:
    """'橋本, 宇太郎, 1907-1994' -> '橋本宇太郎'; 'Bozulich, Richard, 1936-' -> 'Richard Bozulich'."""
    parts = [p.strip() for p in (name or "").split(",") if p.strip() and not re.match(r"^[\d\-?.]+$", p.strip())]
    if not parts:
        return ""
    if len(parts) >= 2:
        if CJK.search(parts[0]):
            return parts[0] + parts[1]
        return f"{parts[1]} {parts[0]}"
    return ROLE_SUFFIX.sub("", parts[0])


def _reading(name: str) -> str:
    """'ハシモト, ウタロウ, 1907-1994' -> 'ハシモト ウタロウ'."""
    return " ".join(p.strip() for p in (name or "").split(",") if p.strip() and not re.search(r"\d", p))


def _split_title(t: str):
    t = re.sub(r"\s+", " ", t or "").strip()
    if " : " in t:
        main, sub = t.split(" : ", 1)
        return main.strip(), sub.strip()
    return t, None


def _year(s: str) -> Optional[int]:
    m = re.search(r"(1[5-9]\d\d|20\d\d)", s or "")
    return int(m.group(1)) if m else None


def _pages(s: str) -> Optional[int]:
    m = re.search(r"(\d+)\s*(p|ページ|頁)", s or "")
    return int(m.group(1)) if m else None


# ----------------------------------------------------------------------------------------------- NDL
def _ndl_record(rdf: ET.Element) -> Optional[Dict[str, Any]]:
    bib = next((b for b in rdf.findall("dcndl:BibResource", NS) if b.find("dcterms:title", NS) is not None), None)
    if bib is None:
        return None
    mtype = bib.find("dcndl:materialType", NS)
    label = (mtype.get(f"{{{NS['rdfs']}}}label") or "") if mtype is not None else ""
    res = (mtype.get(f"{{{NS['rdf']}}}resource") or "") if mtype is not None else ""
    if not (label == "図書" or res.endswith("/Book")):
        return None  # skip periodicals, articles, audio, etc.
    title, subtitle = _split_title(bib.findtext("dcterms:title", "", NS))
    reading = bib.findtext("dc:title/rdf:Description/dcndl:transcription", "", NS)
    authors, readings = [], []
    for ag in bib.findall("dcterms:creator/foaf:Agent", NS):
        n = _person(ag.findtext("foaf:name", "", NS))
        if n:
            authors.append(n)
        r = _reading(ag.findtext("dcndl:transcription", "", NS))
        if r:
            readings.append(r)
    if not authors:
        authors = [ROLE_SUFFIX.sub("", c.text or "").replace(" ", "") for c in bib.findall("dc:creator", NS) if c.text]
    isbn = next((i.text for i in bib.findall("dcterms:identifier", NS)
                 if (i.get(f"{{{NS['rdf']}}}datatype") or "").endswith("ISBN") and i.text), None)
    admin = rdf.find("dcndl:BibAdminResource", NS)
    url = admin.get(f"{{{NS['rdf']}}}about") if admin is not None else None
    price = bib.findtext("dcndl:price", "", NS)
    year = _year(bib.findtext("dcterms:issued", "", NS) or bib.findtext("dcterms:date", "", NS))
    return {
        "title": title, "subtitle": subtitle, "title_reading": reading or None,
        "authors": authors, "author_readings": readings,
        "publisher": bib.findtext("dcterms:publisher/foaf:Agent/foaf:name", None, NS),
        "year": year, "edition": bib.findtext("dcndl:edition", None, NS),
        "series": bib.findtext("dcndl:seriesTitle/rdf:Description/rdf:value", None, NS),
        "language": bib.findtext("dcterms:language", "jpn", NS) or "jpn",
        "isbn13" if isbn and len(re.sub(r"\D", "", isbn)) == 13 else "isbn10": isbn,
        "pages": _pages(bib.findtext("dcterms:extent", "", NS)),
        "list_price": f"{price} ({year})" if price and year else (price or None),
        "refs": {"ndl": url} if url else {},
    }


def _ndl_get(query: str, start: int, count: int, log: Callable[[str], None]) -> Optional[ET.Element]:
    """One SRU request with polite pacing and retries (NDL replies 429 when busy)."""
    for wait in (6, 60, 180, 300):
        time.sleep(wait)
        try:
            r = http_get("https://ndlsearch.ndl.go.jp/api/sru", timeout=90, params={
                "operation": "searchRetrieve", "version": "1.2", "recordSchema": "dcndl", "recordPacking": "xml",
                "maximumRecords": count, "startRecord": start, "query": query})
            root = ET.fromstring(r.content)
        except Exception as e:  # noqa: BLE001
            log(f"  ndl: {e}; retrying")
            continue
        if root.tag == "error":  # throttling: <error><code>429</code> with HTTP 200
            log(f"  ndl: {root.findtext('code')} busy; retrying")
            continue
        msg = root.findtext(".//srw:diagnostic/srw:message", None, {"srw": "http://www.loc.gov/zing/srw/diagnostic/"})
        if msg:
            log(f"  ndl: {msg} for {query!r} @{start}")
            return None
        return root
    return None


NDL_BASE = 'ndc="795" AND dpid="iss-ndl-opac"'
NDL_PAGE_CAP = 500  # SRU refuses startRecord > 500, so every query slice must hold <= 500 records


def _ndl_slices(log: Callable[[str], None]) -> List[str]:
    """Split by publication year until each slice is under the cap."""
    import datetime
    out: List[str] = []
    todo = [(1000, datetime.date.today().year + 1)]
    while todo:
        a, b = todo.pop()
        q = f'{NDL_BASE} AND from="{a}" AND until="{b}"'
        root = _ndl_get(q, 1, 1, log)
        if root is None:
            continue
        n = int(root.findtext("srw:numberOfRecords", "0", NS))
        if n >= NDL_PAGE_CAP and b > a:
            mid = (a + b) // 2
            todo += [(a, mid), (mid + 1, b)]
        elif n:
            out.append(q)
            if n >= NDL_PAGE_CAP:
                log(f"  ndl: year {a} has {n}+ records; only the first {NDL_PAGE_CAP} are reachable")
    return out


def ndl(catalog: Catalog, log: Callable[[str], None] = print, page: int = 200) -> Dict[str, int]:
    added = merged = skipped = seen = 0
    slices = _ndl_slices(log)
    log(f"  ndl: {len(slices)} year slices")
    for q in slices:
        start = 1
        while start <= NDL_PAGE_CAP:
            root = _ndl_get(q, start, page, log)
            if root is None:
                break
            total = int(root.findtext("srw:numberOfRecords", "0", NS))
            recs = root.findall(".//srw:recordData/rdf:RDF", NS)
            for rdf in recs:
                seen += 1
                rec = _ndl_record(rdf)
                if not rec:
                    skipped += 1
                    continue
                res = catalog.upsert(rec, source="ndl")
                if res["status"] == "added":
                    # Classed NDC 795 (Go) by NDL catalogers: no need for the LLM relevance review.
                    catalog.books[res["id"]].setdefault("review", {"verdict": "go", "by": "ndc795", "date": today()})
                added += res["status"] == "added"
                merged += res["status"] == "merged"
                skipped += res["status"] == "rejected"
            start += len(recs)
            if not recs or start > total:
                break
        catalog.save()
        log(f"  ndl {q.split('AND from=')[-1]}: {seen} records read, +{added} new, {merged} merged")
    return {"added": added, "merged": merged, "skipped": skipped, "records_read": seen}


# --------------------------------------------------------------------------------------------- CiNii
CINII_QUERIES = ["囲碁", "圍碁", "围棋", "圍棋", "碁経", "詰碁", "定石 囲碁", "棋譜 囲碁"]


def _cinii_value(v: Any, lang: Optional[str] = None) -> Optional[str]:
    items = v if isinstance(v, list) else [v]
    for it in items:
        if isinstance(it, dict):
            if (lang is None and "@language" not in it) or it.get("@language") == lang:
                return it.get("@value")
        elif isinstance(it, str) and lang is None:
            return it
    return None


def _cinii_record(g: Dict[str, Any], url: str) -> Optional[Dict[str, Any]]:
    if g.get("@type") != "bibo:Book":
        return None
    title, subtitle = _split_title(_cinii_value(g.get("dc:title")) or "")
    authors, readings = [], []
    for m in g.get("foaf:maker") or []:
        n = _person(_cinii_value(m.get("foaf:name")) or "")
        if n:
            authors.append(n)
        r = _reading(_cinii_value(m.get("foaf:name"), "ja-hrkt") or "")
        if r:
            readings.append(r)
    if not authors and g.get("dc:creator"):
        authors = [ROLE_SUFFIX.sub("", g["dc:creator"]).strip()]
    isbns: List[str] = []
    for part in g.get("dcterms:hasPart") or []:
        pid = part.get("@id", "") if isinstance(part, dict) else ""
        if "isbn" in pid:
            isbns.append(re.sub(r"[^0-9X]", "", pid.rsplit(":", 1)[-1].rsplit("/", 1)[-1].upper()))
    isbn = next((i for i in isbns if len(i) in (10, 13)), None)
    return {
        "title": title, "subtitle": subtitle, "title_reading": _cinii_value(g.get("dc:title"), "ja-hrkt"),
        "authors": authors, "author_readings": readings,
        "publisher": _cinii_value((g.get("dc:publisher") or [None])[0]) if g.get("dc:publisher") else None,
        "year": _year(g.get("dc:date") or ""), "edition": g.get("prism:edition"),
        "language": g.get("dc:language") or "und", "isbn13" if isbn and len(isbn) == 13 else "isbn10": isbn,
        "pages": _pages(g.get("dcterms:extent") or ""),
        "notes": "; ".join(g.get("cinii:note") or [])[:300] or None,
        "refs": {"cinii": url},
    }


def cinii(catalog: Catalog, log: Callable[[str], None] = print, max_details: int = 300) -> Dict[str, int]:
    appid = os.environ.get("CINII_APPID")
    if not appid:
        log("  cinii: CINII_APPID not set, skipping (keyless access is rate-limited to a few requests)")
        return {"added": 0, "merged": 0, "skipped": 0, "remaining": -1}
    state = _load_state()
    done = set(state.get("cinii_done", []))
    # 1) List candidate NCIDs (cheap: 200 per request). Re-listed weekly to pick up new books.
    pending: List[str] = state.get("cinii_pending", [])
    if not pending or state.get("cinii_listed") is None:
        seen = set()
        for q in CINII_QUERIES:
            for p in range(1, 30):
                params = {"q": q, "format": "json", "count": 200, "p": p, "appid": appid}
                try:
                    r = http_get("https://ci.nii.ac.jp/books/opensearch/search", params=params, timeout=60)
                except Exception as e:  # noqa: BLE001
                    log(f"  cinii list {q!r} p{p}: {e}")
                    if "403" in str(e):
                        return {"added": 0, "merged": 0, "skipped": 0, "remaining": -1, "error": "access limit"}
                    break
                items = (r.json().get("@graph") or [{}])[0].get("items") or []
                for it in items:
                    ncid = it.get("@id", "").rsplit("/", 1)[-1]
                    if ncid and ncid not in done:
                        seen.add(ncid)
                if len(items) < 200:
                    break
            log(f"  cinii listed {q!r}: {len(seen)} candidates so far")
        pending = sorted(seen)
        state["cinii_listed"] = True
    # 2) Fetch details for a slice.
    added = merged = skipped = 0
    batch, rest = pending[:max_details], pending[max_details:]
    for i, ncid in enumerate(batch, 1):
        url = f"https://ci.nii.ac.jp/ncid/{ncid}"
        try:
            g = (http_get(url + ".json", params={"appid": appid}, timeout=60).json().get("@graph") or [{}])[0]
        except Exception as e:  # noqa: BLE001
            log(f"  cinii {ncid}: {e}")
            rest.append(ncid)  # retry next run
            if "403" in str(e):
                rest.extend(batch[i:])  # quota hit: stop, keep the rest for next run
                break
            continue
        rec = _cinii_record(g, url)
        done.add(ncid)
        if not rec or not rec.get("title"):
            skipped += 1
            continue
        res = catalog.upsert(rec, source="cinii")
        added += res["status"] == "added"
        merged += res["status"] == "merged"
        skipped += res["status"] == "rejected"
        if i % 50 == 0:
            log(f"  cinii details {i}/{len(batch)}: +{added} new, {merged} merged")
            catalog.save()
    state["cinii_pending"] = rest
    state["cinii_done"] = sorted(done)
    if not rest:
        state["cinii_listed"] = None  # list again next time to catch new records
    catalog.save()
    _save_state(state)
    return {"added": added, "merged": merged, "skipped": skipped, "remaining": len(rest)}
