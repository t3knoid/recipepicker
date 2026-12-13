"""Page contexts and JSON shapes shared by the FastAPI app and the static builder."""
from __future__ import annotations

import json

from .models import IngredientGroup, Recipe
from .render import SiteConfig, az_groups
from .scaling import parse_quantity, scale_line
from .search import build_index
from .text import html_to_text, slugify

API_VERSION = "v1"


# ---------------- ingredient text <-> groups (editor textarea) ----------------
def ingredients_to_text(groups: list[IngredientGroup]) -> str:
    blocks = []
    for g in groups:
        lines = ([f"# {g.name}"] if g.name else []) + list(g.items)
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def text_to_ingredients(text: str) -> list[IngredientGroup]:
    groups: list[IngredientGroup] = [IngredientGroup()]
    for raw in (text or "").splitlines():
        line = raw.strip().lstrip("•*-–").strip() if not raw.strip().startswith("#") else raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            groups.append(IngredientGroup(name=line.lstrip("#").strip() or None))
        elif line.endswith(":") and not parse_quantity(line) and len(line) < 40:
            groups.append(IngredientGroup(name=line[:-1].strip()))
        else:
            groups[-1].items.append(line)
    return [g for g in groups if g.items or g.name]


# ---------------- JSON API shapes ----------------
def recipe_summary(r: Recipe, cfg: SiteConfig | None = None) -> dict:
    d = {"slug": r.slug, "title": r.title, "tags": r.tags, "servings": r.servings,
         "created": r.created, "updated": r.updated}
    if cfg:
        d["url"] = (cfg.base_url or "") + cfg.url(f"recipes/{r.slug}/")
        d["api"] = (cfg.base_url or "") + cfg.url(f"api/{API_VERSION}/recipes/{r.slug}.json")
    return d


def recipe_full(r: Recipe, factor: float = 1.0) -> dict:
    d = r.model_dump()
    d["description_text"] = html_to_text(r.description)
    d["instructions_text"] = html_to_text(r.instructions)
    d["scale"] = factor
    if factor != 1:
        d["ingredients"] = [{"name": g.name, "items": [scale_line(i, factor) for i in g.items]}
                            for g in r.ingredients]
        if r.servings:
            d["servings"] = round(r.servings * factor, 2)
    # Machine-friendly parsed quantities for integrators
    d["ingredients_parsed"] = [
        {"group": g.name, "line": line, **_qty(line, factor)} for g in r.ingredients for line in g.items
    ]
    return d


def _qty(line: str, factor: float) -> dict:
    q = parse_quantity(line)
    if not q:
        return {"quantity": None, "quantity_max": None, "text": line}
    return {"quantity": round(float(q.low) * factor, 4),
            "quantity_max": round(float(q.high) * factor, 4) if q.high is not None else None,
            "text": q.rest.strip()}


def jsonld(r: Recipe, cfg: SiteConfig) -> str:
    data = {
        "@context": "https://schema.org", "@type": "Recipe", "name": r.title,
        "recipeIngredient": r.all_ingredient_lines(),
        "recipeInstructions": html_to_text(r.instructions),
        "keywords": ", ".join(r.tags),
        "datePublished": r.created[:10],
    }
    if r.description:
        data["description"] = html_to_text(r.description)
    if r.servings:
        data["recipeYield"] = f"{r.servings:g} {r.yield_unit}"
    if r.image:
        data["image"] = r.image
    if r.source and r.source.author:
        data["author"] = {"@type": "Person", "name": r.source.author}
    if r.source and r.source.url:
        data["isBasedOn"] = r.source.url
    return json.dumps(data, ensure_ascii=False).replace("</", "<\\/")


# ---------------- page contexts ----------------
def home_ctx(recipes: list[Recipe], tags: dict) -> dict:
    recent = sorted(recipes, key=lambda r: r.created, reverse=True)[:12]
    return {"recent": recent, "tags": tags, "count": len(recipes)}


def az_ctx(recipes: list[Recipe]) -> dict:
    return {"heading": "All recipes A–Z", "groups": az_groups(recipes), "recipes": recipes}


def tag_ctx(recipes: list[Recipe], tag_slug: str) -> dict | None:
    matched = [r for r in recipes if tag_slug in {slugify(t) for t in r.tags}]
    if not matched:
        return None
    name = next(t for r in matched for t in r.tags if slugify(t) == tag_slug)
    return {"heading": f"Tagged “{name}”", "groups": None, "recipes": matched}


def api_bundle(recipes: list[Recipe], tags: dict, cfg: SiteConfig) -> dict:
    """All static JSON files: path -> data."""
    files = {
        f"api/{API_VERSION}/recipes.json": {"count": len(recipes),
                                            "recipes": [recipe_summary(r, cfg) for r in recipes]},
        f"api/{API_VERSION}/tags.json": {"tags": [{"name": t, "slug": slugify(t), "count": n}
                                                  for t, n in tags.items()]},
        f"api/{API_VERSION}/search-index.json": build_index(recipes),
    }
    for r in recipes:
        files[f"api/{API_VERSION}/recipes/{r.slug}.json"] = recipe_full(r)
    for t in tags:
        ts = slugify(t)
        files[f"api/{API_VERSION}/tags/{ts}.json"] = {
            "tag": t, "recipes": [recipe_summary(r, cfg) for r in recipes
                                  if ts in {slugify(x) for x in r.tags}]}
    return files
