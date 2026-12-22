// Go Book Catalog tracker. Reads the catalog straight from the GitHub repo, so it
// shows each daily agent run as soon as the run commits, with no redeploy.
const REPO = "KeshavVarad/go-book-catalog";
const BRANCH = "main";
const WORKFLOW = "catalog.yml";
const CRON = { hour: 6, minute: 17 }; // keep in step with .github/workflows/catalog.yml
const RAW = `https://raw.githubusercontent.com/${REPO}/${BRANCH}/data/`;
const API = `https://api.github.com/repos/${REPO}`;
const PAGE = 60;

const LANGS = {
  eng: "English", jpn: "Japanese", chi: "Chinese", kor: "Korean", fre: "French", ger: "German",
  spa: "Spanish", ita: "Italian", rus: "Russian", dut: "Dutch", pol: "Polish", cze: "Czech",
  por: "Portuguese", swe: "Swedish", hun: "Hungarian", rum: "Romanian", tib: "Tibetan", hin: "Hindi",
  heb: "Hebrew", ara: "Arabic", kan: "Kannada", vie: "Vietnamese", tha: "Thai", und: "Unknown",
};
const STATUS = {
  open: { label: "Open", color: "var(--neutral)" },
  partial: { label: "Partial", color: "var(--warning)" },
  done: { label: "Done", color: "var(--good)" },
  dead_end: { label: "Dead end", color: "var(--critical)" },
};

const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const nf = new Intl.NumberFormat();
const langName = (c) => LANGS[c] || (c ? c.toUpperCase() : "Unknown");
const safeUrl = (u) => (/^https?:\/\//i.test(u || "") ? u : null);

let state = { books: [], generated: "", leads: [], runs: [], ghRuns: [], shown: PAGE };

function money(price, currency) {
  if (price == null || price === "") return "";
  if (Number(price) === 0) return "Free";
  try { return new Intl.NumberFormat(undefined, { style: "currency", currency: currency || "USD", maximumFractionDigits: 2 }).format(price); }
  catch { return `${price} ${currency || ""}`.trim(); }
}
function bestOffer(b) {
  const priced = (b.offers || []).filter((o) => o.price != null && o.price !== "" && Number(o.price) > 0);
  if (!priced.length) return null;
  return priced.sort((x, y) => (x.currency !== "USD") - (y.currency !== "USD") || x.price - y.price)[0];
}
function ago(iso) {
  const s = (Date.now() - new Date(iso)) / 1000;
  if (s < 60) return "just now";
  const units = [[86400, "day"], [3600, "hour"], [60, "minute"]];
  for (const [n, u] of units) if (s >= n) { const v = Math.floor(s / n); return `${v} ${u}${v > 1 ? "s" : ""} ago`; }
}
function nextCron() {
  const now = new Date();
  const t = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate(), CRON.hour, CRON.minute));
  if (t <= now) t.setUTCDate(t.getUTCDate() + 1);
  return t;
}

async function getJSON(url, fallback) {
  try {
    const r = await fetch(url, { cache: "no-store" });
    if (!r.ok) throw new Error(`${r.status} ${url}`);
    return await r.json();
  } catch (e) {
    if (fallback !== undefined) return fallback;
    throw e;
  }
}

async function load() {
  $("#refresh").classList.add("spin");
  const bust = `?t=${Math.floor(Date.now() / 60000)}`;
  try {
    const [cat, leads, runs, gh] = await Promise.all([
      getJSON(RAW + "catalog.json" + bust),
      getJSON(RAW + "leads.json" + bust, []),
      getJSON(RAW + "runs.json" + bust, []),
      getJSON(`${API}/actions/workflows/${WORKFLOW}/runs?per_page=10`, { workflow_runs: [] }),
    ]);
    state = { ...state, books: cat.books || [], generated: cat.generated, leads, runs, ghRuns: gh.workflow_runs || [] };
    $("#updated").textContent = `${nf.format(state.books.length)} books · catalog updated ${cat.generated}`;
    fillLanguages();
    renderCatalog();
    renderAgent();
  } catch (e) {
    $("#updated").textContent = "Could not load the catalog";
    $("#books").innerHTML = `<li class="err">Couldn't load data from GitHub (${esc(e.message)}). Check your connection and press ↻.</li>`;
  } finally {
    $("#refresh").classList.remove("spin");
  }
  schedulePoll();
}

// ---------- Catalog ----------
function fillLanguages() {
  const counts = {};
  for (const b of state.books) counts[b.language || "und"] = (counts[b.language || "und"] || 0) + 1;
  const sel = $("#lang"), cur = sel.value;
  sel.innerHTML = `<option value="">All languages</option>` + Object.entries(counts)
    .sort((a, b) => b[1] - a[1])
    .map(([c, n]) => `<option value="${esc(c)}">${esc(langName(c))} (${n})</option>`).join("");
  sel.value = cur;
}

function filtered() {
  const q = $("#q").value.trim().toLowerCase();
  const terms = q ? q.split(/\s+/) : [];
  const lang = $("#lang").value, has = $("#has").value, sort = $("#sort").value, rel = $("#rel").value;
  let list = state.books.filter((b) => {
    if (lang && (b.language || "und") !== lang) return false;
    // Relevance comes from the review pass (gobooks/review.py); unrated books count as relevant.
    if (rel === "play" && b.relevance === "not_relevant") return false;
    if (rel === "other" && b.relevance !== "not_relevant") return false;
    if (has === "offers" && !(b.offers || []).length) return false;
    if (has === "priced" && !bestOffer(b)) return false;
    if (terms.length) {
      const hay = (b._hay ??= [b.title, b.subtitle, b.original_title, b.summary, ...(b.authors || []), b.publisher, b.isbn13, b.isbn10, b.year]
        .filter(Boolean).join(" ").toLowerCase());
      return terms.every((t) => hay.includes(t));
    }
    return true;
  });
  const byTitle = (a, b) => (a.title || "").localeCompare(b.title || "");
  const cmp = {
    title: byTitle,
    "year-desc": (a, b) => (b.year || 0) - (a.year || 0) || byTitle(a, b),
    "year-asc": (a, b) => (a.year || 9999) - (b.year || 9999) || byTitle(a, b),
    recent: (a, b) => (b.first_seen || "").localeCompare(a.first_seen || "") || byTitle(a, b),
    price: (a, b) => {
      const x = bestOffer(a), y = bestOffer(b);
      if (!x || !y) return !x - !y || byTitle(a, b);
      return (x.currency !== "USD") - (y.currency !== "USD") || x.currency.localeCompare(y.currency) || x.price - y.price;
    },
  }[sort];
  return list.sort(cmp);
}

function renderCatalog() {
  const books = state.books;
  const langs = new Set(books.map((b) => b.language || "und"));
  const offers = books.filter((b) => (b.offers || []).length).length;
  const priced = books.filter(bestOffer).length;
  $("#cat-tiles").innerHTML = [
    [nf.format(books.length), "Books"],
    [nf.format(langs.size), "Languages"],
    [nf.format(offers), "With offers"],
    [nf.format(priced), "With a price"],
  ].map(([v, k]) => `<div class="tile"><div class="v">${v}</div><div class="k">${k}</div></div>`).join("");
  renderList();
}

function renderList() {
  const list = filtered();
  state.list = list;
  $("#count").textContent = `${nf.format(list.length)} ${list.length === 1 ? "book" : "books"}`;
  if (!list.length) { $("#books").innerHTML = `<li class="empty">No books match.</li>`; $("#more").hidden = true; return; }
  $("#books").innerHTML = list.slice(0, state.shown).map((b, i) => {
    const o = bestOffer(b);
    const n = (b.offers || []).length;
    return `<li class="book" data-i="${i}" tabindex="0">
      <div class="t">${esc(b.title)}${b.subtitle ? `<span class="a">: ${esc(b.subtitle)}</span>` : ""}</div>
      <div class="price">${o ? esc(money(o.price, o.currency)) : ""}</div>
      <div class="a">${esc((b.authors || []).slice(0, 3).join(", ") || "Unknown author")}</div>
      ${b.summary ? `<div class="sum">${esc(b.summary)}</div>` : ""}
      <div class="meta">
        ${KINDS[b.kind] ? `<span class="chip">${esc(KINDS[b.kind])}</span>` : ""}
        <span class="chip">${esc(langName(b.language))}</span>
        ${b.year ? `<span class="chip">${esc(b.year)}</span>` : ""}
        ${b.publisher ? `<span class="chip">${esc(b.publisher.slice(0, 32))}</span>` : ""}
        ${n ? `<span class="chip">${n} offer${n > 1 ? "s" : ""}</span>` : ""}
      </div></li>`;
  }).join("");
  $("#more").hidden = list.length <= state.shown;
  $("#more").textContent = `Show more (${nf.format(list.length - state.shown)} left)`;
}

// Book kinds from the review pass.
const KINDS = {
  problems: "Problems", opening: "Opening & joseki", middle_game: "Middle game", endgame: "Endgame", strategy: "Strategy",
  game_records: "Game records", biography: "Biography", ai_theory: "AI & theory", rules_intro: "Rules & intro",
  reference: "Reference", periodical: "Periodical", fiction: "Fiction", culture_history: "History & culture",
  memoir_essay: "Memoir & essays", computing: "Computing",
};

// How each summary was produced (see gobooks/summarize.py), so readers know how far to trust it.
const SUMMARY_BASIS = {
  page: "Summary from the publisher or seller's page",
  description: "Summary condensed from a library description",
  subjects: "Summary inferred from library subject headings",
  title: "Summary inferred from the title only",
};

function openBook(b) {
  const rows = [
    ["Kind", KINDS[b.kind]], ["Authors", (b.authors || []).join(", ")], ["Language", langName(b.language)], ["Publisher", b.publisher],
    ["Year", b.year], ["Pages", b.pages], ["ISBN-13", b.isbn13], ["ISBN-10", b.isbn10],
    ["Original title", b.original_title], ["Sources", (b.sources || []).join(", ")],
    ["First seen", b.first_seen], ["Updated", b.updated],
  ].filter(([, v]) => v);
  const offers = (b.offers || []).slice().sort((x, y) => (Number(x.price) || 1e9) - (Number(y.price) || 1e9));
  const refs = Object.entries(b.refs || {}).filter(([, u]) => safeUrl(u));
  $("#detail-body").innerHTML = `
    <button class="close" aria-label="Close">✕</button>
    <h3>${esc(b.title)}</h3>
    ${b.subtitle ? `<div class="sub">${esc(b.subtitle)}</div>` : ""}
    ${b.summary ? `<p class="summary">${esc(b.summary)}</p>
      <div class="basis">${esc(SUMMARY_BASIS[b.summary_basis] || "Summary")}</div>` : ""}
    <dl>${rows.map(([k, v]) => `<dt>${k}</dt><dd>${esc(v)}</dd>`).join("")}</dl>
    <h2>Offers</h2>
    ${offers.length ? offers.map((o) => {
      const u = safeUrl(o.url);
      const tag = u ? `a href="${esc(u)}" target="_blank" rel="noopener"` : "div";
      return `<${tag} class="offer"><span class="s">${esc(o.seller || "Seller")}</span>
        <span class="p">${esc(money(o.price, o.currency)) || "—"}</span>
        <span class="m">${esc([o.condition, o.format, o.availability, o.checked && `checked ${o.checked}`].filter(Boolean).join(" · "))}</span>
      </${tag.split(" ")[0]}>`;
    }).join("") : `<p class="sub">No offers found yet. The agent adds prices as it works retailer leads.</p>`}
    ${refs.length ? `<div class="refs">${refs.map(([k, u]) => `<a href="${esc(u)}" target="_blank" rel="noopener">${esc(k)} ↗</a>`).join("")}</div>` : ""}`;
  const d = $("#detail");
  d.showModal();
  d.querySelector(".close").onclick = () => d.close();
}

// ---------- Agent ----------
function renderAgent() {
  renderStatus();
  const leads = state.leads;
  const c = { open: 0, partial: 0, done: 0, dead_end: 0 };
  for (const l of leads) {
    const s = l.status === "open" && l.attempts > 0 ? "partial" : l.status;
    c[s] = (c[s] || 0) + 1;
  }
  const spent = state.runs.reduce((s, r) => s + (r.spent_usd || 0), 0);
  const worked = leads.filter((l) => l.attempts > 0).length;
  $("#agent-tiles").innerHTML = [
    [nf.format(worked), "Leads worked"],
    [nf.format(c.open + c.partial), "Leads waiting"],
    [nf.format(state.runs.length), "Agent runs logged"],
    [`$${spent.toFixed(2)}`, "Total LLM spend"],
  ].map(([v, k]) => `<div class="tile"><div class="v">${v}</div><div class="k">${k}</div></div>`).join("");

  const total = leads.length || 1;
  const order = ["done", "partial", "dead_end", "open"];
  $("#queue-bar").innerHTML = `
    <div class="segbar" role="img" aria-label="${order.map((s) => `${STATUS[s].label}: ${c[s]}`).join(", ")}">
      ${order.filter((s) => c[s]).map((s) => `<span style="width:${(c[s] / total) * 100}%;background:${STATUS[s].color}" title="${STATUS[s].label}: ${c[s]}"></span>`).join("")}
    </div>
    <div class="legend">${order.map((s) => `<span><i style="background:${STATUS[s].color}"></i>${STATUS[s].label} <b>${c[s]}</b></span>`).join("")}</div>`;
  renderLeads();
  renderRuns();
  renderGrowth();
}

function renderStatus() {
  const r = state.ghRuns[0];
  const next = nextCron();
  const nextTxt = `Next scheduled run ${next.toLocaleString(undefined, { weekday: "short", hour: "numeric", minute: "2-digit" })}`;
  let badge, title, desc;
  if (!r) {
    badge = `<div class="badge" style="background:var(--neutral)">·</div>`;
    title = "No run information";
    desc = `GitHub's API didn't return workflow runs (it allows 60 requests an hour without signing in). ${nextTxt}.`;
  } else if (r.status !== "completed") {
    badge = `<div class="badge running">▶</div>`;
    title = r.status === "in_progress" ? "Agent is running now" : `Agent run ${r.status.replace("_", " ")}`;
    desc = `Started ${ago(r.run_started_at || r.created_at)} (${esc(r.event === "schedule" ? "scheduled" : "manual")}). New books appear here once the run commits.`;
  } else {
    const ok = r.conclusion === "success";
    badge = `<div class="badge" style="background:${ok ? "var(--good)" : "var(--critical)"}">${ok ? "✓" : "!"}</div>`;
    title = ok ? "Last run succeeded" : `Last run: ${r.conclusion || "unknown"}`;
    desc = `Finished ${ago(r.updated_at)}. ${nextTxt}.`;
  }
  const link = r ? `<a href="${esc(r.html_url)}" target="_blank" rel="noopener">View on GitHub ↗</a>` :
    `<a href="https://github.com/${REPO}/actions" target="_blank" rel="noopener">GitHub Actions ↗</a>`;
  $("#status").innerHTML = `${badge}<div><div class="title">${title}</div><div class="desc">${desc}</div>
    <div class="desc" style="margin-top:4px">${link} · <a href="https://github.com/${REPO}/actions/workflows/${WORKFLOW}" target="_blank" rel="noopener">Run it now ↗</a></div></div>`;
}

function renderLeads() {
  const f = $("#lead-filter").value;
  const st = (l) => (l.status === "open" && l.attempts > 0 ? "partial" : l.status);
  const rank = { partial: 0, open: 1, done: 2, dead_end: 3 };
  const list = state.leads.filter((l) => !f || st(l) === f)
    .sort((a, b) => rank[st(a)] - rank[st(b)] || (b.last_run || "").localeCompare(a.last_run || "") || a.priority - b.priority);
  $("#leads").innerHTML = list.length ? list.map((l) => {
    const s = STATUS[st(l)] || STATUS.open;
    const r = l.result || {};
    const res = l.result ? `+${r.added || 0} books · ${r.merged || 0} merged · ${r.offers_added || 0} offers · ${r.new_leads || 0} new leads` : "";
    return `<li><div class="lead-head">
        <span class="status-pill" style="--c:${s.color}">${s.label}</span>
        <span class="chip">p${l.priority}</span><span class="chip">${esc(l.kind)}</span>
        ${l.origin === "agent" ? `<span class="chip">found by agent</span>` : ""}
        ${l.last_run ? `<span class="chip">${esc(l.last_run)}</span>` : ""}
      </div>
      <div class="lead-text">${esc(l.text)}</div>
      ${res ? `<div class="lead-sum"><b>${res}</b></div>` : ""}
      ${l.summary ? `<div class="lead-sum clamp" title="Tap to expand">${esc(l.summary)}</div>` : ""}</li>`;
  }).join("") : `<li class="empty">No leads here.</li>`;
}

function renderRuns() {
  const runs = state.runs.slice().reverse();
  if (!runs.length) {
    $("#runs").innerHTML = `<li class="empty">No agent runs logged yet. Each run adds an entry here once it commits.</li>`;
    return;
  }
  $("#runs").innerHTML = runs.map((r) => {
    const worked = r.leads_worked || [];
    const added = worked.reduce((s, x) => s + (x.added || 0), 0);
    const offers = worked.reduce((s, x) => s + (x.offers_added || 0), 0);
    const gh = r.github_run_id ? ` · <a href="https://github.com/${REPO}/actions/runs/${esc(r.github_run_id)}" target="_blank" rel="noopener">log ↗</a>` : "";
    return `<li><div class="row">
        <span class="when">${esc(new Date(r.finished).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }))}${r.harvest ? " · harvest" : ""}</span>
        <span class="nums">$${(r.spent_usd || 0).toFixed(3)} · ${r.minutes ?? "?"} min${gh}</span>
      </div>
      <div class="nums">${worked.length} leads · +${added} books · +${offers} offers · catalog ${nf.format(r.catalog?.books || 0)} · ${esc(r.model || "")}</div>
      ${worked.length ? `<details><summary>Leads worked</summary><ul>${worked.map((x) => {
        const l = state.leads.find((y) => y.id === x.lead);
        return `<li><b>${esc((STATUS[x.status] || {}).label || x.status)}</b>: ${esc((l?.text || x.lead).slice(0, 140))}</li>`;
      }).join("")}</ul></details>` : ""}</li>`;
  }).join("");
}

// Cumulative catalog size by the day each book was first seen. One series: no legend.
function renderGrowth() {
  const el = $("#growth");
  const perDay = {};
  for (const b of state.books) if (b.first_seen) perDay[b.first_seen] = (perDay[b.first_seen] || 0) + 1;
  const days = Object.keys(perDay).sort();
  let run = 0;
  const pts = days.map((d) => ({ d, added: perDay[d], total: (run += perDay[d]) }));
  if (pts.length < 2) {
    const p = pts[0];
    el.innerHTML = `<p class="sub">${p ? `${nf.format(p.total)} books, all first seen ${esc(p.d)}.` : "No data yet."}
      The chart fills in as daily agent runs add books.</p>`;
    return;
  }
  const W = 640, H = 220, m = { l: 44, r: 12, t: 12, b: 26 };
  const t0 = new Date(pts[0].d), t1 = new Date(pts.at(-1).d);
  const x = (d) => m.l + ((new Date(d) - t0) / (t1 - t0 || 1)) * (W - m.l - m.r);
  const maxY = Math.max(...pts.map((p) => p.total));
  const step = Math.pow(10, Math.floor(Math.log10(maxY || 1)));
  const top = Math.ceil(maxY / step) * step;
  const y = (v) => H - m.b - (v / top) * (H - m.t - m.b);
  const ticks = [0, top / 2, top];
  const line = pts.map((p, i) => `${i ? "L" : "M"}${x(p.d).toFixed(1)},${y(p.total).toFixed(1)}`).join("");
  const area = `${line}L${x(pts.at(-1).d)},${y(0)}L${x(pts[0].d)},${y(0)}Z`;
  const fmtD = (d) => new Date(d + "T00:00:00").toLocaleDateString(undefined, { month: "short", day: "numeric" });
  el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Catalog size grew from ${pts[0].total} to ${pts.at(-1).total} books">
    <g class="grid">${ticks.map((t) => `<line x1="${m.l}" x2="${W - m.r}" y1="${y(t)}" y2="${y(t)}"/>`).join("")}</g>
    <g class="axis">${ticks.map((t) => `<text x="${m.l - 6}" y="${y(t) + 4}" text-anchor="end">${nf.format(t)}</text>`).join("")}
      <text x="${m.l}" y="${H - 6}">${fmtD(pts[0].d)}</text>
      <text x="${W - m.r}" y="${H - 6}" text-anchor="end">${fmtD(pts.at(-1).d)}</text></g>
    <path d="${area}" fill="var(--series-1)" opacity=".12"/>
    <path d="${line}" fill="none" stroke="var(--series-1)" stroke-width="2" stroke-linejoin="round"/>
    <line class="cross" y1="${m.t}" y2="${H - m.b}" stroke="var(--text-2)" stroke-width="1" visibility="hidden"/>
    <circle class="dot" r="4" fill="var(--series-1)" stroke="var(--surface)" stroke-width="2" visibility="hidden"/>
    <rect x="${m.l}" y="0" width="${W - m.l - m.r}" height="${H}" fill="transparent"/>
  </svg><div class="tip" hidden></div>`;
  const svg = el.querySelector("svg"), tip = el.querySelector(".tip"), cross = svg.querySelector(".cross"), dot = svg.querySelector(".dot");
  const move = (ev) => {
    const r = svg.getBoundingClientRect();
    const cx = ((ev.touches ? ev.touches[0].clientX : ev.clientX) - r.left) * (W / r.width);
    const p = pts.reduce((a, b) => (Math.abs(x(b.d) - cx) < Math.abs(x(a.d) - cx) ? b : a));
    const px = x(p.d), py = y(p.total);
    cross.setAttribute("x1", px); cross.setAttribute("x2", px); cross.setAttribute("visibility", "visible");
    dot.setAttribute("cx", px); dot.setAttribute("cy", py); dot.setAttribute("visibility", "visible");
    tip.hidden = false;
    tip.style.left = `${(px / W) * r.width}px`; tip.style.top = `${(py / H) * r.height}px`;
    tip.textContent = `${fmtD(p.d)}: ${nf.format(p.total)} books (+${nf.format(p.added)})`;
  };
  const leave = () => { tip.hidden = true; cross.setAttribute("visibility", "hidden"); dot.setAttribute("visibility", "hidden"); };
  svg.addEventListener("pointermove", move);
  svg.addEventListener("touchmove", move, { passive: true });
  svg.addEventListener("pointerleave", leave);
}

// Poll GitHub every 2 minutes while a run is in progress, so the status updates on its own.
let pollTimer;
function schedulePoll() {
  clearTimeout(pollTimer);
  const running = state.ghRuns[0] && state.ghRuns[0].status !== "completed";
  if (running) pollTimer = setTimeout(load, 120000);
}

// ---------- Wiring ----------
function showTab(name) {
  document.querySelectorAll(".tabs button").forEach((b) => b.setAttribute("aria-selected", b.dataset.tab === name));
  $("#tab-catalog").hidden = name !== "catalog";
  $("#tab-agent").hidden = name !== "agent";
  if (location.hash !== `#${name}`) history.replaceState(null, "", `#${name}`);
}
document.querySelectorAll(".tabs button").forEach((b) => (b.onclick = () => showTab(b.dataset.tab)));
showTab(location.hash === "#agent" ? "agent" : "catalog");

let qTimer;
$("#q").addEventListener("input", () => { clearTimeout(qTimer); qTimer = setTimeout(() => { state.shown = PAGE; renderList(); }, 120); });
["#lang", "#has", "#rel", "#sort"].forEach((s) => $(s).addEventListener("change", () => { state.shown = PAGE; renderList(); }));
$("#lead-filter").addEventListener("change", renderLeads);
$("#leads").addEventListener("click", (e) => { const s = e.target.closest(".lead-sum.clamp"); if (s) s.classList.toggle("clamp"); });
$("#more").onclick = () => { state.shown += PAGE; renderList(); };
$("#refresh").onclick = load;
const pick = (e) => { const li = e.target.closest(".book"); if (li) openBook(state.list[+li.dataset.i]); };
$("#books").addEventListener("click", pick);
$("#books").addEventListener("keydown", (e) => { if (e.key === "Enter") pick(e); });
$("#detail").addEventListener("click", (e) => { if (e.target.id === "detail") e.currentTarget.close(); });

load();
