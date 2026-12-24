"""Jinja environment shared by the live FastAPI app and the static site builder."""
from __future__ import annotations

import os
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup, escape

from .scaling import format_number, parse_quantity
from .text import html_to_text, slugify

PKG = Path(__file__).parent
TEMPLATES = PKG / "templates"
STATIC = PKG / "static"


class SiteConfig:
    def __init__(self, title: str | None = None, base_path: str | None = None,
                 static_mode: bool = False, editable: bool = True, base_url: str | None = None):
        self.title = title or os.environ.get("RECIPEBOX_TITLE") or "Recipe Picker"
        bp = base_path if base_path is not None else os.environ.get("RECIPEBOX_BASE_PATH", "/")
        self.base_path = "/" + bp.strip("/") + "/" if bp.strip("/") else "/"
        self.static_mode = static_mode
        self.editable = editable and not static_mode
        self.base_url = (base_url or os.environ.get("RECIPEBOX_BASE_URL", "")).rstrip("/")
        # Hosted editor (e.g. https://my-recipes.azurestaticapps.net). The static site links its
        # "Admin login" there, since the static site itself has no login.
        self.editor_url = (os.environ.get("RECIPEBOX_EDITOR_URL") or "").rstrip("/")

    def url(self, path: str = "") -> str:
        return self.base_path + path.lstrip("/")


def ingredient_html(line: str) -> Markup:
    """Wrap the leading quantity so the browser can rescale it."""
    q = parse_quantity(line)
    if not q:
        return escape(line)
    hi = f' data-hi="{float(q.high):g}"' if q.high is not None else ""
    shown = format_number(q.low) + (("–" + format_number(q.high)) if q.high is not None else "")
    return Markup(f'<span class="qty" data-q="{float(q.low):g}"{hi}>{escape(shown)}</span>') + escape(q.rest)


def make_env(config: SiteConfig) -> Environment:
    env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=select_autoescape(["html", "xml"]),
                      trim_blocks=True, lstrip_blocks=True)
    env.globals.update(site=config, url=config.url)
    env.filters.update(ingredient=ingredient_html, slugify=slugify, plaintext=html_to_text,
                       num=format_number)
    return env


def az_groups(recipes) -> list[tuple[str, list]]:
    groups: dict[str, list] = {}
    for r in recipes:
        first = r.title[:1].upper()
        key = first if first.isalpha() else "#"
        groups.setdefault(key, []).append(r)
    return sorted(groups.items())
