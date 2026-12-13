"""Small text helpers shared across the app."""
from __future__ import annotations

import html
import re
import unicodedata

_slug_re = re.compile(r"[^a-z0-9]+")


def slugify(value: str, max_len: int = 80) -> str:
    value = unicodedata.normalize("NFKD", value or "").encode("ascii", "ignore").decode()
    value = _slug_re.sub("-", value.lower()).strip("-")
    return value[:max_len].rstrip("-")


def normalize_tags(tags) -> list[str]:
    """Trim, split on newlines/commas, collapse spaces, de-duplicate case-insensitively."""
    out: list[str] = []
    seen: set[str] = set()
    for raw in tags:
        for part in re.split(r"[\n,]+", str(raw)):
            t = " ".join(part.split())
            if t and t.lower() not in seen:
                seen.add(t.lower())
                out.append(t)
    return out


_tag_re = re.compile(r"<[^>]+>")


def html_to_text(s: str) -> str:
    s = re.sub(r"(?i)<br\s*/?>|</(p|li|div|h\d)>", "\n", s or "")
    s = html.unescape(_tag_re.sub(" ", s))
    return re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n", s)).strip()
