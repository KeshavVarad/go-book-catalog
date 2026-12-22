# Go / Weiqi / Baduk Book Catalog Agent

An agent that keeps searching for Go books (English first, then every other language) and records
**title, authors, language, publisher, year, ISBN, and sourcing offers (seller, price, currency, condition, URL)**.
It never buys anything.

Outputs (rebuilt on every run):

| File | What |
|---|---|
| `data/catalog.json` | Master record: one entry per book, with merged offers and reference links |
| `data/books.csv` | One row per book with its lowest price and where to buy it (opens in Excel/Sheets) |
| `data/offers.csv` | One row per seller offer |
| `CATALOG.md` | Readable table, English section first |
| `docs/index.html` | Searchable, sortable catalog page (works offline; serve it with GitHub Pages) |
| `data/leads.json` | The agent's research queue, including what each lead found |
| `data/excluded.json` | Entries removed as not being about Go (gomoku, chess, …) with the reason; never re-added |

## How it works

```
             ┌─────────────── free, no LLM ────────────────┐
harvest ───▶ │ Open Library subject/title queries (~1,100   │──┐
             │ books, all languages) + Google Books if keyed│  │
             └─────────────────────────────────────────────┘  ▼
                                                        data/catalog.json  ◀── dedup by ISBN, else
             ┌──────────────── LLM agent ──────────────────┐  ▲              title + author + language
agent  ───▶  │ pops the next lead (English sources first),  │──┘
             │ web_search · fetch_page · bibliographic_lookup│
             │ catalog_search · add_books · add_leads · finish│──▶ data/leads.json (queues new sources it finds)
             └─────────────────────────────────────────────┘
export ───▶ CSVs, CATALOG.md, docs/index.html
```

* **Lead queue** (`gobooks/leads.py`): seeded with about 30 starting points: Go retailers and publishers (Yellow Mountain
  Imports, Kiseido, Slate & Shell, Hinoki, SmartGo Books), Sensei's Library, Amazon/AbeBooks for rare and out-of-print titles,
  topics (tsumego, joseki, history, AI), then Japanese, Chinese, Korean and European markets. English leads have priority 10–30
  and other languages 40–70. The agent adds new leads as it finds sources, so the queue keeps growing.
* **One fresh conversation per lead**, with page dumps older than the last 4 removed from the context, so cost stays roughly
  constant per lead.
* **Library catalogs**: the weekly harvest also pulls every book the National Diet Library classes as Go (NDC 795,
  ~5,200 titles, with original list prices), and, with `CINII_APPID`, Japanese university holdings from CiNii Books
  (a few hundred records per daily run). Japanese records are matched to romanized Open Library entries through
  their kana readings, so the same book isn't listed twice.
* **Relevance check**: library subject tags are sometimes wrong (e.g. gomoku books filed under "Go (Game)"). Titles naming
  another game (gomoku, renju, chess, shogi, mahjong, …) are rejected unless they also name Go, and every new entry gets a cheap
  LLM review (`python -m gobooks review`, run automatically at the start of each cloud run) that removes non-Go books.
* **Relevance to playing**: the review also labels each book's kind (problems, opening, strategy, game records,
  biography, AI & theory, rules & intro, reference, periodical, fiction, history & culture, memoir, computing). The table
  `KIND_RELEVANCE` in `gobooks/review.py` turns that into relevant / not relevant. The sites show only books that help you
  play by default (switch to "Everything" to see the rest); fiction, history and memoirs stay in the data files.
* **Summaries**: each book gets a 1–2 sentence English summary. The agent writes one from the publisher/shop page it reads;
  for everything else `python -m gobooks summarize` (run automatically, up to 400 books per cloud run) pulls the Open Library
  description and subject headings and has the LLM condense them. `summary_basis` records what it rests on: `page`,
  `description`, `subjects`, or `title` (worded "Appears to be …"). Books with nothing to go on are left without one.
* **Guardrails**: the agent may record a price only if it saw it on a page in that same task. Fetches obey `robots.txt`, wait 1.5 s
  between requests to a host, and give up on a URL after two failures. Each run has a hard dollar budget.

## Run locally

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m gobooks harvest                 # free bulk import + export
export OPENROUTER_API_KEY=sk-or-...                 # https://openrouter.ai/keys
.venv/bin/python -m gobooks agent --budget 0.50 --max-leads 2
.venv/bin/python -m gobooks export
.venv/bin/python -m gobooks stats
.venv/bin/python -m gobooks leads --add "Catalog Go books sold by <shop> (<url>) with prices." --priority 15
```

Settings (environment variables or CLI flags):

| Variable | Default | Notes |
|---|---|---|
| `OPENROUTER_API_KEY` | — | required for `agent` / `run` |
| `GOBOOKS_MODEL` | `anthropic/claude-haiku-5.5` | any OpenRouter model with tool calling, e.g. `anthropic/claude-sonnet-5.5` for more careful extraction |
| `GOBOOKS_BUDGET_USD` | `1.00` | hard stop per run |
| `GOBOOKS_MAX_LEADS` / `GOBOOKS_MAX_STEPS` | `8` / `40` | leads per run / tool turns per lead |
| `GOBOOKS_SEARCH_ENGINE` | `exa` | OpenRouter web plugin engine (`exa`, `parallel`, `perplexity`, `native`) |
| `TAVILY_API_KEY` or `BRAVE_API_KEY` | — | if set, searches go to that provider instead of OpenRouter |
| `GOOGLE_BOOKS_API_KEY` | — | enables the Google Books harvester (the keyless quota is usually used up) |
| `CINII_APPID` | — | enables the CiNii Books harvester (Japanese university libraries); free application ID from CiNii |

## Run it in the cloud (recommended: GitHub Actions)

`.github/workflows/catalog.yml` runs daily at 06:17 UTC. It re-runs the free harvest on Sundays, works the lead queue up to the
budget, and commits the updated catalog back to the repo. Your computer doesn't need to be on.

1. Push this folder to a GitHub repo.
2. Under **Settings → Secrets and variables → Actions**, add the secret `OPENROUTER_API_KEY`. `TAVILY_API_KEY`,
   `GOOGLE_BOOKS_API_KEY`, and the variables `GOBOOKS_MODEL`, `GOBOOKS_BUDGET_USD` and `GOBOOKS_MAX_LEADS` are optional.
3. Optional: under **Settings → Pages**, set the source to `main` and the folder to `/docs`. The catalog page is then served
   at `https://<you>.github.io/<repo>/`.
4. **Actions → Grow Go book catalog → Run workflow** starts a run immediately and lets you set the budget for that run.

Why GitHub Actions rather than a server:

* Compute is free for public repos, and private repos get a monthly allowance of free minutes (2,000 at the time of writing).
  A run here mostly waits on the network, at roughly 10–60 minutes per run.
* No database or server to maintain. The git history records every catalog change, and Pages hosts the viewer.
* Caveats: scheduled runs can start several minutes late, and GitHub disables schedules after 60 days without repo activity.
  The bot's own commits count as activity, so the schedule stays on.

Other options if you outgrow it: Modal (serverless Python with cron schedules), or Render/Railway cron jobs. Each needs
somewhere persistent to keep the catalog, such as object storage or a small database.

## Tracker web app (Vercel)

`web/` is a static, mobile-friendly app with two tabs: **Catalog** (search and filter by language, offers and price, with a
detail sheet for each book) and **Agent** (live GitHub Actions status, the lead queue, catalog growth, and run history from
`data/runs.json`, which each agent run appends to). It reads `data/*.json` straight from this public repo, so a new daily
run shows up without a redeploy.

```bash
cd web && vercel --prod      # first time: `vercel login`, then accept the prompts to create the project
```

## Cost

* Harvesting is free.
* Agent: on Claude Haiku 5.5 via OpenRouter, tokens cost $0.10 per million in and $0.50 per million out. Each web search costs
  about $0.007 with the default Exa engine. A 40-turn lead is estimated at **$0.10–0.30**, so the default $1/day budget works
  4–8 leads a day, or about **$30/month at most**. This estimate has not been measured yet: the end of each run prints the
  actual spend, which is read from OpenRouter's `usage.cost`.
