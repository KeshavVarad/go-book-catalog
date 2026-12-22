"""The research agent: works the lead queue with an LLM (via OpenRouter) that searches, reads pages and records books."""
from __future__ import annotations

import json
import time
import traceback
from typing import Any, Callable, Dict, List

import requests

from . import web
from .catalog import BOOK_FIELDS, Catalog
from .leads import Leads
from .llm import BudgetExceeded, OpenRouter, parse_args

SYSTEM_PROMPT = """You are a bibliographic research agent building the most complete catalog in existence of books about the board game Go (also called weiqi/圍棋/围棋, baduk/바둑, igo/囲碁).

Each task you get is one "lead": a source or topic to investigate. Work it thoroughly with your tools, record every Go book you find with add_books, and call finish when the lead is exhausted or you have run out of productive avenues.

What to record for each book (fill what the source actually shows; leave the rest out):
- title (as printed; for non-Latin titles give the original script in title and an English rendering in notes), subtitle, authors, translators, language (ISO 639-2/B: eng, jpn, chi, kor, ger, fre, rus, ...), publisher, year, edition, isbn13/isbn10, format (paperback/hardcover/ebook/...), pages, series, topics (e.g. tsumego, joseki, fuseki, middle game, endgame, tesuji, game records, history, biography, rules, beginner, AI, fiction), level (beginner|kyu|dan|pro|all|unknown), in_print (true/false if known).
- summary: 1-2 sentences (max 40 words) in English on what the book is about and for what level, based on the blurb or description on the page you read. Only what the page supports; leave it out if the page says nothing about the contents.
- offers: one entry per place it can be bought or obtained: seller, url (the page you saw it on), price (number), currency (ISO 4217: USD, EUR, GBP, JPY, CNY, KRW, ...), condition (new/used/collectible), format, availability (in stock / out of stock / preorder / print on demand).
- refs: links to bibliographic pages (e.g. {"senseis": url, "goodreads": url, "publisher": url}).

Rules:
- Never invent data. Prices, ISBNs and years must come from a page or search result you actually saw in this task. If you only know a title and author, record just that.
- Only Go books. Skip chess, the Go programming language, general board-game compendiums with a short Go chapter, and Go-themed merchandise that is not a book. Go-themed fiction and Go magazines/yearbooks count.
- English books matter most: be exhaustive there. Books in every other language are wanted too.
- The catalog is for players: books that teach or help you play better (problems, openings, strategy, annotated games, player biographies, rules and introductions, AI-era play) are what matter. Fiction, history/culture books and memoirs may be recorded if you come across them, but don't spend effort hunting for them.
- Authors: only record an author the page shows for that specific book. If unsure, leave authors out rather than guess. Before adding books without an ISBN, use catalog_search: if the catalog already has the same book, reuse its exact title and authors so the records merge.
- Old or archived pages (e.g. a personal-site copy of a price list, a page with an old copyright date) may show outdated prices: still record them, but say so in the offer's notes (e.g. "archived price list, c. 2005") and set availability to "unknown".
- Record the books from each page with add_books right after reading it, before fetching the next page: older page contents are dropped from your context, so re-reading a page you already processed wastes the budget.
- Record books in batches of up to 25 as you go (don't hold everything until the end). The catalog merges duplicates by ISBN or title+author, so re-adding a known book with new offers or fields is useful, not wasteful.
- Paginate: when a shop or list has multiple pages or categories, go through all of them (fetch_page with include_links=true shows the navigation).
- Prefer fetching the actual retailer/publisher page over relying on search snippets for prices.
- If a site blocks you or a page fails, move on; do not retry the same URL more than once.
- When you notice promising sources you won't cover in this task (another shop, a book list, a publisher, a language market), queue them with add_leads.
- Finish with a short summary of what you covered and what remains."""

TOOLS: List[Dict[str, Any]] = [
    {"type": "function", "function": {
        "name": "web_search",
        "description": "Search the web. Returns titles, URLs and snippets. Use specific queries; non-English queries work.",
        "parameters": {"type": "object", "additionalProperties": False, "required": ["query"], "properties": {
            "query": {"type": "string"},
            "num_results": {"type": "integer", "minimum": 1, "maximum": 15}}}}},
    {"type": "function", "function": {
        "name": "fetch_page",
        "description": "Fetch a web page and return its readable text (12k chars per call; use offset to continue). "
                       "Set include_links=true on listing/category pages to see product and pagination links.",
        "parameters": {"type": "object", "additionalProperties": False, "required": ["url"], "properties": {
            "url": {"type": "string"},
            "include_links": {"type": "boolean"},
            "offset": {"type": "integer", "minimum": 0}}}}},
    {"type": "function", "function": {
        "name": "catalog_search",
        "description": "Check whether books are already in the catalog (by title words, author or ISBN).",
        "parameters": {"type": "object", "additionalProperties": False, "required": ["query"], "properties": {
            "query": {"type": "string"}}}}},
    {"type": "function", "function": {
        "name": "bibliographic_lookup",
        "description": "Look up a book in Open Library to get ISBNs, publisher, year and language.",
        "parameters": {"type": "object", "additionalProperties": False, "required": ["title"], "properties": {
            "title": {"type": "string"}, "author": {"type": "string"}}}}},
    {"type": "function", "function": {
        "name": "add_books",
        "description": "Add or update books in the catalog (merged by ISBN or title+first author+language).",
        "parameters": {"type": "object", "additionalProperties": False, "required": ["books"], "properties": {
            "books": {"type": "array", "maxItems": 25, "items": {
                "type": "object", "required": ["title"], "properties": {
                    "title": {"type": "string"}, "subtitle": {"type": "string"}, "original_title": {"type": "string"},
                    "authors": {"type": "array", "items": {"type": "string"}},
                    "translators": {"type": "array", "items": {"type": "string"}},
                    "language": {"type": "string"}, "publisher": {"type": "string"},
                    "year": {"type": "integer"}, "edition": {"type": "string"},
                    "isbn13": {"type": "string"}, "isbn10": {"type": "string"},
                    "format": {"type": "string"}, "pages": {"type": "integer"}, "series": {"type": "string"},
                    "topics": {"type": "array", "items": {"type": "string"}},
                    "level": {"type": "string", "enum": ["beginner", "kyu", "dan", "pro", "all", "unknown"]},
                    "in_print": {"type": "boolean"}, "description": {"type": "string"},
                    "kind": {"type": "string", "enum": ["problems", "opening", "middle_game", "endgame", "strategy",
                             "game_records", "biography", "ai_theory", "rules_intro", "reference", "periodical",
                             "fiction", "culture_history", "memoir_essay", "computing", "other"]},
                    "summary": {"type": "string", "description": "1-2 sentence English summary of what the book is about, based on the page"},
                    "notes": {"type": "string"},
                    "offers": {"type": "array", "items": {"type": "object", "properties": {
                        "seller": {"type": "string"}, "url": {"type": "string"}, "price": {"type": "number"},
                        "currency": {"type": "string"}, "condition": {"type": "string"}, "format": {"type": "string"},
                        "availability": {"type": "string"}, "notes": {"type": "string"}}}},
                    "refs": {"type": "object", "additionalProperties": {"type": "string"}}}}}}}}},
    {"type": "function", "function": {
        "name": "add_leads",
        "description": "Queue new sources/topics for future tasks. priority: 10-30 English, 40-70 other languages.",
        "parameters": {"type": "object", "additionalProperties": False, "required": ["leads"], "properties": {
            "leads": {"type": "array", "maxItems": 10, "items": {"type": "object", "required": ["text"], "properties": {
                "text": {"type": "string", "description": "Self-contained instruction, e.g. 'Catalog Go books sold by X (url) with prices.'"},
                "priority": {"type": "integer", "minimum": 1, "maximum": 99}}}}}}}},
    {"type": "function", "function": {
        "name": "finish",
        "description": "End this task.",
        "parameters": {"type": "object", "additionalProperties": False, "required": ["status", "summary"], "properties": {
            "status": {"type": "string", "enum": ["done", "partial", "dead_end"],
                       "description": "done: lead exhausted; partial: more remains (it will be retried later); dead_end: nothing useful."},
            "summary": {"type": "string"}}}}},
]

KEEP_RECENT_TOOL_RESULTS = 6  # older page/search dumps are elided to keep context (and cost) small


class LeadRun:
    def __init__(self, llm: OpenRouter, catalog: Catalog, leads: Leads, log: Callable[[str], None]):
        self.llm, self.catalog, self.leads, self.log = llm, catalog, leads, log
        self.stats = {"added": 0, "merged": 0, "offers_added": 0, "new_leads": 0, "tool_calls": 0}
        self.finished: Dict[str, str] = {}
        self.fetch_failures: Dict[str, int] = {}
        self.fetched: set = set()

    # ------------------------------------------------------------------ tool implementations
    def t_web_search(self, query: str, num_results: int = 8) -> Any:
        return web.web_search(query, num_results, llm=self.llm)

    def t_fetch_page(self, url: str, include_links: bool = False, offset: int = 0) -> Any:
        if self.fetch_failures.get(url, 0) >= 2:
            return {"error": "this URL already failed twice; move on"}
        seen_key = (url.rstrip("/"), offset)
        if seen_key in self.fetched:
            return {"note": "You already fetched this exact page section in this task and should have recorded its books. "
                            "Move on to a different page or offset, or call finish."}
        self.fetched.add(seen_key)
        try:
            return web.fetch_page(url, include_links=include_links, offset=offset)
        except (requests.RequestException, PermissionError) as e:
            self.fetch_failures[url] = self.fetch_failures.get(url, 0) + 1
            return {"error": str(e)[:300]}

    def t_catalog_search(self, query: str) -> Any:
        return {"matches": self.catalog.search(query, limit=15)}

    def t_bibliographic_lookup(self, title: str, author: str = "") -> Any:
        params = {"title": title, "limit": 5,
                  "fields": "key,title,subtitle,author_name,language,isbn,first_publish_year,publisher"}
        if author:
            params["author"] = author
        r = web.http_get("https://openlibrary.org/search.json", params=params, check_robots=False)
        docs = r.json().get("docs", [])
        for d in docs:
            d["isbn"] = (d.get("isbn") or [])[:6]
            d["publisher"] = (d.get("publisher") or [])[:3]
        return {"results": docs}

    def t_add_books(self, books: List[Dict[str, Any]]) -> Any:
        results = []
        for b in books[:25]:
            rec = {k: v for k, v in b.items() if k in BOOK_FIELDS or k in ("offers", "refs")}
            if rec.get("summary"):
                rec["summary_basis"] = "page"
            res = self.catalog.upsert(rec, source=f"agent:{self.lead_id}")
            self.stats["added"] += res["status"] == "added"
            self.stats["merged"] += res["status"] == "merged"
            self.stats["offers_added"] += res.get("offers_added", 0)
            results.append({"title": b.get("title"), **res})
        self.catalog.save()
        return {"results": results, "catalog_size": len(self.catalog.books)}

    def t_add_leads(self, leads: List[Dict[str, Any]]) -> Any:
        ids = [self.leads.add(l["text"], priority=l.get("priority", 50), origin=f"agent:{self.lead_id}") for l in leads[:10]]
        new = [i for i in ids if i]
        self.stats["new_leads"] += len(new)
        self.leads.save()
        return {"queued": len(new), "duplicates": len(ids) - len(new)}

    def t_finish(self, status: str, summary: str) -> Any:
        self.finished = {"status": status, "summary": summary}
        return {"ok": True}

    # ------------------------------------------------------------------ loop
    def run(self, lead: Dict[str, Any], max_steps: int = 40) -> Dict[str, Any]:
        self.lead_id = lead["id"]
        st = self.catalog.stats()
        prev = f"\nA previous attempt ended with: {lead['summary']}\nPick up where it left off." if lead.get("summary") else ""
        messages: List[Dict[str, Any]] = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": (
                f"Lead {lead['id']}: {lead['text']}{prev}\n\n"
                f"Catalog currently holds {st['books']} books ({st['with_price']} with a price). "
                f"You have up to {max_steps} tool-calling turns for this lead.")},
        ]
        for step in range(max_steps):
            if step == max_steps - 3:
                messages.append({"role": "user", "content": "Only a few turns left: record any unsaved books, queue leads, then call finish."})
            self._elide_old_results(messages)
            choice = self.llm.chat(messages, tools=TOOLS)
            msg = choice["message"]
            calls = msg.get("tool_calls") or []
            messages.append({"role": "assistant", "content": msg.get("content") or "", **({"tool_calls": calls} if calls else {})})
            if not calls:
                if choice.get("finish_reason") == "length":
                    messages.append({"role": "user", "content": "Your reply was cut off. Continue, using tools."})
                    continue
                break
            for c in calls:
                name = c["function"]["name"]
                args = parse_args(c["function"].get("arguments"))
                self.stats["tool_calls"] += 1
                if "__invalid_json__" in args:
                    result: Any = {"error": "arguments were not valid JSON (possibly truncated); send a smaller call"}
                else:
                    fn = getattr(self, "t_" + name, None)
                    try:
                        result = fn(**args) if fn else {"error": f"unknown tool {name}"}
                    except TypeError as e:
                        result = {"error": f"bad arguments: {e}"}
                    except BudgetExceeded:
                        raise
                    except Exception as e:  # noqa: BLE001 - report tool failures to the model
                        result = {"error": f"{type(e).__name__}: {str(e)[:300]}"}
                self.log(f"    [{step:02d}] {name} {self._short(args)} -> {self._short(result)}")
                messages.append({"role": "tool", "tool_call_id": c["id"], "content": json.dumps(result, ensure_ascii=False)[:20000]})
            if self.finished:
                break
        return self.finished or {"status": "partial", "summary": (messages[-1].get("content") or "stopped without finish")[:800]}

    @staticmethod
    def _elide_old_results(messages: List[Dict[str, Any]]) -> None:
        tool_idx = [i for i, m in enumerate(messages) if m["role"] == "tool"]
        for i in tool_idx[:-KEEP_RECENT_TOOL_RESULTS]:
            if len(messages[i]["content"]) > 600:
                messages[i]["content"] = messages[i]["content"][:300] + " …[older result elided; already processed]"

    @staticmethod
    def _short(x: Any, n: int = 110) -> str:
        s = json.dumps(x, ensure_ascii=False) if not isinstance(x, str) else x
        return s if len(s) <= n else s[:n] + "…"


def run_agent(budget_usd: float, max_leads: int, max_steps: int, model: str, log=print) -> Dict[str, Any]:
    catalog, leads = Catalog(), Leads()
    leads.save()
    llm = OpenRouter(model=model, budget_usd=budget_usd)
    done: List[Dict[str, Any]] = []
    t0 = time.time()
    for _ in range(max_leads):
        lead = leads.next_open()
        if not lead:
            log("No open leads left.")
            break
        if llm.remaining() < 0.02:
            break
        log(f"\n=== Lead {lead['id']} (p{lead['priority']}): {lead['text']}")
        runner = LeadRun(llm, catalog, leads, log)
        try:
            res = runner.run(lead, max_steps=max_steps)
        except BudgetExceeded as e:
            res = {"status": "partial", "summary": f"stopped: {e}"}
        except Exception as e:  # noqa: BLE001 - one bad lead must not kill the run
            log(traceback.format_exc())
            res = {"status": "partial", "summary": f"crashed: {type(e).__name__}: {e}"}
        status = "open" if res["status"] == "partial" and lead["attempts"] < 2 else res["status"]
        leads.finish(lead["id"], status, res["summary"], runner.stats)
        catalog.save()
        leads.save()
        log(f"--- {res['status']}: {runner.stats} | spent ${llm.spent:.3f} of ${budget_usd:.2f}\n    {res['summary'][:400]}")
        done.append({"lead": lead["id"], **res, **runner.stats})
    return {"leads_worked": done, "spent_usd": round(llm.spent, 4), "llm_calls": llm.calls,
            "searches": llm.searches, "minutes": round((time.time() - t0) / 60, 1), "catalog": catalog.stats()}
