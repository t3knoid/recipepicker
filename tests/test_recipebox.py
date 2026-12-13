import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from recipebox.app import create_app
from recipebox.auth import AuthConfig, hash_password
from recipebox.build import build
from recipebox.importers.instagram import list_saved_posts
from recipebox.importers.llm import recipe_from_text
from recipebox.models import RecipeIn
from recipebox.render import SiteConfig
from recipebox.scaling import format_number, parse_quantity, scale_line
from recipebox.search import build_index, search
from recipebox.site import ingredients_to_text, text_to_ingredients
from recipebox.storage import RecipeStore

FIX = Path(__file__).parent / "fixtures"


def sample_recipes(dest: Path) -> Path:
    """Copy the five sample recipe YAML files into dest."""
    shutil.copytree(FIX / "recipes", dest, dirs_exist_ok=True)
    return dest


# ---------------------------------------------------------------- scaling
@pytest.mark.parametrize("line,factor,expected", [
    ("2 cups flour", 2, "4 cups flour"),
    ("1 1/2 tsp salt", 0.5, "¾ tsp salt"),
    ("½ cup milk", 3, "1½ cup milk"),
    ("1½ cups sugar", 2, "3 cups sugar"),
    ("2-3 cloves garlic", 2, "4–6 cloves garlic"),
    ("3 to 4 eggs", 0.5, "1½–2 eggs"),
    (".5 lb pork", 2, "1 lb pork"),
    ("Salt to taste", 2, "Salt to taste"),
    ("1/3 cup oil", 0.5, "⅙ cup oil"),
])
def test_scale_line(line, factor, expected):
    assert scale_line(line, factor) == expected


def test_parse_and_format():
    assert parse_quantity("pinch of salt") is None
    assert float(parse_quantity("1 1/4 cups").low) == 1.25
    assert format_number(2.333) == "2⅓"
    assert format_number(0.37) == "⅜"
    assert format_number(1.1) == "1.1"


# ---------------------------------------------------------------- storage
def test_store_roundtrip(tmp_path):
    store = RecipeStore(tmp_path)
    r = store.save(RecipeIn(title="Chicken Adobo", tags="Filipino, chicken ,Filipino",
                            ingredients=text_to_ingredients("2 lb chicken\n# Sauce\n1/2 cup soy sauce"),
                            instructions="<p>Simmer.</p><script>alert(1)</script>", servings=4))
    assert r.slug == "chicken-adobo"
    assert r.tags == ["Filipino", "chicken"]
    assert "<script>" not in r.instructions
    text = (tmp_path / "chicken-adobo.yaml").read_text()
    assert "servings: 4\n" in text and "name: Sauce" in text
    again = store.get("chicken-adobo")
    assert again.ingredients[1].items == ["1/2 cup soy sauce"]
    assert ingredients_to_text(again.ingredients) == "2 lb chicken\n\n# Sauce\n1/2 cup soy sauce"
    # second recipe with the same title gets a unique slug
    assert store.save(RecipeIn(title="Chicken Adobo")).slug == "chicken-adobo-2"
    # rename slug on update
    r2 = store.save(RecipeIn(title="Adobo", slug="adobo"), slug="chicken-adobo-2")
    assert r2.slug == "adobo" and not (tmp_path / "chicken-adobo-2.yaml").exists()


# ---------------------------------------------------------------- import
def test_llm_import_with_fake_model():
    reply = json.dumps({"title": "Ube Pancakes", "servings": 2, "tags": ["Filipino"],
                        "ingredients": [{"name": None, "items": ["1 cup flour", "1/4 cup ube halaya"]}],
                        "steps": ["Mix.", "Cook <on> griddle."]})
    r = recipe_from_text("caption...", chat=lambda prompt: "Sure!\n" + reply)
    assert r.title == "Ube Pancakes" and r.needs_review
    assert "&lt;on&gt;" in r.instructions


def test_instagram_export(tmp_path):
    f = tmp_path / "saved_collections.json"
    f.write_text(json.dumps({"saved_saved_collections": [
        {"title": "Collection", "string_map_data": {"Name": {"value": "Recipes"}, "Creation Time": {"timestamp": 1}}},
        {"string_map_data": {"Name": {"href": "https://www.instagram.com/p/abc/", "value": "chef"},
                             "Added Time": {"timestamp": 2}}},
        {"title": "Collection", "string_map_data": {"Name": {"value": "Travel"}, "Creation Time": {"timestamp": 3}}},
        {"string_map_data": {"Name": {"href": "https://www.instagram.com/p/xyz/", "value": "x"}}},
    ]}))
    posts = list_saved_posts(f, "recipes")
    assert [p.url for p in posts] == ["https://www.instagram.com/p/abc/"]


# ---------------------------------------------------------------- search
def test_search(tmp_path):
    sample_recipes(tmp_path)
    idx = build_index(RecipeStore(tmp_path).all())
    assert search(idx, "pork")[0]["slug"] == "pork-bbq-skewers"
    assert [h["slug"] for h in search(idx, "peanut noodle")] == ["peanut-noodles"]
    assert search(idx, "peanut pork") == []  # AND semantics
    assert search(idx, "vega")[0]["slug"] == "peanut-noodles"  # prefix


# ---------------------------------------------------------------- API
ADMIN_PW = "correct horse battery"


def admin_auth(**kw) -> AuthConfig:
    # low scrypt cost keeps the tests fast; real hashes use the default
    return AuthConfig(secret_key="test-secret", password_hash=hash_password(ADMIN_PW, n=2**10), **kw)


@pytest.fixture
def client(tmp_path, monkeypatch):
    """A browser that is logged in as the admin."""
    monkeypatch.setenv("RECIPEBOX_API_TOKEN", "s3cret")
    sample_recipes(tmp_path)
    c = TestClient(create_app(tmp_path, auth=admin_auth()))
    assert c.post("/login/", data={"username": "admin", "password": ADMIN_PW},
                  follow_redirects=False).status_code == 303
    return c


def test_api_read(client):
    assert client.get("/api/v1/recipes").json()["count"] == 5
    assert client.get("/api/v1/recipes?tag=vegan").json()["recipes"][0]["slug"] == "peanut-noodles"
    d = client.get("/api/v1/recipes/peanut-noodles?servings=3").json()
    assert d["servings"] == 3 and d["ingredients"][0]["items"][0] == "300 g noodles"
    assert client.get("/api/v1/recipes/pork-bbq-skewers?servings=2").status_code == 422
    d = client.get("/api/v1/recipes/pork-bbq-skewers?scale=2").json()
    assert d["ingredients"][1]["items"][0] == "1 cup soy sauce"
    assert client.get("/api/v1/recipes/pork-bbq-skewers.json").json()["slug"] == "pork-bbq-skewers"
    assert client.get("/api/v1/search?q=chicken").json()["results"][0]["slug"] == "korean-fried-chicken"
    assert client.get("/api/v1/nope").status_code == 404


def test_api_write_requires_token(client):
    body = {"title": "Toast", "ingredients": [{"items": ["2 slices bread"]}], "servings": 1}
    assert client.post("/api/v1/recipes", json=body).status_code == 401
    h = {"Authorization": "Bearer s3cret"}
    assert client.post("/api/v1/recipes", json=body, headers=h).status_code == 201
    assert client.post("/api/v1/recipes", json={**body, "slug": "toast"}, headers=h).status_code == 409
    body["tags"] = ["Breakfast"]
    assert client.put("/api/v1/recipes/toast", json=body, headers=h).json()["tags"] == ["Breakfast"]
    assert client.delete("/api/v1/recipes/toast", headers=h).status_code == 204
    assert client.get("/api/v1/recipes/toast").status_code == 404


def test_html_pages_and_editor(client, tmp_path):
    for path in ["/", "/az/", "/tags/", "/tags/pork/", "/search/?q=x", "/recipes/pork-bbq-skewers/", "/new/"]:
        assert client.get(path).status_code == 200, path
    page = client.get("/recipes/pork-bbq-skewers/").text
    assert 'class="qty" data-q="0.5"' in page and "application/ld+json" in page
    r = client.post("/new/", data={"title": "Pancit", "tags": "Filipino, Noodles", "servings": "6",
                                   "ingredients_text": "1 lb noodles\n# Sauce\n2 tbsp soy sauce",
                                   "instructions": "<ol><li>Cook</li></ol>", "source_name": "Tita"},
                    follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/recipes/pancit/"
    d = RecipeStore(tmp_path).get("pancit")  # a new recipe is a draft: not in the public API
    assert d.draft and d.source.name == "Tita" and d.ingredients[1].name == "Sauce"
    assert client.get("/api/v1/recipes/pancit").status_code == 404
    assert client.post("/new/", data={"title": ""}).status_code == 400
    assert client.post("/recipes/pancit/delete/", follow_redirects=False).status_code == 303


def test_edit_and_preview(client, tmp_path):
    yaml_before = (tmp_path / "pork-bbq-skewers.yaml").read_text(encoding="utf-8")
    assert "/recipes/pork-bbq-skewers/edit/" in client.get("/").text  # edit link on cards
    form = client.get("/recipes/pork-bbq-skewers/edit/").text
    assert 'formaction="/recipes/pork-bbq-skewers/preview/"' in form

    # Preview renders the unsaved edit, sanitized, and writes nothing.
    data = {"title": "Pork BBQ (v2)", "ingredients_text": "2 lbs pork shoulder",
            "instructions": "<ol><li>Grill</li></ol><script>alert(1)</script>"}
    p = client.post("/recipes/pork-bbq-skewers/preview/", data=data)
    assert p.status_code == 200
    assert "Pork BBQ (v2)" in p.text and "Preview" in p.text and "<li>Grill</li>" in p.text
    assert "alert(1)" not in p.text and "/edit/\">Edit" not in p.text
    assert (tmp_path / "pork-bbq-skewers.yaml").read_text(encoding="utf-8") == yaml_before

    # New-recipe preview, and errors render in the preview tab.
    assert "Halo-halo" in client.post("/new/preview/", data={"title": "Halo-halo"}).text
    assert not (tmp_path / "halo-halo.yaml").exists()
    bad = client.post("/new/preview/", data={"title": "x", "slug": "peanut-noodles"})
    assert bad.status_code == 400 and "already exists" in bad.text
    assert client.post("/recipes/nope/preview/", data=data).status_code == 404

    # Saving the edit afterwards still works.
    r = client.post("/recipes/pork-bbq-skewers/edit/", data=data, follow_redirects=False)
    assert r.status_code == 303
    assert client.get("/api/v1/recipes/pork-bbq-skewers").json()["title"] == "Pork BBQ (v2)"


def test_readonly_mode(tmp_path, monkeypatch):
    monkeypatch.setenv("RECIPEBOX_READONLY", "1")
    c = TestClient(create_app(tmp_path))
    assert c.get("/new/").status_code == 403
    assert c.post("/new/preview/", data={"title": "x"}).status_code == 403
    assert "New recipe" not in c.get("/").text


# ---------------------------------------------------------------- static build
def test_static_build(tmp_path):
    sample_recipes(tmp_path / "r")
    stats = build(tmp_path / "r", tmp_path / "site",
                  SiteConfig(base_path="/recipes/", base_url="https://me.github.io", static_mode=True))
    out = tmp_path / "site"
    assert stats["recipes"] == 5
    page = (out / "recipes/pork-bbq-skewers/index.html").read_text()
    assert 'href="/recipes/static/style.css"' in page and "Edit</a>" not in page
    data = json.loads((out / "api/v1/recipes.json").read_text())
    assert data["recipes"][0]["api"].startswith("https://me.github.io/recipes/api/v1/recipes/")
    assert (out / "api/v1/tags/pork.json").exists() and (out / ".nojekyll").exists()
    assert "https://me.github.io/recipes/recipes/peanut-noodles/" in (out / "sitemap.xml").read_text()
