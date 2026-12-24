"""The editor on Azure Static Web Apps: built-in sign-in, the CSRF check, the URL shim and the bundle."""
import asyncio
import base64
import json

import pytest
from fastapi.testclient import TestClient

from recipebox import swa
from recipebox.app import create_app
from recipebox.auth import AuthConfig, swa_principal
from recipebox.config import ConfigError
from recipebox.github_publish import GitHubPublisher
from recipebox.storage import RecipeStore

from test_github_publish import FakeGitHub, sample_files
from test_recipebox import FIX

SAME = {"sec-fetch-site": "same-origin"}
NEW = {"title": "Ube Halaya", "ingredients_text": "2 lbs purple yam"}


def principal(name="t3knoid", roles=("anonymous", "authenticated", "admin"), provider="github") -> str:
    data = {"identityProvider": provider, "userId": "abc123", "userDetails": name, "userRoles": list(roles)}
    return base64.b64encode(json.dumps(data).encode()).decode()


ADMIN = {"x-ms-client-principal": principal()}
NOT_ADMIN = {"x-ms-client-principal": principal("stranger", roles=("anonymous", "authenticated"))}


@pytest.fixture
def client(tmp_path):
    for p in (FIX / "recipes").glob("*.yaml"):
        (tmp_path / p.name).write_bytes(p.read_bytes())
    return TestClient(create_app(tmp_path, auth=AuthConfig(mode="swa")), follow_redirects=False)


def test_principal_header():
    assert swa_principal(principal())["roles"][-1] == "admin"
    assert swa_principal(principal())["name"] == "t3knoid"
    for bad in (None, "", "not base64!!", base64.b64encode(b"[1, 2]").decode(),
                base64.b64encode(b'{"userRoles": ["admin"]}').decode()):   # no userId: not a sign-in
        assert swa_principal(bad) is None


def test_auth_settings(monkeypatch):
    for k in ("RECIPEBOX_AUTH", "RECIPEBOX_AUTH_PROVIDERS", "RECIPEBOX_ADMIN_ROLE"):
        monkeypatch.delenv(k, raising=False)
    cfg = AuthConfig.from_env()
    assert (cfg.swa, cfg.swa_providers, cfg.swa_admin_role) == (False, ["github"], "admin")
    monkeypatch.setenv("RECIPEBOX_AUTH", "SWA")
    monkeypatch.setenv("RECIPEBOX_AUTH_PROVIDERS", "github, aad")
    monkeypatch.setenv("RECIPEBOX_ADMIN_ROLE", "editor")
    cfg = AuthConfig.from_env()
    assert (cfg.swa, cfg.swa_providers, cfg.swa_admin_role) == (True, ["github", "aad"], "editor")
    monkeypatch.setenv("RECIPEBOX_AUTH_PROVIDERS", "twitter")
    with pytest.raises(ConfigError, match="RECIPEBOX_AUTH_PROVIDERS"):
        AuthConfig.from_env()
    monkeypatch.setenv("RECIPEBOX_AUTH", "magic")
    with pytest.raises(ConfigError, match="RECIPEBOX_AUTH must be"):
        AuthConfig.from_env()


def test_signed_out_goes_to_the_platform_sign_in(client):
    r = client.get("/new/")
    assert r.status_code == 303 and r.headers["location"] == "/login/?next=%2Fnew%2F"
    r = client.get("/login/?next=/new/")
    assert r.status_code == 303 and r.headers["location"] == "/.auth/login/github?post_login_redirect_uri=%2Fnew%2F"
    r = client.get("/login/?next=//evil.example/")                  # no open redirect
    assert r.headers["location"] == "/.auth/login/github?post_login_redirect_uri=%2F"
    assert "Admin login" in client.get("/").text


def test_admin_role_can_edit(client):
    page = client.get("/new/", headers=ADMIN)
    assert page.status_code == 200 and "t3knoid" in page.text and 'title="Signed in with GitHub"' in page.text
    r = client.post("/new/", data=NEW, headers={**ADMIN, **SAME})
    assert r.status_code == 303 and r.headers["location"] == "/recipes/ube-halaya/"
    assert "set-cookie" not in r.headers                            # the app never sets a cookie here
    assert client.get("/login/", headers=ADMIN).headers["location"] == "/"


def test_signed_in_without_the_role(client):
    assert client.get("/new/", headers=NOT_ADMIN).status_code == 303
    page = client.get("/login/", headers=NOT_ADMIN)
    assert page.status_code == 200 and "stranger" in page.text and "isn't allowed to edit" in page.text
    assert "Sign in with GitHub" in page.text and 'name="password"' not in page.text
    assert client.post("/new/", data=NEW, headers={**NOT_ADMIN, **SAME}).status_code == 401
    assert client.post("/recipes/peanut-noodles/delete/", headers={**NOT_ADMIN, **SAME}).status_code == 401


def test_own_login_routes_are_off(client):
    assert client.post("/login/", data={"username": "admin", "password": "admin"}, headers=SAME).status_code == 404
    assert client.get("/login/entra/").status_code == 404
    r = client.post("/logout/", headers={**ADMIN, **SAME})
    assert r.status_code == 303 and r.headers["location"] == "/.auth/logout?post_logout_redirect_uri=%2F"


def test_visitors_are_sent_to_the_public_site(tmp_path, monkeypatch):
    for p in (FIX / "recipes").glob("*.yaml"):
        (tmp_path / p.name).write_bytes(p.read_bytes())
    monkeypatch.setenv("RECIPEBOX_PUBLIC_URL", "https://recipes.example.com/")
    c = TestClient(create_app(tmp_path, auth=AuthConfig(mode="swa")), follow_redirects=False)
    for path in ("/", "/az/", "/tags/", "/tags/vegan/", "/search/?q=ube", "/recipes/peanut-noodles/"):
        for headers in ({}, NOT_ADMIN):
            r = c.get(path, headers=headers)
            assert r.status_code == 302 and r.headers["location"] == "https://recipes.example.com" + path
    assert c.get("/", headers=ADMIN).status_code == 200                 # the admin stays
    assert c.get("/recipes/peanut-noodles/", headers=ADMIN).status_code == 200
    assert c.get("/new/").headers["location"] == "/login/?next=%2Fnew%2F"   # editor pages: to sign-in
    assert c.get("/login/", headers=NOT_ADMIN).status_code == 200       # "isn't allowed" page stays
    assert c.get("/api/v1/recipes").status_code == 200                  # the read API stays


def test_public_site_redirect_is_off_by_default_and_never_loops(tmp_path, monkeypatch):
    monkeypatch.delenv("RECIPEBOX_PUBLIC_URL", raising=False)
    assert TestClient(create_app(tmp_path, auth=AuthConfig(mode="swa"))).get("/").status_code == 200
    monkeypatch.setenv("RECIPEBOX_PUBLIC_URL", "http://testserver")    # the editor's own address
    assert TestClient(create_app(tmp_path, auth=AuthConfig(mode="swa"))).get("/").status_code == 200
    monkeypatch.setenv("RECIPEBOX_PUBLIC_URL", "https://recipes.example.com")
    local = TestClient(create_app(tmp_path, auth=AuthConfig(secret_key="k")), follow_redirects=False)
    assert local.get("/").status_code == 200                            # only behind Static Web Apps


def test_several_providers_get_a_choice(tmp_path):
    c = TestClient(create_app(tmp_path, auth=AuthConfig(mode="swa", swa_providers=["github", "aad"])))
    page = c.get("/login/?next=/publish/").text
    assert "Sign in with GitHub" in page and "Sign in with Microsoft" in page
    assert "/.auth/login/aad?post_login_redirect_uri=%2Fpublish%2F" in page


@pytest.mark.parametrize("headers,allowed", [
    (SAME, True),
    ({"sec-fetch-site": "none"}, True),                             # typed or bookmarked by the user
    ({"sec-fetch-site": "cross-site"}, False),
    ({"sec-fetch-site": "same-site"}, False),                       # another app on azurestaticapps.net
    ({"origin": "http://testserver"}, True),                        # older browsers: Origin only
    ({"origin": "https://evil.example"}, False),
    ({}, False),                                                    # neither: refused
])
def test_cross_site_changes_are_refused(client, headers, allowed):
    r = client.post("/new/", data=NEW, headers={**ADMIN, **headers})
    assert (r.status_code == 303) is allowed and (r.status_code == 403) is not allowed


def test_api_token_calls_skip_the_cross_site_check(tmp_path, monkeypatch):
    monkeypatch.setenv("RECIPEBOX_API_TOKEN", "tok")
    c = TestClient(create_app(tmp_path, auth=AuthConfig(mode="swa")))
    body = {"title": "Ube Halaya", "ingredients": [{"items": ["yam"]}]}
    assert c.post("/api/v1/recipes", json=body, headers={"authorization": "Bearer tok"}).status_code == 201
    assert c.post("/api/v1/recipes", json=body).status_code == 403   # no token, no browser headers
    assert c.get("/api/v1/recipes").status_code == 200              # reads are never checked


def test_write_api_is_off_without_a_token(tmp_path, monkeypatch):
    monkeypatch.delenv("RECIPEBOX_API_TOKEN", raising=False)
    c = TestClient(create_app(tmp_path, auth=AuthConfig(mode="swa")))
    body = {"title": "Ube Halaya", "ingredients": [{"items": ["yam"]}]}
    r = c.post("/api/v1/recipes", json=body, headers={"origin": "http://testserver"})   # Origin is easy to fake
    assert r.status_code == 403 and "RECIPEBOX_API_TOKEN" in r.json()["detail"]
    assert c.delete("/api/v1/recipes/x", headers=SAME).status_code == 403


def test_app_mode_keeps_its_own_login(tmp_path):
    from test_recipebox import ADMIN_PW, admin_auth
    c = TestClient(create_app(tmp_path, auth=admin_auth()))
    r = c.post("/login/", data={"username": "admin", "password": ADMIN_PW}, follow_redirects=False)
    assert r.status_code == 303 and "recipebox_session" in r.headers["set-cookie"]
    assert c.post("/new/", data=NEW, headers={"sec-fetch-site": "cross-site"}).status_code in (200, 303)
    assert c.get("/new/", headers=ADMIN, follow_redirects=False).status_code == 200  # header means nothing here
    anon = TestClient(create_app(tmp_path, auth=admin_auth()), follow_redirects=False)
    assert anon.get("/new/", headers=ADMIN).status_code == 303


# ---------------------------------------------------------------- inside the Function
def run_shim(headers: list, path="/api/editor", query=b"") -> dict:
    seen = {}

    async def app(scope, receive, send):
        seen.update(scope)
    scope = {"type": "http", "path": path, "raw_path": path.encode(), "query_string": query,
             "headers": headers, "scheme": "http", "server": ("backend.azurewebsites.net", 80)}
    asyncio.run(swa.restore_original_url(app)(scope, None, None))
    return seen


def test_shim_restores_the_original_url():
    s = run_shim([(b"host", b"backend.azurewebsites.net"),
                  (b"x-ms-original-url", b"https://kind-stone.azurestaticapps.net/tags/caf%C3%A9%20au%20lait/?a=1&b=two%20words")])
    assert s["path"] == "/tags/café au lait/"                        # decoded, as ASGI expects
    assert s["raw_path"] == b"/tags/caf%C3%A9%20au%20lait/"
    assert s["query_string"] == b"a=1&b=two%20words"
    assert (s["scheme"], s["server"]) == ("https", ("kind-stone.azurestaticapps.net", 443))
    assert dict(s["headers"])[b"host"] == b"kind-stone.azurestaticapps.net"
    assert [k for k, _ in s["headers"]].count(b"host") == 1
    untouched = run_shim([(b"host", b"x")], path="/api/editor")      # no header: left alone
    assert untouched["path"] == "/api/editor"


def test_shim_end_to_end(client):
    app = swa.restore_original_url(client.app)
    c = TestClient(app, follow_redirects=False)
    orig = {"x-ms-original-url": "https://kind-stone.azurestaticapps.net/recipes/peanut-noodles/"}
    r = c.get("/api/editor", headers=orig)
    assert r.status_code == 200 and "Peanut" in r.text
    # Origin is compared with the public host, not the Function's backend host.
    r = c.post("/api/editor", data=NEW, headers={**ADMIN, "origin": "https://kind-stone.azurestaticapps.net",
                                                 "x-ms-original-url": "https://kind-stone.azurestaticapps.net/new/"})
    assert r.status_code == 303
    # An encoded slash doesn't sneak past the role check.
    r = c.post("/api/editor", headers={**NOT_ADMIN, **SAME,
                                       "x-ms-original-url": "https://kind-stone.azurestaticapps.net/recipes%2Fpeanut-noodles%2Fdelete/"})
    assert r.status_code == 401


def test_function_loads_recipes_before_the_first_request(tmp_path, monkeypatch):
    fake = FakeGitHub(sample_files())
    store_dir = tmp_path / "work"
    monkeypatch.setenv("RECIPEBOX_RECIPES", str(store_dir))
    monkeypatch.delenv("RECIPEBOX_AUTH", raising=False)
    monkeypatch.setattr("recipebox.app.make_publisher", lambda store: GitHubPublisher(store, fake))
    monkeypatch.setattr(swa, "_asgi", None)
    asgi = swa.editor_app()
    import os
    assert os.environ["RECIPEBOX_AUTH"] == "swa"
    assert len(list(store_dir.glob("*.yaml"))) == 5                  # loaded synchronously, not in the background
    page = TestClient(asgi).get("/api/editor", headers={"x-ms-original-url": "https://x.azurestaticapps.net/"})
    assert "Peanut" in page.text
    assert swa.editor_app() is asgi                                 # built once per instance


# ---------------------------------------------------------------- the bundle
def test_bundle(tmp_path):
    req = tmp_path / "requirements.txt"
    req.write_text("fastapi>=0.110\nuvicorn[standard]>=0.29   # the Functions host serves HTTP\n"
                   "jinja2>=3.1\n-r other.txt\n", encoding="utf-8")
    res = swa.bundle(tmp_path / "dist", req, providers=["github"], install=False)
    site, api = tmp_path / "dist" / "site", tmp_path / "dist" / "api"
    assert res["requirements"] == ["fastapi>=0.110", "jinja2>=3.1"]
    assert (site / "static" / "style.css").exists() and (site / "static" / "app.js").exists()
    assert (site / "index.html").read_text(encoding="utf-8").startswith("<!DOCTYPE html>")  # deploys need one

    cfg = json.loads((site / "staticwebapp.config.json").read_text(encoding="utf-8"))
    assert cfg["platform"]["apiRuntime"] == "python:3.11"
    assert cfg["routes"][-1] == {"route": "/*", "rewrite": "/api/editor"}
    assert {"route": "/.auth/login/aad", "statusCode": 404} in cfg["routes"]
    assert not any(r.get("allowedRoles") for r in cfg["routes"])    # the app checks access itself

    fn = json.loads((api / "editor" / "function.json").read_text(encoding="utf-8"))
    assert fn["bindings"][0]["route"] == "{*path}" and "post" in fn["bindings"][0]["methods"]
    assert json.loads((api / "host.json").read_text(encoding="utf-8"))["extensions"]["http"]["routePrefix"] == "api"
    init = (api / "editor" / "__init__.py").read_text(encoding="utf-8")
    compile(init, "__init__.py", "exec")
    assert "from recipebox.swa import main" in init
    assert (api / "recipebox" / "app.py").exists() and (api / "recipebox" / "templates" / "base.html").exists()
    assert not (api / "recipebox" / "static").exists() and not list(api.rglob("__pycache__"))
    assert (api / "requirements.txt").read_text(encoding="utf-8").splitlines() == ["azure-functions", "fastapi>=0.110", "jinja2>=3.1"]

    swa.bundle(tmp_path / "dist", req, providers=["github", "aad"], install=False)   # rebuilds cleanly
    cfg = json.loads((site / "staticwebapp.config.json").read_text(encoding="utf-8"))
    assert not any(r["route"].startswith("/.auth/") for r in cfg["routes"])


def test_app_starts_without_static_folder(tmp_path, monkeypatch):
    """The bundle's Function has no recipebox/static (Static Web Apps serves it), yet must start."""
    import recipebox.app as app_module
    monkeypatch.setattr(app_module, "STATIC", tmp_path / "missing")
    page = TestClient(app_module.create_app(tmp_path / "recipes")).get("/")
    assert page.status_code == 200 and "/static/style.css" in page.text
