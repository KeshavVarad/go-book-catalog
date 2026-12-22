"""CLI: python -m gobooks {harvest,review,summarize,restore,agent,export,stats,leads,run}"""
from __future__ import annotations

import argparse
import json
import os
import sys

from .catalog import Catalog
from .leads import Leads


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="gobooks", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("harvest", help="Bulk-import from Open Library (+ Google Books if keyed). No LLM, free.")
    a = sub.add_parser("agent", help="Work the lead queue with the LLM research agent.")
    for p in (a, sub.add_parser("run", help="harvest (if --harvest) + agent + export: what the cloud job runs.")):
        p.add_argument("--budget", type=float, default=float(os.environ.get("GOBOOKS_BUDGET_USD", "1.00")),
                       help="Max OpenRouter spend in USD for this run (default 1.00)")
        p.add_argument("--max-leads", type=int, default=int(os.environ.get("GOBOOKS_MAX_LEADS", "8")))
        p.add_argument("--max-steps", type=int, default=int(os.environ.get("GOBOOKS_MAX_STEPS", "40")),
                       help="Tool-calling turns per lead")
        p.add_argument("--model", default=os.environ.get("GOBOOKS_MODEL", "anthropic/claude-haiku-5.5"))
    sub.choices["run"].add_argument("--harvest", action="store_true")
    sm = sub.add_parser("summarize", help="Write short summaries for books that lack one (Open Library description + LLM).")
    sm.add_argument("--budget", type=float, default=0.25)
    sm.add_argument("--limit", type=int, default=400, help="Max books this run")
    sm.add_argument("--model", default=os.environ.get("GOBOOKS_MODEL", "anthropic/claude-haiku-5.5"))
    rs = sub.add_parser("restore", help="Put back a book the review removed (by id or title substring).")
    rs.add_argument("query")
    rv = sub.add_parser("review", help="LLM check that every unreviewed book is really about Go; removes the rest.")
    rv.add_argument("--budget", type=float, default=0.25)
    rv.add_argument("--model", default=os.environ.get("GOBOOKS_MODEL", "anthropic/claude-haiku-5.5"))
    sub.add_parser("export", help="Write data/books.csv, data/offers.csv, CATALOG.md, docs/index.html")
    sub.add_parser("stats", help="Show catalog and lead-queue stats")
    l = sub.add_parser("leads", help="Show or add leads")
    l.add_argument("--add", help="Queue a new lead (instruction text)")
    l.add_argument("--priority", type=int, default=30)
    args = ap.parse_args(argv)

    if args.cmd == "harvest":
        from .harvest import run_all
        print(json.dumps(run_all(Catalog()), indent=1))
    if args.cmd in ("agent", "run"):
        if args.cmd == "run" and args.harvest:
            from .harvest import run_all
            print(json.dumps(run_all(Catalog()), indent=1))
        elif args.cmd == "run":
            # Daily: the next slice of CiNii records (no-op without CINII_APPID); the full harvest runs weekly.
            from .libraries import cinii
            cat = Catalog()
            print(json.dumps({"cinii": cinii(cat)}, indent=1))
        review_spent = 0.0
        if args.cmd == "run":
            # Weed out non-Go books (new harvest/agent entries) before researching; capped at a quarter of the budget.
            review_spent = _review(min(0.25, args.budget / 4), args.model)
            # Then summaries for up to 400 books without one (Open Library lookups dominate the time: ~10 min).
            review_spent += _summarize(min(0.15, args.budget / 5), args.model, limit=400)
        from .agent import run_agent
        res = run_agent(max(0.0, args.budget - review_spent), args.max_leads, args.max_steps, args.model)
        _log_run(res, args)
        print(json.dumps({k: v for k, v in res.items() if k != "leads_worked"}, indent=1, ensure_ascii=False))
    if args.cmd == "restore":
        cat = Catalog()
        found = cat.restore(args.query)
        if len(found) == 1:
            cat.save()
            print(f"Restored: {found[0]['title']} -> {found[0]['restored_id']}")
        else:
            print(f"{len(found)} excluded entries match; give an exact id:" if found else "No excluded entry matches.")
            for e in found:
                print(f"  {e['id']}  {e.get('title')}  ({e.get('reason')})")
            return 1
    if args.cmd == "summarize":
        _summarize(args.budget, args.model, args.limit)
    if args.cmd == "review":
        _review(args.budget, args.model)
    if args.cmd in ("export", "run", "harvest", "review", "restore", "summarize"):
        from .export import export_all
        print(json.dumps(export_all(Catalog()), indent=1))
    if args.cmd == "stats":
        print(json.dumps({"catalog": Catalog().stats(), "leads": Leads().counts()}, indent=1, ensure_ascii=False))
    if args.cmd == "leads":
        leads = Leads()
        if args.add:
            print("queued" if leads.add(args.add, priority=args.priority, origin="user") else "already queued")
            leads.save()
        for x in sorted(leads.items.values(), key=lambda x: (x["status"] != "open", x["priority"])):
            print(f"{x['status']:9} p{x['priority']:<3} {x['id']}  {x['text'][:110]}")
    return 0


def _review(budget: float, model: str) -> float:
    """Run the relevance review; returns dollars spent."""
    from .llm import OpenRouter
    from .review import review_catalog
    llm = OpenRouter(model=model, budget_usd=budget)
    res = review_catalog(llm, Catalog())
    print(json.dumps({**res, "spent_usd": round(llm.spent, 4)}, indent=1, ensure_ascii=False))
    return llm.spent


def _summarize(budget: float, model: str, limit: int) -> float:
    """Write summaries; returns dollars spent."""
    from .llm import OpenRouter
    from .summarize import summarize_catalog
    llm = OpenRouter(model=model, budget_usd=budget)
    res = summarize_catalog(llm, Catalog(), limit=limit)
    print(json.dumps({**res, "spent_usd": round(llm.spent, 4)}, indent=1, ensure_ascii=False))
    return llm.spent


def _log_run(res, args) -> None:
    """Append one entry per agent run to data/runs.json (read by the web tracker)."""
    import datetime
    from .catalog import DATA_DIR
    from .leads import Leads
    path = os.path.join(DATA_DIR, "runs.json")
    try:
        with open(path, encoding="utf-8") as f:
            runs = json.load(f)
    except (FileNotFoundError, ValueError):
        runs = []
    runs.append({
        "finished": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "github_run_id": os.environ.get("GITHUB_RUN_ID"),
        "model": args.model,
        "budget_usd": args.budget,
        "harvest": bool(getattr(args, "harvest", False)),
        **{k: res.get(k) for k in ("spent_usd", "llm_calls", "searches", "minutes")},
        "catalog": {k: v for k, v in res.get("catalog", {}).items() if k != "by_language"},
        "leads_queue": Leads().counts(),
        "leads_worked": [{k: x.get(k) for k in ("lead", "status", "summary", "added", "merged", "offers_added", "new_leads")}
                         for x in res.get("leads_worked", [])],
    })
    with open(path, "w", encoding="utf-8") as f:
        json.dump(runs, f, ensure_ascii=False, indent=1)
        f.write("\n")


if __name__ == "__main__":
    sys.exit(main())
