"""YAML file store. No database: recipes/<slug>.yaml is the source of truth."""
from __future__ import annotations

import os
import tempfile
import threading
from pathlib import Path

import yaml

from .models import Recipe, RecipeIn, utcnow
from .sanitize import clean_html
from .text import slugify


class _Dumper(yaml.SafeDumper):
    pass


def _str_repr(dumper, data: str):
    style = "|" if "\n" in data else None
    return dumper.represent_scalar("tag:yaml.org,2002:str", data, style=style)


_Dumper.add_representer(str, _str_repr)

# Field order in the YAML file (readable diffs in git)
_ORDER = ["title", "slug", "description", "servings", "yield_unit", "prep_time", "cook_time",
          "total_time", "tags", "image", "source", "ingredients", "instructions", "notes",
          "needs_review", "draft", "created", "updated"]


def dump_recipe(r: Recipe) -> str:
    data = r.model_dump(exclude_none=True)
    for flag in ("needs_review", "draft"):
        if not data.get(flag):
            data.pop(flag, None)
    if isinstance(data.get("servings"), float) and data["servings"].is_integer():
        data["servings"] = int(data["servings"])
    if data.get("yield_unit") == "servings":
        data.pop("yield_unit")
    for k in ("description", "notes"):
        if not data.get(k):
            data.pop(k, None)
    if data.get("source") == {}:
        data.pop("source")
    for g in data.get("ingredients", []):
        if g.get("name") is None:
            g.pop("name", None)
    ordered = {k: data[k] for k in _ORDER if k in data}
    ordered.update({k: v for k, v in data.items() if k not in ordered})
    return yaml.dump(ordered, Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=100)


class RecipeStore:
    def __init__(self, root: str | os.PathLike):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[float, Recipe]] = {}
        self.generation = 0  # bumped on every write/delete made through this store

    def path(self, slug: str) -> Path:
        return self.root / f"{slugify(slug)}.yaml"

    # ---- reading -------------------------------------------------------
    def load_file(self, p: Path) -> Recipe:
        mtime = p.stat().st_mtime
        hit = self._cache.get(p.stem)
        if hit and hit[0] == mtime:
            return hit[1]
        data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        data.setdefault("slug", p.stem)
        r = Recipe.model_validate(data)
        self._cache[p.stem] = (mtime, r)
        return r

    def get(self, slug: str) -> Recipe | None:
        p = self.path(slug)
        return self.load_file(p) if p.exists() else None

    def all(self) -> list[Recipe]:
        recipes = [self.load_file(p) for p in sorted(self.root.glob("*.yaml"))]
        return sorted(recipes, key=lambda r: r.title.lower())

    def published(self) -> list[Recipe]:
        """Recipes the public may see (drafts left out)."""
        return [r for r in self.all() if not r.draft]

    def tags(self, recipes: list[Recipe] | None = None) -> dict[str, int]:
        counts: dict[str, int] = {}
        canon: dict[str, str] = {}
        for r in self.all() if recipes is None else recipes:
            for t in r.tags:
                key = t.lower()
                canon.setdefault(key, t)
                counts[canon[key]] = counts.get(canon[key], 0) + 1
        return dict(sorted(counts.items(), key=lambda kv: kv[0].lower()))

    # ---- writing -------------------------------------------------------
    def unique_slug(self, title: str) -> str:
        base = slugify(title) or "recipe"
        slug, n = base, 2
        while self.path(slug).exists():
            slug, n = f"{base}-{n}", n + 1
        return slug

    def _build(self, data: RecipeIn, existing: Recipe | None) -> Recipe:
        """Turn submitted data into a sanitized Recipe, checking slug collisions. No I/O writes."""
        payload = data.model_dump()
        for k in ("description", "instructions", "notes"):
            payload[k] = clean_html(payload.get(k) or "")
        if existing:
            new_slug = slugify(data.slug or existing.slug)
            if new_slug != existing.slug and self.path(new_slug).exists():
                raise FileExistsError(new_slug)
            payload.update(slug=new_slug, created=existing.created, updated=utcnow())
        else:
            new_slug = slugify(data.slug) if data.slug else self.unique_slug(data.title)
            if self.path(new_slug).exists():
                raise FileExistsError(new_slug)
            payload["slug"] = new_slug
            payload.setdefault("created", utcnow())
        return Recipe.model_validate(payload)

    def preview(self, data: RecipeIn, slug: str | None = None) -> Recipe:
        """What save() would store, without writing anything."""
        return self._build(data, self.get(slug) if slug else None)

    def save(self, data: RecipeIn, slug: str | None = None) -> Recipe:
        """Create (slug=None) or update an existing recipe."""
        with self._lock:
            existing = self.get(slug) if slug else None
            recipe = self._build(data, existing)
            self._write(recipe)
            if existing and existing.slug != recipe.slug:
                self.path(existing.slug).unlink(missing_ok=True)
            return recipe

    def write_raw(self, recipe: Recipe) -> None:
        """Write a fully-formed recipe (used by importers; keeps created/updated)."""
        with self._lock:
            self._write(recipe)

    def _write(self, recipe: Recipe) -> None:
        target = self.path(recipe.slug)
        fd, tmp = tempfile.mkstemp(dir=self.root, suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:  # LF everywhere, as in git
            f.write(dump_recipe(recipe))
        os.replace(tmp, target)
        self.generation += 1

    def delete(self, slug: str) -> bool:
        with self._lock:
            p = self.path(slug)
            if p.exists():
                p.unlink()
                self._cache.pop(p.stem, None)
                self.generation += 1
                return True
            return False
