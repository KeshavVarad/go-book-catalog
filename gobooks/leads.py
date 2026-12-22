"""The research frontier: a priority queue of 'leads' (things to investigate) persisted to data/leads.json.

Lower priority number = sooner. English sources sit at 10-30, other languages at 40-70, so English
coverage fills in first while the agent still reaches every language over successive runs.
"""
from __future__ import annotations

import hashlib
import json
import os
from typing import Any, Dict, List, Optional

from .catalog import DATA_DIR, today

LEADS_PATH = os.path.join(DATA_DIR, "leads.json")

# (priority, kind, instruction). `kind` is informational; the agent reads the instruction.
SEED_LEADS = [
    # --- English: publishers & specialist retailers (titles + list prices) -------------------------
    (10, "retailer", "Catalog every Go book sold by Yellow Mountain Imports (ymimports.com): titles, authors, prices in USD."),
    (10, "retailer", "Catalog every book published or sold by Kiseido (kiseido.com), including out-of-print Elementary Go Series titles, with prices."),
    (10, "retailer", "Catalog every book from Slate & Shell (slateandshell.com) with prices."),
    (10, "publisher", "Catalog Go books published by Hinoki Press, Go Seigen / Yutopian Enterprises, and Ishi Press (historical), with any current prices."),
    (12, "retailer", "Catalog Go books sold by gobooks.com / Smart Go Books (SmartGo Books ebooks) with prices."),
    (12, "retailer", "Catalog Go books sold by the American Go Association bookstore / AGA-recommended book lists and the British Go Association (BGA) book shop, with prices."),
    (12, "publisher", "Catalog English Go books from Baduk/Korean publishers in English: Hollym, Oromedia, Baduk TV English books, 'Korean Problem Academy', 'Master Play' series."),
    (14, "reference", "Use Sensei's Library (senseis.xmp.net) book pages (e.g. 'Books', 'GoBooks', 'BooksByLevel', 'BookReviews') to find English Go books not yet in the catalog."),
    (14, "reference", "Find English Go books listed on Wikipedia ('Go (game)' bibliography, 'List of Go books') and on goodreads 'go game' shelves."),
    (15, "marketplace", "Search Amazon for English Go/baduk/weiqi books (e.g. 'go game strategy book', 'tsumego book', 'baduk book') and record titles and current prices."),
    (16, "marketplace", "Search AbeBooks / BookFinder / eBay for rare and out-of-print English Go books (Ishi Press, Kiseido first editions) and record used prices."),
    (18, "self-published", "Find self-published and print-on-demand English Go books (Lulu, Amazon KDP, Leanpub, Gumroad): e.g. books by Antti Törmänen, Jonathan Hop, Nick Sibicky, Michael Redmond, Dwyrin, BenKyo, Go Magic, Fan Hui."),
    (18, "ebooks", "Catalog Go ebooks: SmartGo Books, Go Books app, Kindle editions, Leanpub, and Go Magic / Battsetseg ebooks, with prices."),
    (20, "topic", "Find English tsumego / life-and-death problem books (beginner through dan), e.g. Cho Chikun encyclopedias, Graded Go Problems for Beginners, Tsumego books by Ishida, Hashimoto, Maeda."),
    (20, "topic", "Find English joseki and fuseki/opening books, including modern AI-era opening books (e.g. 'AlphaGo era' joseki, Katago-based books)."),
    (20, "topic", "Find English Go books on game records, historical games, and biographies (Go Seigen, Shusaku, Honinbo), plus Go history and culture books."),
    (22, "topic", "Find English Go books about Go and AI, Go and mathematics (e.g. Berlekamp combinatorial endgames), and Go-themed fiction (e.g. Kawabata 'The Master of Go')."),
    (25, "periodicals", "Catalog English Go periodicals and annuals sold as books: Go World, Go Review, Ranka yearbooks, American Go Journal / Yearbook, British Go Journal compilations."),
    # --- Other languages -------------------------------------------------------------------------
    (40, "retailer", "Japanese: catalog 囲碁 books from Nihon Ki-in (日本棋院) and Kansai Ki-in shops and Amazon.co.jp (囲碁 本 / 詰碁 / 定石), with yen prices."),
    (40, "retailer", "Chinese: catalog 围棋 books (围棋 书 / 死活 / 定式 / 布局) on Douban, JD.com, Dangdang and Taiwanese 圍棋 publishers, with prices."),
    (40, "retailer", "Korean: catalog 바둑 books (바둑 책 / 사활 / 정석) from Kyobo, Yes24, Aladin and the Korea Baduk Association, with won prices."),
    (45, "retailer", "German: catalog Go books from Hebsacker Verlag, Brett & Stein (brettundstein.de), and the Deutscher Go-Bund, with euro prices."),
    (45, "retailer", "French: catalog livres de go from the Fédération Française de Go (FFG) shop and French publishers, with prices."),
    (50, "retailer", "Dutch, Czech, Polish, Hungarian, Romanian and other European-language Go books: national Go association shops and publishers."),
    (50, "retailer", "Russian and Ukrainian Go books (книги по го), e.g. publications of the Russian Go Federation, with prices."),
    (55, "retailer", "Spanish, Portuguese and Italian Go books (libros de go, livros de go, libri di go), including Latin American publishers."),
    (60, "retailer", "Vietnamese, Thai, Indonesian and other Asian-language Go (cờ vây) books."),
    (65, "reference", "Search national library catalogs (Library of Congress, WorldCat, Japanese NDL subject 囲碁) for Go books in any language not yet in the catalog."),
]


def lead_id(text: str) -> str:
    return "L" + hashlib.sha1(text.strip().lower().encode("utf-8")).hexdigest()[:10]


class Leads:
    def __init__(self, path: str = LEADS_PATH):
        self.path = path
        self.items: Dict[str, Dict[str, Any]] = {}
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                for l in json.load(f):
                    self.items[l["id"]] = l
        else:
            for p, kind, text in SEED_LEADS:
                self.add(text, priority=p, kind=kind, origin="seed")

    def add(self, text: str, priority: int = 50, kind: str = "agent", origin: str = "agent") -> Optional[str]:
        lid = lead_id(text)
        if lid in self.items:
            return None
        self.items[lid] = {"id": lid, "text": text.strip(), "priority": int(priority), "kind": kind,
                           "origin": origin, "status": "open", "added": today(), "attempts": 0}
        return lid

    def next_open(self) -> Optional[Dict[str, Any]]:
        open_ = [l for l in self.items.values() if l["status"] == "open"]
        if not open_:
            return None
        return sorted(open_, key=lambda l: (l["priority"] + 5 * l["attempts"], l["added"], l["id"]))[0]

    def finish(self, lid: str, status: str, summary: str, stats: Dict[str, Any]) -> None:
        l = self.items[lid]
        l["attempts"] += 1
        l["status"] = status
        l["summary"] = summary[:1500]
        l["last_run"] = today()
        l["result"] = stats

    def counts(self) -> Dict[str, int]:
        out: Dict[str, int] = {}
        for l in self.items.values():
            out[l["status"]] = out.get(l["status"], 0) + 1
        return out

    def save(self) -> None:
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(sorted(self.items.values(), key=lambda l: (l["priority"], l["id"])), f, ensure_ascii=False, indent=1)
            f.write("\n")
