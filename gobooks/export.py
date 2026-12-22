"""Exports: books.csv (one row per book), offers.csv (one row per offer), CATALOG.md, docs/index.html."""
from __future__ import annotations

import csv
import html
import json
import os
from typing import Any, Dict, List

from .catalog import DATA_DIR, Catalog

ROOT = os.path.dirname(DATA_DIR)
LANG_NAMES = {"eng": "English", "jpn": "Japanese", "chi": "Chinese", "kor": "Korean", "ger": "German", "fre": "French",
              "rus": "Russian", "spa": "Spanish", "ita": "Italian", "dut": "Dutch", "pol": "Polish", "cze": "Czech",
              "por": "Portuguese", "hun": "Hungarian", "rum": "Romanian", "ukr": "Ukrainian", "vie": "Vietnamese",
              "swe": "Swedish", "und": "Unknown"}


def _cheapest(b: Dict[str, Any]) -> Dict[str, Any]:
    priced = [o for o in b.get("offers", []) if isinstance(o.get("price"), (int, float)) and o["price"] > 0]
    by_usd = [o for o in priced if o.get("currency") == "USD"]
    pool = by_usd or priced
    return min(pool, key=lambda o: o["price"]) if pool else {}


def _rows(cat: Catalog) -> List[Dict[str, Any]]:
    books = sorted(cat.books.values(), key=lambda b: (b.get("language") != "eng", (b.get("title") or "").lower()))
    return books


def export_all(cat: Catalog) -> Dict[str, str]:
    books = _rows(cat)
    paths = {}

    p = os.path.join(DATA_DIR, "books.csv")
    with open(p, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["id", "title", "subtitle", "authors", "translators", "language", "publisher", "year", "isbn13",
                    "format", "pages", "level", "topics", "in_print", "n_offers", "lowest_price", "currency",
                    "lowest_price_seller", "lowest_price_url", "list_price", "kind", "relevance", "summary", "refs"])
        for b in books:
            c = _cheapest(b)
            w.writerow([b["id"], b.get("title"), b.get("subtitle", ""), "; ".join(b.get("authors", [])),
                        "; ".join(b.get("translators", [])), b.get("language"), b.get("publisher", ""), b.get("year", ""),
                        b.get("isbn13", ""), b.get("format", ""), b.get("pages", ""), b.get("level", ""),
                        "; ".join(b.get("topics", [])), b.get("in_print", ""), len(b.get("offers", [])),
                        c.get("price", ""), c.get("currency", ""), c.get("seller", ""), c.get("url", ""),
                        b.get("list_price", ""), b.get("kind", ""), b.get("relevance", ""), b.get("summary", ""),
                        " ".join(f"{k}={v}" for k, v in sorted(b.get("refs", {}).items()))])
    paths["books_csv"] = p

    p = os.path.join(DATA_DIR, "offers.csv")
    with open(p, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["book_id", "title", "authors", "language", "isbn13", "seller", "price", "currency", "condition",
                    "format", "availability", "url", "checked"])
        for b in books:
            for o in b.get("offers", []):
                w.writerow([b["id"], b.get("title"), "; ".join(b.get("authors", [])), b.get("language"), b.get("isbn13", ""),
                            o.get("seller", ""), o.get("price", ""), o.get("currency", ""), o.get("condition", ""),
                            o.get("format", ""), o.get("availability", ""), o.get("url", ""), o.get("checked", "")])
    paths["offers_csv"] = p

    st = cat.stats()
    p = os.path.join(ROOT, "CATALOG.md")
    with open(p, "w", encoding="utf-8") as f:
        f.write(f"# Go / Weiqi / Baduk Book Catalog\n\n{st['books']} books · {st['with_offers']} with sourcing info · "
                f"{st['with_price']} with a price.\n\nBy language: " +
                ", ".join(f"{LANG_NAMES.get(k, k)} {v}" for k, v in st["by_language"].items()) +
                "\n\nFull data: `data/catalog.json`, `data/books.csv`, `data/offers.csv`.\n\n")
        playable = [b for b in books if b.get("relevance") != "not_relevant"]
        f.write(f"Listed below: the {len(playable)} books relevant to playing Go. {len(books) - len(playable)} others "
                "(fiction, history and culture, memoirs) are in the data files.\n")
        sections = [("English", [b for b in playable if b.get("language") == "eng"]),
                    ("Other languages", [b for b in playable if b.get("language") != "eng"])]
        for heading, group in sections:
            f.write(f"\n## {heading} ({len(group)})\n\n| Title | Author(s) | Year | ISBN | Lowest price | Where |\n"
                    "|---|---|---|---|---|---|\n")
            for b in group:
                f.write(_md_row(b))
    paths["markdown"] = p
    return _write_html(books, st, paths)


def _md_row(b: Dict[str, Any]) -> str:
    lang = LANG_NAMES.get(b.get("language"), b.get("language"))
    c = _cheapest(b)
    title = (b.get("title") or "").replace("|", "/")
    if b.get("language") != "eng":
        title += f" ({lang})"
    where = f"[{c.get('seller') or 'link'}]({c['url']})" if c.get("url") else (c.get("seller") or "")
    price = f"{c['price']} {c.get('currency', '')}" if c else ""
    authors = ", ".join(b.get("authors", []))[:60].replace("|", "/")
    return f"| {title} | {authors} | {b.get('year', '')} | {b.get('isbn13', '')} | {price} | {where} |\n"


def _write_html(books: List[Dict[str, Any]], st: Dict[str, Any], paths: Dict[str, str]) -> Dict[str, str]:
    p = os.path.join(ROOT, "docs", "index.html")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(_HTML.replace("__DATA__", json.dumps(books, ensure_ascii=False).replace("</", "<\\/"))
                .replace("__LANGS__", json.dumps(LANG_NAMES)).replace("__STATS__", html.escape(
                    f"{st['relevant_to_play']} books that help you play ({st['books']} in all) · {st['with_price']} with prices")))
    paths["html"] = p
    return paths


_HTML = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Go Book Catalog</title>
<style>
:root{--bg:#faf8f3;--fg:#1d1b17;--mute:#6b665c;--line:#e4dfd3;--acc:#8a5a14}
@media(prefers-color-scheme:dark){:root{--bg:#16150f;--fg:#ece8de;--mute:#a19b8d;--line:#333027;--acc:#e0a94a}}
*{box-sizing:border-box}body{margin:0;font:15px/1.45 system-ui,sans-serif;background:var(--bg);color:var(--fg)}
header{padding:20px 24px 8px}h1{margin:0;font-size:22px}.intro{margin:6px 0 8px;max-width:70ch;line-height:1.5}.sub{color:var(--mute)}
.bar{display:flex;gap:8px;flex-wrap:wrap;padding:8px 24px 12px;position:sticky;top:0;background:var(--bg);border-bottom:1px solid var(--line)}
input,select{font:inherit;padding:6px 8px;border:1px solid var(--line);border-radius:6px;background:transparent;color:inherit}
input{flex:1;min-width:220px}table{width:100%;border-collapse:collapse}
th,td{text-align:left;padding:7px 10px;border-bottom:1px solid var(--line);vertical-align:top}
th{font-size:12px;text-transform:uppercase;letter-spacing:.04em;color:var(--mute);cursor:pointer}
td.n{font-variant-numeric:tabular-nums;white-space:nowrap}a{color:var(--acc)}.wrap{padding:0 14px 40px}
.t{font-weight:600}.sum{font-size:13px;margin:3px 0;max-width:60ch}.s{color:var(--mute);font-size:13px}details summary{cursor:pointer;color:var(--acc)}
</style></head><body>
<header><h1>Go / Weiqi / Baduk Book Catalog</h1>
<p class="intro">A growing catalog of books about the game of Go (weiqi, baduk, igo) in every language: what exists, who wrote it, and where you can buy it. Compiled automatically from library catalogs and booksellers and updated daily, so prices are as last seen and the short summaries are AI-written. Search by title, author or topic, or filter by language.</p>
<div class="sub">__STATS__ · <span id="count"></span></div></header>
<div class="bar"><input id="q" placeholder="Search title, author, publisher, ISBN…">
<select id="lang"><option value="">All languages</option></select>
<select id="priced"><option value="">Any sourcing</option><option value="p">Has price</option><option value="o">Has offer</option></select>
<select id="rel"><option value="play">Helps you play</option><option value="">Everything (incl. fiction, history)</option><option value="other">Only fiction, history &amp; culture</option></select></div>
<div class="wrap"><table><thead><tr><th data-k="title">Title</th><th data-k="authors">Author(s)</th><th data-k="language">Lang</th>
<th data-k="year">Year</th><th data-k="price">Lowest price</th><th>Sources</th></tr></thead><tbody id="rows"></tbody></table></div>
<script>
const BOOKS=__DATA__, LANGS=__LANGS__;
const KINDS={problems:"Problems",opening:"Opening & joseki",middle_game:"Middle game",endgame:"Endgame",strategy:"Strategy",
 game_records:"Game records",biography:"Biography",ai_theory:"AI & theory",rules_intro:"Rules & introduction",reference:"Reference",
 periodical:"Periodical",fiction:"Fiction",culture_history:"History & culture",memoir_essay:"Memoir & essays",computing:"Computing"};
const esc=s=>String(s??"").replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const safe=u=>/^https?:\\/\\//.test(u||"")?u:"#";
function low(b){const p=(b.offers||[]).filter(o=>o.price>0);const u=p.filter(o=>o.currency==="USD");const pool=u.length?u:p;
 return pool.sort((a,c)=>a.price-c.price)[0]}
const langCounts={};BOOKS.forEach(b=>langCounts[b.language]=(langCounts[b.language]||0)+1);
const sel=document.getElementById("lang");Object.entries(langCounts).sort((a,b)=>b[1]-a[1]).forEach(([k,v])=>{
 const o=document.createElement("option");o.value=k;o.textContent=`${LANGS[k]||k} (${v})`;sel.appendChild(o)});
let sortK=null,dir=1;
function render(){const q=document.getElementById("q").value.toLowerCase().trim(),L=sel.value,P=document.getElementById("priced").value;
 const R=document.getElementById("rel").value;
 let r=BOOKS.filter(b=>(!L||b.language===L)&&(!P||(P==="p"?low(b):(b.offers||[]).length))&&
  (!R||(R==="play"?b.relevance!=="not_relevant":b.relevance==="not_relevant"))&&
  (!q||[b.title,b.subtitle,b.original_title,b.summary,(b.authors||[]).join(" "),b.publisher,b.isbn13].join(" ").toLowerCase().includes(q)));
 if(sortK)r=r.slice().sort((a,b)=>{const g=x=>sortK==="price"?(low(x)?.price??1e12):sortK==="authors"?(x.authors||[]).join():(x[sortK]??"");
  const A=g(a),B=g(b);return (A>B?1:A<B?-1:0)*dir});
 document.getElementById("count").textContent=r.length+" shown";
 document.getElementById("rows").innerHTML=r.slice(0,1500).map(b=>{const c=low(b);const offers=(b.offers||[]);
  const refs=Object.entries(b.refs||{}).map(([k,v])=>`<a href="${esc(safe(v))}" target="_blank" rel="noopener">${esc(k)}</a>`).join(" · ");
  return `<tr><td><div class="t">${esc(b.title)}</div>${b.subtitle?`<div class="s">${esc(b.subtitle)}</div>`:""}
  ${b.summary?`<div class="sum">${esc(b.summary)}</div>`:""}
  <div class="s">${esc([KINDS[b.kind],b.publisher,b.isbn13&&"ISBN "+b.isbn13,b.level].filter(Boolean).join(" · "))}</div></td>
  <td>${esc((b.authors||[]).join(", "))}</td><td>${esc(LANGS[b.language]||b.language)}</td><td class="n">${esc(b.year)}</td>
  <td class="n">${c?`<a href="${esc(safe(c.url))}" target="_blank" rel="noopener">${esc(c.price+" "+(c.currency||""))}</a><div class="s">${esc(c.seller)}</div>`:""}</td>
  <td>${offers.length?`<details><summary>${offers.length} offer${offers.length>1?"s":""}</summary>${offers.map(o=>
   `<div class="s"><a href="${esc(safe(o.url))}" target="_blank" rel="noopener">${esc(o.seller||"link")}</a> ${esc([o.price&&o.price+" "+(o.currency||""),o.condition,o.format,o.availability].filter(Boolean).join(" · "))}</div>`).join("")}</details>`:""}
   <div class="s">${refs}</div></td></tr>`}).join("")}
["q","priced","rel"].forEach(id=>document.getElementById(id).addEventListener("input",render));sel.addEventListener("change",render);
document.querySelectorAll("th[data-k]").forEach(th=>th.addEventListener("click",()=>{const k=th.dataset.k;dir=sortK===k?-dir:1;sortK=k;render()}));
render();
</script></body></html>
"""
