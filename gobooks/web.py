"""Polite HTTP fetching (robots.txt, per-host rate limit) and pluggable web search."""
from __future__ import annotations

import os
import re
import time
import urllib.parse
import urllib.robotparser
from typing import Any, Dict, List

import requests
from bs4 import BeautifulSoup

USER_AGENT = os.environ.get("GOBOOKS_USER_AGENT", "GoBookCatalogBot/0.1 (research catalog of Go/baduk/weiqi books)")
MIN_HOST_INTERVAL = 1.5  # seconds between requests to the same host

_session = requests.Session()
_session.headers.update({"User-Agent": USER_AGENT, "Accept-Language": "en,*;q=0.5"})
_last_hit: Dict[str, float] = {}
_robots: Dict[str, urllib.robotparser.RobotFileParser] = {}


def _throttle(host: str) -> None:
    wait = MIN_HOST_INTERVAL - (time.time() - _last_hit.get(host, 0))
    if wait > 0:
        time.sleep(wait)
    _last_hit[host] = time.time()


def allowed_by_robots(url: str) -> bool:
    p = urllib.parse.urlparse(url)
    base = f"{p.scheme}://{p.netloc}"
    if base not in _robots:
        rp = urllib.robotparser.RobotFileParser()
        try:
            r = _session.get(base + "/robots.txt", timeout=15)
            rp.parse(r.text.splitlines() if r.status_code == 200 else [])
        except requests.RequestException:
            rp.parse([])
        _robots[base] = rp
    return _robots[base].can_fetch(USER_AGENT, url)


def http_get(url: str, params: Dict[str, Any] = None, timeout: int = 30, check_robots: bool = True) -> requests.Response:
    if check_robots and not allowed_by_robots(url):
        raise PermissionError(f"robots.txt disallows {url}")
    _throttle(urllib.parse.urlparse(url).netloc)
    r = _session.get(url, params=params, timeout=timeout)
    r.raise_for_status()
    return r


def fetch_page(url: str, max_chars: int = 12000, include_links: bool = False, offset: int = 0) -> Dict[str, Any]:
    """Fetch a page and return readable text (and optionally its links) for the agent."""
    r = http_get(url)
    ctype = r.headers.get("content-type", "")
    if "html" not in ctype and "text" not in ctype:
        return {"url": r.url, "error": f"unsupported content-type {ctype}"}
    soup = BeautifulSoup(r.text, "html.parser")
    for t in soup(["script", "style", "noscript", "svg", "iframe", "header", "footer", "nav", "form"]):
        t.decompose()
    title = soup.title.get_text(strip=True) if soup.title else ""
    text = re.sub(r"\n\s*\n+", "\n\n", soup.get_text("\n"))
    text = re.sub(r"[ \t]+", " ", text).strip()
    out: Dict[str, Any] = {"url": r.url, "title": title, "total_chars": len(text),
                           "text": text[offset:offset + max_chars]}
    if offset + max_chars < len(text):
        out["next_offset"] = offset + max_chars
    if include_links:
        seen, links = set(), []
        for a in soup.find_all("a", href=True):
            href = urllib.parse.urljoin(r.url, a["href"]).split("#")[0]
            label = a.get_text(" ", strip=True)[:80]
            if href.startswith("http") and href not in seen and label:
                seen.add(href)
                links.append(f"{label} -> {href}")
        out["links"] = links[:300]
    return out


# ---------------------------------------------------------------------------- search providers
def search_tavily(query: str, n: int) -> List[Dict[str, str]]:
    r = requests.post("https://api.tavily.com/search", timeout=40, json={
        "api_key": os.environ["TAVILY_API_KEY"], "query": query, "max_results": n})
    r.raise_for_status()
    return [{"title": x.get("title", ""), "url": x["url"], "snippet": x.get("content", "")[:400]}
            for x in r.json().get("results", [])]


def search_brave(query: str, n: int) -> List[Dict[str, str]]:
    r = requests.get("https://api.search.brave.com/res/v1/web/search", timeout=30,
                     params={"q": query, "count": n},
                     headers={"X-Subscription-Token": os.environ["BRAVE_API_KEY"], "Accept": "application/json"})
    r.raise_for_status()
    return [{"title": x.get("title", ""), "url": x["url"], "snippet": x.get("description", "")[:400]}
            for x in r.json().get("web", {}).get("results", [])]


def web_search(query: str, n: int = 8, llm=None) -> Dict[str, Any]:
    """Search with whichever provider is configured: Tavily, Brave, else OpenRouter's web plugin."""
    provider = os.environ.get("GOBOOKS_SEARCH", "").lower() or (
        "tavily" if os.environ.get("TAVILY_API_KEY") else "brave" if os.environ.get("BRAVE_API_KEY") else "openrouter")
    if provider == "tavily":
        results = search_tavily(query, n)
    elif provider == "brave":
        results = search_brave(query, n)
    else:
        if llm is None:
            raise RuntimeError("OpenRouter search needs an LLM client")
        results = llm.web_search(query, n)
    return {"query": query, "provider": provider, "results": results}
