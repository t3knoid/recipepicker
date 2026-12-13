"""Instagram importer — FUTURE FEATURE (scaffold).

Plan:
  1. List posts: read Instagram's "Download your information" export
     (your_instagram_activity/saved/saved_collections.json) — no scraping or login needed.
     `list_saved_posts()` below does this today.
  2. Get captions: TODO. Options, in order of robustness:
       a. Paste/OCR: `python -m recipebox import-text caption.txt --source-url <post url>`
          (works now, see importers/llm.py)
       b. Fetch the public post page/oEmbed (requires a Meta app token for oEmbed).
       c. A logged-in session tool such as instaloader — fragile and against Instagram's
          terms; use at your own risk and rate-limit heavily.
  3. Caption -> structured recipe with importers.llm.recipe_from_text(), marked
     needs_review, source.url = post URL, source.name = "@author on Instagram".
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


@dataclass
class SavedPost:
    collection: str
    url: str
    author: str | None
    saved_at: int | None


def list_saved_posts(export_json: Path, collection: str | None = None) -> list[SavedPost]:
    """Best-effort parser for saved_collections.json from the Instagram data export."""
    data = json.loads(Path(export_json).read_text(encoding="utf-8"))
    rows = data.get("saved_saved_collections") or data.get("saved_collections") or []
    out, current = [], None
    for row in rows:
        smd = row.get("string_map_data", {})
        name = smd.get("Name", {})
        if row.get("title") == "Collection" or ("Creation Time" in smd and not name.get("href")):
            current = name.get("value")
            continue
        href = name.get("href")
        if not href:
            continue
        ts = (smd.get("Added Time") or smd.get("Update Time") or {}).get("timestamp")
        if collection is None or (current or "").lower() == collection.lower():
            out.append(SavedPost(current or "", href, name.get("value"), ts))
    return out


def fetch_caption(post_url: str) -> str:  # pragma: no cover - future work
    raise NotImplementedError("Caption fetching isn't implemented yet; paste the caption into "
                              "a text file and use `python -m recipebox import-text`.")
