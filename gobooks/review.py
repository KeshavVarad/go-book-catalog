"""LLM relevance review: is each catalog entry really a book about the game of Go? Removes the ones that aren't."""
from __future__ import annotations

import json
import re
from typing import Any, Callable, Dict, List

from .catalog import Catalog, today
from .llm import BudgetExceeded, OpenRouter, parse_json_items

PROMPT = """Below is a numbered list of catalog entries collected for a bibliography of books about the board game Go (weiqi 围棋/圍棋, baduk 바둑, igo 囲碁). Library subject tags are sometimes wrong, so some entries are about other things.

Classify each entry:
- "go": mainly about Go. Includes Go problems, strategy, game records, history, culture, biographies of Go players, Go and AI/mathematics, Go fiction and manga (e.g. Hikaru no Go), Go magazines and yearbooks.
- "mixed": a real part of it is about Go alongside other games (e.g. "Go and Go-Moku", a board-game compendium with a major Go section).
- "not_go": about something else: gomoku / five-in-a-row / renju / wuziqi (五子棋), Chinese chess (象棋), shogi, chess, janggi, mahjong, card games, the Go programming language, or an unrelated subject.
- "unsure": cannot tell from the information given.

Romanized Japanese/Chinese/Korean titles are common (e.g. "Igo", "Jōseki", "Tsumego", "Wei qi", "Paduk" mean Go). "Wu zi qi" means gomoku, not Go.

Answer with only a JSON array, one object per entry: [{"n": 1, "verdict": "go", "reason": "short reason"}, ...]

Entries:
"""


def _describe(n: int, b: Dict[str, Any]) -> str:
    parts = [f"{n}. {b.get('title', '')}"]
    if b.get("subtitle"):
        parts.append(f"— {b['subtitle']}")
    meta = [", ".join(b.get("authors", [])[:3]), b.get("publisher"), str(b.get("year") or ""), b.get("language")]
    parts.append("(" + "; ".join(m for m in meta if m) + ")")
    if b.get("description"):
        parts.append("| " + b["description"][:160].replace("\n", " "))
    return " ".join(parts)


def _parse(text: str) -> List[Dict[str, Any]]:
    m = re.search(r"\[.*\]", text or "", re.S)
    if not m:
        return []
    try:
        v = json.loads(m.group())
        return [x for x in v if isinstance(x, dict) and "n" in x]
    except json.JSONDecodeError:
        return []


def review_catalog(llm: OpenRouter, catalog: Catalog, batch: int = 60, log: Callable[[str], None] = print) -> Dict[str, Any]:
    todo = [b for b in catalog.books.values() if not b.get("review")]
    counts = {"reviewed": 0, "go": 0, "mixed": 0, "unsure": 0, "not_go": 0, "removed": []}
    log(f"Reviewing {len(todo)} unreviewed books")
    for i in range(0, len(todo), batch):
        chunk = todo[i:i + batch]
        listing = "\n".join(_describe(n + 1, b) for n, b in enumerate(chunk))
        try:
            choice = llm.chat([{"role": "user", "content": PROMPT + listing}], max_tokens=8000)
        except BudgetExceeded:
            log("  review stopped: budget used")
            break
        verdicts = {int(x["n"]): x for x in parse_json_items(choice["message"].get("content") or "", log) if str(x.get("n")).isdigit()}
        for n, b in enumerate(chunk, start=1):
            v = verdicts.get(n)
            if not v or v.get("verdict") not in ("go", "mixed", "unsure", "not_go"):
                continue  # unanswered: stays unreviewed and is retried next run
            counts["reviewed"] += 1
            counts[v["verdict"]] += 1
            if v["verdict"] == "not_go":
                catalog.exclude(b["id"], reason=str(v.get("reason", ""))[:200], by="llm-review")
                counts["removed"].append(f"{b.get('title')} — {v.get('reason', '')}")
            else:
                b["review"] = {"verdict": v["verdict"], "date": today()}
        catalog.save()
        log(f"  batch {i // batch + 1}: {len(verdicts)}/{len(chunk)} answered, removed so far {len(counts['removed'])}, "
            f"spent ${llm.spent:.3f}")
    return counts
