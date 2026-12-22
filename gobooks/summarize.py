"""Short, grounded summaries: pull each book's description/subjects from Open Library, then have the LLM condense them.

Each summary records its basis so readers know how much to trust it:
  "description" - condensed from a publisher/library description
  "subjects"    - inferred from library subject headings (+ title)
  "title"       - inferred from the title/series alone (worded as "appears to be ...")
"""
from __future__ import annotations

import json
import re
from typing import Any, Callable, Dict, List, Optional

from .catalog import Catalog, today
from .llm import BudgetExceeded, OpenRouter, parse_json_items
from .web import http_get

PROMPT = """Write a short English summary for each Go (weiqi/baduk/igo) book below, for a catalog aimed at Go players and collectors.

Rules:
- 1-2 sentences, at most 40 words. Say what kind of book it is (problem collection, joseki/fuseki/opening study, game commentary, beginner introduction, history, biography, fiction, ...) and its level if known.
- Use ONLY the information given for that entry (title, subtitle, authors, publisher, year, description, subjects) plus general knowledge of what Go terms mean (tsumego = life-and-death problems, joseki = corner patterns, fuseki = whole-board opening, tesuji = tactics, yose = endgame, kifu = game records). Do not add facts about the book that the entry doesn't support: no invented contents, awards, page counts or praise.
- Set "basis" to "description" if you mainly used the description, "subjects" if the subject headings, "title" if only the title. With basis "title", word it as "Appears to be ...".
- Translate non-English titles in the summary when you can (e.g. "Igo jōseki jiten" -> "a dictionary of joseki").
- If an entry gives no real clue what the book contains, return "summary": null.

Answer with only a JSON array: [{"n": 1, "summary": "...", "basis": "description"}, ...]

Entries:
"""


def _openlibrary_context(url: str) -> Dict[str, Any]:
    """Fetch description and subjects for an Open Library work URL."""
    m = re.search(r"/works/(OL\d+W)", url or "")
    if not m:
        return {}
    data = http_get(f"https://openlibrary.org/works/{m.group(1)}.json", check_robots=False, timeout=20).json()
    desc = data.get("description")
    if isinstance(desc, dict):
        desc = desc.get("value")
    out: Dict[str, Any] = {"subjects": [s for s in (data.get("subjects") or [])
                                        if not re.match(r"(accessible book|protected daisy|in library|lending library)", s, re.I)][:15]}
    if desc:
        out["description"] = re.sub(r"\s+", " ", desc).strip()[:900]
    return out


def _describe(n: int, b: Dict[str, Any], ctx: Dict[str, Any]) -> str:
    lines = [f"{n}. {b.get('title', '')}" + (f": {b['subtitle']}" if b.get("subtitle") else "")]
    meta = [", ".join(b.get("authors", [])[:3]), b.get("publisher"), str(b.get("year") or ""), b.get("language"),
            b.get("series")]
    lines.append("   (" + "; ".join(m for m in meta if m) + ")")
    desc = b.get("description") or ctx.get("description")
    if desc:
        lines.append("   Description: " + desc[:700])
    if ctx.get("subjects"):
        lines.append("   Subjects: " + "; ".join(ctx["subjects"]))
    if b.get("topics"):
        lines.append("   Topics: " + ", ".join(b["topics"]))
    return "\n".join(lines)


def _parse(text: str) -> List[Dict[str, Any]]:
    m = re.search(r"\[.*\]", text or "", re.S)
    try:
        v = json.loads(m.group()) if m else []
    except json.JSONDecodeError:
        return []
    return [x for x in v if isinstance(x, dict) and str(x.get("n", "")).isdigit()]


def summarize_catalog(llm: OpenRouter, catalog: Catalog, limit: int = 400, batch: int = 25,
                      log: Callable[[str], None] = print) -> Dict[str, Any]:
    # Books relevant to playing first, then English first, matching the catalog's priorities; skip books already tried that had nothing to go on.
    todo = sorted((b for b in catalog.books.values() if not b.get("summary") and not b.get("summary_checked")),
                  key=lambda b: (b.get("relevance") == "not_relevant", b.get("language") != "eng", b["id"]))[:limit]
    counts: Dict[str, Any] = {"attempted": len(todo), "written": 0, "no_info": 0, "by_basis": {}}
    log(f"Summarizing {len(todo)} books")
    for i in range(0, len(todo), batch):
        chunk = todo[i:i + batch]
        ctxs: List[Dict[str, Any]] = []
        for b in chunk:
            ctx: Dict[str, Any] = {}
            ol = (b.get("refs") or {}).get("openlibrary")
            if ol and not b.get("description"):
                try:
                    ctx = _openlibrary_context(ol)
                except Exception as e:  # noqa: BLE001 - summarize from what we have
                    log(f"  openlibrary {ol}: {e}")
                if ctx.get("description"):
                    b["description"] = ctx["description"]  # worth keeping in the catalog too
            ctxs.append(ctx)
        listing = "\n".join(_describe(n + 1, b, c) for n, (b, c) in enumerate(zip(chunk, ctxs)))
        try:
            choice = llm.chat([{"role": "user", "content": PROMPT + listing}], max_tokens=16000, reasoning_effort="low")
        except BudgetExceeded:
            log("  summaries stopped: budget used")
            break
        answers = {int(x["n"]): x for x in parse_json_items(choice["message"].get("content") or "", log)
                   if str(x.get("n", "")).isdigit()}
        for n, b in enumerate(chunk, start=1):
            a: Optional[Dict[str, Any]] = answers.get(n)
            if a is None:
                continue  # unanswered: retried next run
            s = (a.get("summary") or "").strip()
            if s:
                b["summary"] = s[:400]
                b["summary_basis"] = a.get("basis") if a.get("basis") in ("description", "subjects", "title") else "title"
                counts["written"] += 1
                counts["by_basis"][b["summary_basis"]] = counts["by_basis"].get(b["summary_basis"], 0) + 1
            else:
                b["summary_checked"] = today()  # nothing to go on; don't retry every run
                counts["no_info"] += 1
        catalog.save()
        log(f"  batch {i // batch + 1}: {len(answers)}/{len(chunk)} answered, spent ${llm.spent:.3f}")
    return counts
