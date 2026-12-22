"""LLM review of each catalog entry:

1. Is it really about the game of Go? Entries that aren't (gomoku, shogi, unrelated books) are removed.
2. What kind of book is it, and is it relevant to *playing* Go (would reading it help you play or improve)?
   Non-relevant books (fiction, history/culture, memoirs, ...) stay in the data but are hidden on the sites by default.

Relevance is derived from the kind by a fixed table (KIND_RELEVANCE), so the policy lives in code, not in the prompt.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List

from .catalog import Catalog, today
from .llm import BudgetExceeded, OpenRouter, parse_json_items

# What helps you play Go better. Edit this table to change the policy; re-rating isn't needed for existing kinds
# (apply_relevance() recomputes relevance from kind on every review run).
KIND_RELEVANCE = {
    "problems": "relevant",        # tsumego, tesuji, any problem collection
    "opening": "relevant",         # joseki, fuseki, opening theory
    "middle_game": "relevant",     # fighting, attack/defence, invasion, shape, tactics
    "endgame": "relevant",         # yose
    "strategy": "relevant",        # general instruction, principles, proverbs, handicap play, improvement guides
    "game_records": "relevant",    # annotated games, title-match records, pro game collections
    "biography": "relevant",       # pro player biographies (usually with their games)
    "ai_theory": "relevant",       # AI-era play, combinatorial/mathematical Go theory
    "rules_intro": "relevant",     # rules, how to play, beginner introductions
    "reference": "relevant",       # dictionaries, encyclopedias of joseki/problems
    "periodical": "relevant",      # Go magazines/yearbooks with lessons and game commentary
    "fiction": "not_relevant",     # novels, manga, drama (Hikaru no Go, Misaeng)
    "culture_history": "not_relevant",  # history, sociology, culture, art of Go
    "memoir_essay": "not_relevant",     # memoirs, essays, Go as metaphor (business, life)
    "computing": "not_relevant",   # writing Go programs, computer science research (not about playing better)
    "other": "unsure",
}

PROMPT = """Below is a numbered list of catalog entries collected for a bibliography of books about the board game Go (weiqi 围棋/圍棋, baduk 바둑, igo 囲碁). Library subject tags are sometimes wrong, so some entries are about other things.

For each entry give:
1. "verdict":
   - "go": about Go (any aspect: instruction, game records, history, fiction, ...).
   - "mixed": a real part of it is about Go alongside other games (e.g. "Go and Go-Moku").
   - "not_go": about something else: gomoku / five-in-a-row / renju / wuziqi (五子棋), Chinese chess (象棋), shogi, chess, janggi, mahjong, the Go programming language, or an unrelated subject.
   - "unsure": cannot tell.
2. "kind" (for go/mixed/unsure), one of:
   problems (tsumego, tesuji, problem collections) | opening (joseki, fuseki) | middle_game (fighting, invasion, shape) | endgame (yose) | strategy (general instruction, principles, proverbs, handicap Go, improving your play) | game_records (annotated games, title matches, pro game collections) | biography (of Go players) | ai_theory (playing in the AI era, mathematical/combinatorial Go theory) | rules_intro (rules, how to play, beginner introductions) | reference (dictionaries, encyclopedias) | periodical (Go magazines, yearbooks) | fiction (novels, manga, drama) | culture_history (history, sociology, culture, art) | memoir_essay (memoirs, essays, Go as a metaphor for business or life) | computing (programming Go engines, computer-science research) | other

Romanized Japanese/Chinese/Korean titles are common: "Igo"/"Wei qi"/"Paduk" = Go, "tsumego"/"shikatsu" = life and death, "jōseki"/"dingshi" = joseki, "fuseki"/"buju" = opening, "yose"/"guanzi" = endgame, "tesuji"/"shoushin" = tactics, "kifu"/"qipu" = game records, "nyūmon"/"rumen" = introduction. "Wu zi qi" means gomoku, not Go.

Answer with only a JSON array, one object per entry: [{"n": 1, "verdict": "go", "kind": "problems", "reason": "short reason"}, ...]

Entries:
"""

TRUSTED_REVIEWERS = {"user", "ndc795"}  # human classifications: never removed by the LLM


def _describe(n: int, b: Dict[str, Any]) -> str:
    parts = [f"{n}. {b.get('title', '')}"]
    if b.get("subtitle"):
        parts.append(f"— {b['subtitle']}")
    meta = [", ".join(b.get("authors", [])[:3]), b.get("publisher"), str(b.get("year") or ""), b.get("language"),
            b.get("series")]
    parts.append("(" + "; ".join(m for m in meta if m) + ")")
    text = b.get("summary") or b.get("description")
    if text:
        parts.append("| " + text[:200].replace("\n", " "))
    return " ".join(parts)


def apply_relevance(catalog: Catalog) -> int:
    """(Re)derive each book's relevance from its kind. Returns how many books changed."""
    changed = 0
    for b in catalog.books.values():
        if b.get("kind"):
            r = KIND_RELEVANCE.get(b["kind"], "unsure")
            if b.get("relevance") != r:
                b["relevance"] = r
                changed += 1
    return changed


def review_catalog(llm: OpenRouter, catalog: Catalog, batch: int = 60, log: Callable[[str], None] = print) -> Dict[str, Any]:
    # English first, matching the catalog's priorities.
    todo = sorted((b for b in catalog.books.values() if not b.get("review") or not b.get("kind")),
                  key=lambda b: (b.get("language") != "eng", b["id"]))
    counts: Dict[str, Any] = {"reviewed": 0, "go": 0, "mixed": 0, "unsure": 0, "not_go": 0, "removed": [],
                              "relevant": 0, "not_relevant": 0}
    log(f"Reviewing {len(todo)} books (topic check + playing relevance)")
    for i in range(0, len(todo), batch):
        chunk = todo[i:i + batch]
        listing = "\n".join(_describe(n + 1, b) for n, b in enumerate(chunk))
        try:
            choice = llm.chat([{"role": "user", "content": PROMPT + listing}], max_tokens=16000, reasoning_effort="low")
        except BudgetExceeded:
            log("  review stopped: budget used")
            break
        verdicts = {int(x["n"]): x for x in parse_json_items(choice["message"].get("content") or "", log)
                    if str(x.get("n")).isdigit()}
        for n, b in enumerate(chunk, start=1):
            v = verdicts.get(n)
            if not v or v.get("verdict") not in ("go", "mixed", "unsure", "not_go"):
                continue  # unanswered: retried next run
            counts["reviewed"] += 1
            counts[v["verdict"]] += 1
            trusted = (b.get("review") or {}).get("by") in TRUSTED_REVIEWERS
            if v["verdict"] == "not_go" and not trusted:
                catalog.exclude(b["id"], reason=str(v.get("reason", ""))[:200], by="llm-review")
                counts["removed"].append(f"{b.get('title')} — {v.get('reason', '')}")
                continue
            if not b.get("review"):
                b["review"] = {"verdict": v["verdict"], "date": today()}
            kind = v.get("kind") if v.get("kind") in KIND_RELEVANCE else "other"
            b["kind"] = kind
            b["relevance"] = KIND_RELEVANCE[kind]
            counts[b["relevance"]] = counts.get(b["relevance"], 0) + 1
        catalog.save()
        log(f"  batch {i // batch + 1}: {len(verdicts)}/{len(chunk)} answered, removed so far {len(counts['removed'])}, "
            f"spent ${llm.spent:.3f}")
    apply_relevance(catalog)
    catalog.save()
    return counts
