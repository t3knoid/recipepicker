"""Recipe data model. One recipe == one YAML file in the recipes/ folder."""
from __future__ import annotations

from datetime import datetime, timezone

from pydantic import BaseModel, Field, field_validator

from .text import normalize_tags, slugify


def utcnow() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class IngredientGroup(BaseModel):
    """A titled block of ingredients, e.g. 'Marinade'. name=None for the main list."""

    name: str | None = None
    items: list[str] = Field(default_factory=list)


class Source(BaseModel):
    """Where a recipe originally came from (all optional)."""

    name: str | None = None          # e.g. "NYT Cooking", "@someone on Instagram"
    url: str | None = None           # link to the original recipe/post
    author: str | None = None
    notes: str | None = None         # "adapted: less sugar", etc.
    imported_from: str | None = None  # importer id: blogger, instagram, ...
    imported_url: str | None = None   # URL the importer read (e.g. old blog permalink)
    imported_at: str | None = None


class RecipeIn(BaseModel):
    """Fields a client may send when creating/updating a recipe."""

    title: str = Field(min_length=1, max_length=200)
    slug: str | None = None
    description: str = ""            # HTML
    servings: float | None = None    # base servings; enables "scale to N servings"
    yield_unit: str = "servings"     # servings, cookies, loaves, cups...
    prep_time: str | None = None
    cook_time: str | None = None
    total_time: str | None = None
    tags: list[str] = Field(default_factory=list)
    ingredients: list[IngredientGroup] = Field(default_factory=list)
    instructions: str = ""           # HTML
    notes: str = ""                  # HTML
    image: str | None = None
    source: Source | None = None
    needs_review: bool = False       # set by importers when parsing was uncertain
    draft: bool = False              # saved but not published yet: hidden from the public site

    @field_validator("title", mode="before")
    @classmethod
    def _title(cls, v):
        return " ".join(str(v or "").split())

    @field_validator("tags", mode="before")
    @classmethod
    def _tags(cls, v):
        if isinstance(v, str):
            v = v.split(",")
        return normalize_tags(v or [])

    @field_validator("servings", mode="before")
    @classmethod
    def _servings(cls, v):
        if v in ("", None):
            return None
        return v


class Recipe(RecipeIn):
    slug: str
    created: str = Field(default_factory=utcnow)
    updated: str = Field(default_factory=utcnow)

    @field_validator("slug")
    @classmethod
    def _slug(cls, v: str) -> str:
        s = slugify(v)
        if not s:
            raise ValueError("slug must contain letters or digits")
        return s

    @property
    def tag_slugs(self) -> list[tuple[str, str]]:
        return [(t, slugify(t)) for t in self.tags]

    def all_ingredient_lines(self) -> list[str]:
        return [i for g in self.ingredients for i in g.items]
