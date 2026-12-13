"""Render the whole site to static files for GitHub Pages / Cloudflare Pages.

    python -m recipebox build --out site --base-path /recipes/

Output: HTML pages (directory-style URLs), /static assets, a read-only JSON API under
/api/v1/, sitemap.xml, 404.html and a Cloudflare _headers file (CORS for the API).
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from .render import STATIC, SiteConfig, make_env
from .site import api_bundle, az_ctx, home_ctx, jsonld, tag_ctx
from .storage import RecipeStore
from .text import slugify


def build(recipes_dir: str | Path, out: str | Path, config: SiteConfig | None = None) -> dict:
    cfg = config or SiteConfig(static_mode=True)
    cfg.static_mode, cfg.editable = True, False
    env = make_env(cfg)
    store = RecipeStore(recipes_dir)
    recipes = store.published()  # drafts never reach the public site
    tags = store.tags(recipes)
    out = Path(out)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)

    def write(rel: str, text: str):
        p = out / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    def render(rel: str, template: str, **ctx):
        write(rel, env.get_template(template).render(**ctx))

    render("index.html", "home.html", **home_ctx(recipes, tags))
    render("az/index.html", "list.html", **az_ctx(recipes))
    render("tags/index.html", "tags.html", tags=tags)
    render("search/index.html", "search.html", q="")
    render("404.html", "404.html")
    for r in recipes:
        render(f"recipes/{r.slug}/index.html", "recipe.html", r=r, jsonld=jsonld(r, cfg))
    for t in tags:
        ts = slugify(t)
        render(f"tags/{ts}/index.html", "list.html", **tag_ctx(recipes, ts))

    for rel, data in api_bundle(recipes, tags, cfg).items():
        write(rel, json.dumps(data, ensure_ascii=False, separators=(",", ":")))

    shutil.copytree(STATIC, out / "static")
    write(".nojekyll", "")  # GitHub Pages: serve files as-is
    write("_headers", "/api/*\n  Access-Control-Allow-Origin: *\n  Content-Type: application/json; charset=utf-8\n")

    if cfg.base_url:
        urls = [cfg.base_url + cfg.url(p) for p in
                ["", "az/", "tags/"] + [f"recipes/{r.slug}/" for r in recipes]]
        write("sitemap.xml", '<?xml version="1.0" encoding="UTF-8"?>\n'
              '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
              + "".join(f"  <url><loc>{u}</loc></url>\n" for u in urls) + "</urlset>\n")
    return {"recipes": len(recipes), "tags": len(tags), "out": str(out)}
