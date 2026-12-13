from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from recipebox.app import create_app
from recipebox.auth import AuthConfig, EntraLogin, hash_password, safe_next, verify_password

from test_recipebox import ADMIN_PW, admin_auth, sample_recipes

TENANT = "11111111-2222-3333-4444-555555555555"


@pytest.fixture
def anon(tmp_path):
    sample_recipes(tmp_path)
    return TestClient(create_app(tmp_path, auth=admin_auth()))


def login(c, user="admin", pw=ADMIN_PW, next="/"):
    return c.post("/login/", data={"username": user, "password": pw, "next": next}, follow_redirects=False)


def test_password_hashing():
    h = hash_password("hunter2hunter2", n=2**10)
    assert h.startswith("scrypt$") and verify_password("hunter2hunter2", h)
    assert not verify_password("hunter2hunter3", h)
    assert not verify_password("x", "garbage") and not verify_password("x", "")
    assert hash_password("same", n=2**10) != hash_password("same", n=2**10)  # salted


def test_safe_next():
    assert safe_next("/recipes/x/edit/") == "/recipes/x/edit/"
    for bad in ["https://evil.example", "//evil.example", "/\\evil.example", "", None, "javascript:x"]:
        assert safe_next(bad) == "/"


def test_editor_needs_login(anon):
    # read-only pages are public and show no edit controls
    home = anon.get("/").text
    assert "/edit/" not in home and "+ New recipe" not in home and "Admin login" in home
    assert "/edit/" not in anon.get("/recipes/pork-bbq-skewers/").text
    # editor pages redirect to the login page, remembering where you were going
    r = anon.get("/recipes/pork-bbq-skewers/edit/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login/?next=%2Frecipes%2Fpork-bbq-skewers%2Fedit%2F"
    assert anon.get("/new/", follow_redirects=False).status_code == 303
    # changes are refused
    for path in ["/new/", "/new/preview/", "/recipes/pork-bbq-skewers/edit/",
                 "/recipes/pork-bbq-skewers/preview/", "/recipes/pork-bbq-skewers/delete/"]:
        r = anon.post(path, data={"title": "Hacked"})
        assert r.status_code == 401 and "Log in" in r.text, path
    assert anon.get("/api/v1/recipes/pork-bbq-skewers").json()["title"] == "Pork BBQ Skewers"


def test_password_login_and_logout(anon):
    assert "Sign in with Microsoft" not in anon.get("/login/").text
    assert login(anon, pw="wrong").status_code == 401
    assert login(anon, user="root").status_code == 401
    r = login(anon, next="/recipes/pork-bbq-skewers/edit/")
    assert r.status_code == 303 and r.headers["location"] == "/recipes/pork-bbq-skewers/edit/"
    assert anon.get("/recipes/pork-bbq-skewers/edit/").status_code == 200
    home = anon.get("/").text
    assert "+ New recipe" in home and "Log out" in home and "Admin login" not in home
    # open redirects are ignored
    assert anon.post("/logout/", follow_redirects=False).status_code == 303
    assert login(anon, next="https://evil.example/").headers["location"] == "/"
    anon.post("/logout/")
    assert anon.get("/new/", follow_redirects=False).status_code == 303


def test_login_throttle(anon):
    for _ in range(5):
        assert login(anon, pw="nope").status_code == 401
    assert login(anon).status_code == 429  # even the right password, until the window passes


def test_tampered_session_cookie_is_rejected(tmp_path):
    sample_recipes(tmp_path)
    a = TestClient(create_app(tmp_path, auth=admin_auth()))
    login(a)
    # same cookie on a server with another secret key
    b = TestClient(create_app(tmp_path, auth=AuthConfig(secret_key="other", password_hash="x")))
    b.cookies.update(a.cookies)
    assert b.get("/new/", follow_redirects=False).status_code == 303


def test_default_admin_password_on_localhost(tmp_path):
    c = TestClient(create_app(tmp_path, auth=AuthConfig(secret_key="k")), client=("127.0.0.1", 5000))
    page = c.get("/login/").text
    assert "Default login" in page and "hash-password" in page
    assert login(c, pw=ADMIN_PW).status_code == 401
    r = login(c, pw="admin", next="/new/")
    assert r.status_code == 303 and r.headers["location"] == "/new/"
    assert c.get("/new/").status_code == 200
    assert "default admin password" in c.get("/").text  # nag banner


@pytest.mark.parametrize("host", ["203.0.113.7", "192.168.1.20", "testclient"])
def test_default_admin_password_refused_remotely(tmp_path, host):
    c = TestClient(create_app(tmp_path, auth=AuthConfig(secret_key="k")), client=(host, 5000))
    r = login(c, pw="admin")
    assert r.status_code == 403 and "only works on this computer" in r.text
    assert c.get("/new/", follow_redirects=False).status_code == 303


def test_default_password_off_once_configured(tmp_path, monkeypatch):
    local = ("127.0.0.1", 5000)
    # a real password replaces the default
    c = TestClient(create_app(tmp_path, auth=admin_auth()), client=local)
    assert login(c, pw="admin").status_code == 401 and "Default login" not in c.get("/login/").text
    assert login(c).status_code == 303
    assert "default admin password" not in c.get("/").text
    # so does Entra ID alone
    entra = AuthConfig(secret_key="k", entra_tenant=TENANT, entra_client_id="cid", entra_client_secret="s")
    assert not entra.password_enabled
    c = TestClient(create_app(tmp_path, auth=entra), client=local)
    assert login(c, pw="admin").status_code == 400


# ---------------------------------------------------------------- Entra ID
class FakeMsal:
    """Stands in for msal.ConfidentialClientApplication."""

    def __init__(self, claims):
        self.claims = claims

    def initiate_auth_code_flow(self, scopes, redirect_uri=None, prompt=None, **kw):
        self.redirect_uri = redirect_uri
        return {"auth_uri": f"https://login.microsoftonline.com/{TENANT}/oauth2/v2.0/authorize?state=abc",
                "state": "abc", "nonce": "n", "code_verifier": "v", "redirect_uri": redirect_uri, "scope": []}

    def acquire_token_by_auth_code_flow(self, flow, params):
        if params.get("state") != flow["state"]:
            raise ValueError("state mismatch")
        if params.get("error"):
            return {"error": params["error"], "error_description": "User cancelled"}
        return {"id_token_claims": self.claims}


def entra_client(tmp_path, monkeypatch, claims, **kw):
    sample_recipes(tmp_path)
    cfg = AuthConfig(secret_key="k", entra_tenant=TENANT, entra_client_id="cid", entra_client_secret="sec", **kw)
    fake = FakeMsal(claims)
    monkeypatch.setattr(EntraLogin, "client", lambda self: fake)
    return TestClient(create_app(tmp_path, auth=cfg)), fake


def entra_login(c, state="abc", next="/new/", **extra):
    r = c.get("/login/entra/", params={"next": next}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("https://login.microsoftonline.com/")
    return c.get("/auth/entra/callback", params={"code": "c", "state": state, **extra}, follow_redirects=False)


def test_entra_login_allowlisted_user(tmp_path, monkeypatch):
    claims = {"tid": TENANT, "oid": "o-1", "preferred_username": "Chef@Example.com", "name": "Chef"}
    c, fake = entra_client(tmp_path, monkeypatch, claims, entra_admins={"chef@example.com"})
    page = c.get("/login/").text
    assert "Sign in with Microsoft" in page and 'name="password"' not in page
    r = entra_login(c)
    assert r.status_code == 303 and r.headers["location"] == "/new/"
    assert fake.redirect_uri == "http://testserver/auth/entra/callback"
    assert c.get("/new/").status_code == 200
    assert "Chef" in c.get("/").text


def test_entra_login_by_app_role(tmp_path, monkeypatch):
    claims = {"tid": TENANT, "oid": "o-2", "roles": ["Recipes.Admin"]}
    c, _ = entra_client(tmp_path, monkeypatch, claims)
    assert entra_login(c).status_code == 303
    assert c.get("/new/").status_code == 200


@pytest.mark.parametrize("claims,why", [
    ({"tid": TENANT, "oid": "o-3", "preferred_username": "guest@example.com"}, "allowed to edit recipes"),
    ({"tid": "99999999-2222-3333-4444-555555555555", "oid": "o-1",
      "preferred_username": "chef@example.com"}, "different organization"),
])
def test_entra_login_refused(tmp_path, monkeypatch, claims, why):
    c, _ = entra_client(tmp_path, monkeypatch, claims, entra_admins={"chef@example.com"})
    r = entra_login(c)
    assert r.status_code == 403 and why in r.text
    assert c.get("/new/", follow_redirects=False).status_code == 303


def test_entra_bad_state_and_cancel(tmp_path, monkeypatch):
    c, _ = entra_client(tmp_path, monkeypatch, {"tid": TENANT, "oid": "o-1"}, entra_admins={"o-1"})
    assert entra_login(c, state="forged").status_code == 403
    assert entra_login(c, error="access_denied").status_code == 403
    # callback without having started a login
    assert c.get("/auth/entra/callback?code=c&state=abc").status_code == 403


def test_entra_routes_absent_when_not_configured(anon):
    assert anon.get("/login/entra/", follow_redirects=False).status_code == 404
