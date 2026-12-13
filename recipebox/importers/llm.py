"""Turn unstructured recipe text (an Instagram caption, a pasted web page) into a Recipe
using any OpenAI-compatible chat endpoint: a local llama.cpp server, Ollama, Cloudflare
Workers AI's OpenAI-compatible URL, OpenAI, etc.

Config via environment:
  RECIPEBOX_LLM_BASE_URL  e.g. http://localhost:8080/v1  or
                          https://api.cloudflare.com/client/v4/accounts/<ACCOUNT_ID>/ai/v1
  RECIPEBOX_LLM_MODEL     e.g. @cf/meta/llama-3.1-8b-instruct
  RECIPEBOX_LLM_API_KEY   bearer token (optional for local servers)
"""
from __future__ import annotations

import html
import json
import os
import re
import urllib.request

from ..models import IngredientGroup, RecipeIn, Source

PROMPT = """Extract the recipe from the text below. Reply with JSON only, matching:
{"title": str, "description": str, "servings": number|null, "yield_unit": str,
 "prep_time": str|null, "cook_time": str|null, "tags": [str],
 "ingredients": [{"name": str|null, "items": [str]}],
 "steps": [str], "notes": str}
Rules: keep ingredient quantities at the START of each item (e.g. "2 cups flour");
use "name" only for sub-lists like "Sauce"; do not invent ingredients or steps;
servings null if not stated; 2-5 short tags (cuisine, main ingredient, dish type).

TEXT:
"""


def _chat(prompt: str) -> str:
    base = (os.environ.get("RECIPEBOX_LLM_BASE_URL") or "http://localhost:8080/v1").rstrip("/")
    body = {"model": os.environ.get("RECIPEBOX_LLM_MODEL") or "local", "temperature": 0,
            "messages": [{"role": "user", "content": prompt}]}
    headers = {"Content-Type": "application/json"}
    if key := os.environ.get("RECIPEBOX_LLM_API_KEY"):
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(f"{base}/chat/completions", data=json.dumps(body).encode(), headers=headers)
    with urllib.request.urlopen(req, timeout=180) as resp:
        return json.loads(resp.read())["choices"][0]["message"]["content"]


def parse_llm_json(reply: str) -> dict:
    m = re.search(r"\{.*\}", reply, re.S)
    if not m:
        raise ValueError("LLM reply contained no JSON object")
    return json.loads(m.group(0))


def recipe_from_text(text: str, source: Source | None = None, chat=_chat) -> RecipeIn:
    data = parse_llm_json(chat(PROMPT + text[:12000]))
    steps = "".join(f"<li>{html.escape(s)}</li>" for s in data.get("steps", []) if s)
    return RecipeIn(
        title=data.get("title") or "Untitled recipe",
        description=f"<p>{html.escape(data['description'])}</p>" if data.get("description") else "",
        servings=data.get("servings"), yield_unit=data.get("yield_unit") or "servings",
        prep_time=data.get("prep_time"), cook_time=data.get("cook_time"),
        tags=data.get("tags") or [],
        ingredients=[IngredientGroup(**g) for g in data.get("ingredients", [])],
        instructions=f"<ol>{steps}</ol>" if steps else "",
        notes=f"<p>{html.escape(data['notes'])}</p>" if data.get("notes") else "",
        source=source, needs_review=True,  # always eyeball LLM output
    )
