"""Tiny ranked search. The same index (and algorithm, in static/app.js) powers the
static site, so search works on GitHub Pages / Cloudflare Pages with no server."""
from __future__ import annotations

import re
import unicodedata

from .models import Recipe
from .text import html_to_text

WEIGHTS = {"title": 8, "tags": 5, "ingredients": 3, "text": 1}
_tok = re.compile(r"[a-z0-9]+")


def tokenize(s: str) -> list[str]:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return _tok.findall(s)


def index_entry(r: Recipe) -> dict:
    """Compact per-recipe document for search-index.json."""
    return {
        "slug": r.slug,
        "title": r.title,
        "tags": r.tags,
        "ingredients": " ".join(r.all_ingredient_lines()),
        "text": " ".join([html_to_text(r.description), html_to_text(r.instructions),
                          html_to_text(r.notes), (r.source.name or "") if r.source else ""]),
    }


def build_index(recipes: list[Recipe]) -> list[dict]:
    return [index_entry(r) for r in recipes]


def score(doc: dict, terms: list[str]) -> float:
    fields = {
        "title": tokenize(doc["title"]),
        "tags": tokenize(" ".join(doc["tags"])),
        "ingredients": tokenize(doc["ingredients"]),
        "text": tokenize(doc["text"]),
    }
    total = 0.0
    for term in terms:
        best = 0.0
        for name, toks in fields.items():
            w = WEIGHTS[name]
            if term in toks:
                best = max(best, w * 1.0)
            elif any(t.startswith(term) for t in toks):
                best = max(best, w * 0.6)
        if best == 0:
            return 0.0  # every term must match somewhere (AND)
        total += best
    return total


def search(index: list[dict], query: str, limit: int = 50) -> list[dict]:
    terms = tokenize(query)
    if not terms:
        return []
    hits = [(score(d, terms), d) for d in index]
    hits = [(s, d) for s, d in hits if s > 0]
    hits.sort(key=lambda sd: (-sd[0], sd[1]["title"].lower()))
    return [{"slug": d["slug"], "title": d["title"], "tags": d["tags"], "score": s}
            for s, d in hits[:limit]]
