"""Minimal OpenRouter chat-completions client with tool calling, web-search plugin and cost tracking."""
from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Dict, List, Optional

import requests

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_MODEL = os.environ.get("GOBOOKS_MODEL", "anthropic/claude-haiku-5.5")
SEARCH_MODEL = os.environ.get("GOBOOKS_SEARCH_MODEL", DEFAULT_MODEL)
SEARCH_ENGINE = os.environ.get("GOBOOKS_SEARCH_ENGINE", "exa")  # exa | parallel | native | perplexity


class BudgetExceeded(Exception):
    pass


class OpenRouter:
    def __init__(self, model: str = DEFAULT_MODEL, budget_usd: float = 1.0, api_key: Optional[str] = None):
        self.api_key = api_key or os.environ.get("OPENROUTER_API_KEY")
        if not self.api_key:
            raise SystemExit("OPENROUTER_API_KEY is not set (create one at https://openrouter.ai/keys)")
        self.model = model
        self.budget = budget_usd
        self.spent = 0.0
        self.calls = 0
        self.searches = 0

    def remaining(self) -> float:
        return self.budget - self.spent

    def _post(self, body: Dict[str, Any]) -> Dict[str, Any]:
        if self.spent >= self.budget:
            raise BudgetExceeded(f"budget ${self.budget:.2f} used")
        body.setdefault("usage", {"include": True})
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json",
                   "X-Title": "Go Book Catalog Agent"}
        for attempt in range(5):
            try:
                r = requests.post(OPENROUTER_URL, headers=headers, json=body, timeout=180)
            except requests.RequestException as e:
                if attempt == 4:
                    raise
                time.sleep(2 ** attempt)
                continue
            if r.status_code in (408, 429, 500, 502, 503, 504) and attempt < 4:
                time.sleep(float(r.headers.get("retry-after", 2 ** (attempt + 1))))
                continue
            if r.status_code >= 400:
                raise RuntimeError(f"OpenRouter {r.status_code}: {r.text[:500]}")
            data = r.json()
            if "error" in data:
                if attempt < 4:
                    time.sleep(2 ** (attempt + 1))
                    continue
                raise RuntimeError(f"OpenRouter error: {data['error']}")
            self.calls += 1
            self.spent += float((data.get("usage") or {}).get("cost") or 0.0)
            return data
        raise RuntimeError("unreachable")

    def chat(self, messages: List[Dict[str, Any]], tools: List[Dict[str, Any]] = None,
             max_tokens: int = 8000, reasoning_effort: Optional[str] = None) -> Dict[str, Any]:
        body: Dict[str, Any] = {"model": self.model, "messages": messages, "max_tokens": max_tokens}
        if reasoning_effort:
            # Bulk classification/summaries need little thinking; without this the model can spend the
            # whole token allowance reasoning and return an empty reply.
            body["reasoning"] = {"effort": reasoning_effort}
        if tools:
            body["tools"] = tools
            body["tool_choice"] = "auto"
        data = self._post(body)
        return data["choices"][0]

    def web_search(self, query: str, n: int = 8) -> List[Dict[str, str]]:
        """Run a search through OpenRouter's web plugin and return the raw result list."""
        self.searches += 1
        body = {
            "model": SEARCH_MODEL,
            "max_tokens": 1500,
            "plugins": [{"id": "web", "engine": SEARCH_ENGINE, "max_results": n}],
            "messages": [{"role": "user", "content": (
                f"Web search query: {query}\n\nList EVERY search result you were given, one per line, exactly as\n"
                "TITLE | URL | one-sentence summary of what the page says (include any book titles and prices)."
                " No other text.")}],
        }
        data = self._post(body)
        msg = data["choices"][0]["message"]
        results: Dict[str, Dict[str, str]] = {}
        for a in msg.get("annotations") or []:
            c = a.get("url_citation") or {}
            if c.get("url"):
                results[c["url"]] = {"title": c.get("title", ""), "url": c["url"], "snippet": (c.get("content") or "")[:400]}
        for line in (msg.get("content") or "").splitlines():
            parts = [p.strip() for p in line.split("|")]
            if len(parts) >= 2 and re.match(r"https?://", parts[1]):
                prev = results.get(parts[1], {})
                results[parts[1]] = {"title": prev.get("title") or parts[0], "url": parts[1],
                                     "snippet": (prev.get("snippet") or "") + (" " + parts[2] if len(parts) > 2 else "")}
        return list(results.values())


def parse_args(raw: str) -> Dict[str, Any]:
    try:
        v = json.loads(raw or "{}")
        return v if isinstance(v, dict) else {}
    except json.JSONDecodeError:
        return {"__invalid_json__": raw[:200]}


def parse_json_items(text: str, log=None) -> List[Dict[str, Any]]:
    """Pull a list of {"n": ...} objects out of a model reply, tolerating code fences, stray prose,
    truncation and individual malformed objects (each object is parsed on its own as a fallback)."""
    text = re.sub(r"```(?:json)?", "", text or "")
    m = re.search(r"\[.*\]", text, re.S)
    if m:
        try:
            v = json.loads(m.group())
            items = [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []
            if items:
                return items
        except json.JSONDecodeError:
            pass
    items = []
    for obj in re.findall(r"\{[^{}]*\}", text, re.S):
        try:
            items.append(json.loads(obj))
        except json.JSONDecodeError:
            continue
    if not items and log:
        log("  could not parse model reply: " + text[:300].replace("\n", " "))
    return items
