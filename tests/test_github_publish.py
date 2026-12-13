"""The hosted-editor pieces: publishing through the GitHub API (against an in-memory fake of
GitHub), the client address behind a proxy, and the static site's link to the editor."""
import base64
import json
import uuid

import pytest
from fastapi.testclient import TestClient

from recipebox import publish
from recipebox.app import create_app
from recipebox.auth import AuthConfig, EntraLogin
from recipebox.build import build
from recipebox.github_publish import GitHubError, GitHubPublisher, blob_sha
from recipebox.publish import GitPublisher, PublishError, make_publisher
from recipebox.render import SiteConfig
from recipebox.storage import RecipeStore

from test_recipebox import ADMIN_PW, FIX, admin_auth

NEW = {"title": "Ube Halaya", "tags": "Filipino, Dessert", "ingredients_text": "2 lbs purple yam"}


class FakeGitHub:
    """The Git Data and Contents endpoints GitHubPublisher uses, for one branch, in memory."""

    def __init__(self, files: dict[str, bytes], repo="me/recipes", token="tok"):
        self.repo, self.token = repo, token
        self.blobs: dict[str, bytes] = {}
        self.trees: dict[str, dict[str, str]] = {}
        self.commits: dict[str, dict] = {}
        self.calls: list[tuple[str, str]] = []
        self.race = False  # make the next ref update fail as if someone pushed first
        self.ref = self._commit(self._tree({p: self._blob(d) for p, d in files.items()}), [], "init")

    # helpers that also let a test act as "someone pushing from their computer"
    def _blob(self, data: bytes) -> str:
        sha = blob_sha(data)
        self.blobs[sha] = data
        return sha

    def _tree(self, entries: dict[str, str]) -> str:
        sha = uuid.uuid4().hex
        self.trees[sha] = dict(entries)
        return sha

    def _commit(self, tree: str, parents: list[str], message: str) -> str:
        sha = uuid.uuid4().hex + "abcd"
        self.commits[sha] = {"tree": tree, "parents": parents, "message": message}
        return sha

    def files(self) -> dict[str, bytes]:
        return {p: self.blobs[s] for p, s in self.trees[self.commits[self.ref]["tree"]].items()}

    def push(self, changes: dict[str, bytes | None], message="push from laptop"):
        entries = dict(self.trees[self.commits[self.ref]["tree"]])
        for p, d in changes.items():
            if d is None:
                entries.pop(p)
            else:
                entries[p] = self._blob(d)
        self.ref = self._commit(self._tree(entries), [self.ref], message)

    def request(self, method, path, body=None):
        self.calls.append((method, path))
        if method == "GET" and path == "git/ref/heads/main":
            return {"object": {"sha": self.ref}}
        if method == "GET" and path.startswith("git/commits/"):
            return {"tree": {"sha": self.commits[path.split("/")[-1]]["tree"]}}
        if method == "GET" and path.startswith("contents/"):
            folder, ref = path[len("contents/"):].split("?ref=")
            tree = self.trees[self.commits[ref]["tree"]]
            items = [{"path": p, "sha": s, "type": "file"} for p, s in tree.items()
                     if p.rsplit("/", 1)[0] == folder]
            if not items:
                raise GitHubError(404, "Not Found")
            return items
        if method == "GET" and path.startswith("git/blobs/"):
            return {"content": base64.b64encode(self.blobs[path.split("/")[-1]]).decode()}
        if method == "POST" and path == "git/trees":
            entries = dict(self.trees[body["base_tree"]])
            for e in body["tree"]:
                if "content" in e:
                    entries[e["path"]] = self._blob(e["content"].encode("utf-8"))
                elif e["sha"] is None:
                    if e["path"] not in entries:
                        raise GitHubError(422, "GitHub tree entry not found")
                    entries.pop(e["path"])
            return {"sha": self._tree(entries)}
        if method == "POST" and path == "git/commits":
            return {"sha": self._commit(body["tree"], body["parents"], body["message"])}
        if method == "PATCH" and path == "git/refs/heads/main":
            if self.race or self.commits[body["sha"]]["parents"] != [self.ref]:
                self.race = False
                raise GitHubError(422, "Update is not a fast forward")
            self.ref = body["sha"]
            return {"object": {"sha": self.ref}}
        raise AssertionError(f"unexpected call {method} {path}")


def sample_files() -> dict[str, bytes]:
    return {f"recipes/{p.name}": p.read_bytes() for p in (FIX / "recipes").glob("*.yaml")}


@pytest.fixture
def gh(tmp_path):
    """(publisher, fake GitHub, store) with an empty local folder, like a fresh Azure app."""
    fake = FakeGitHub({**sample_files(), "README.md": b"hi"})
    store = RecipeStore(tmp_path / "data")
    return GitHubPublisher(store, fake), fake, store


def test_blob_sha_matches_git():
    assert blob_sha(b"") == "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"
    assert blob_sha(b"hello\n") == "ce013625030ba8dba906f756967f9e9ca394464a"


def test_first_sync_downloads_everything(gh):
    pub, fake, store = gh
    assert not pub.synced and len(pub.changes()) == 0
    res = pub.sync()
    assert sorted(res.downloaded) == sorted(p.stem for p in (FIX / "recipes").glob("*.yaml"))
    assert pub.synced and pub.changes() == [] and len(store.all()) == 5
    assert pub.sync().downloaded == []  # nothing new the second time


def test_publish_new_draft(gh):
    pub, fake, store = gh
    pub.sync()
    from recipebox.models import RecipeIn
    store.save(RecipeIn(title="Ube Halaya", ingredients=[{"items": ["2 lbs purple yam"]}], draft=True))
    [c] = pub.changes()
    assert (c.slug, c.kind, c.draft) == ("ube-halaya", "new", True)

    before = fake.ref
    res = pub.publish(["ube-halaya"])
    assert res.pushed and res.published == ["Ube Halaya"]
    assert fake.commits[fake.ref]["parents"] == [before]
    assert "Ube Halaya" in fake.commits[fake.ref]["message"]
    on_github = fake.files()["recipes/ube-halaya.yaml"]
    assert b"draft" not in on_github and b"\r\n" not in on_github
    assert not store.get("ube-halaya").draft and pub.changes() == []


def test_changes_cost_no_api_calls(gh):
    pub, fake, store = gh
    pub.sync()
    fake.calls.clear()
    (store.root / "peanut-noodles.yaml").write_bytes(
        (store.root / "peanut-noodles.yaml").read_bytes() + b"notes: more garlic\n")
    assert [c.kind for c in pub.changes()] == ["modified"] and fake.calls == []


def test_sync_brings_in_github_changes(gh):
    pub, fake, store = gh
    pub.sync()
    edited = fake.files()["recipes/peanut-noodles.yaml"].replace(b"Peanut", b"Spicy Peanut", 1)
    fake.push({"recipes/peanut-noodles.yaml": edited, "recipes/mystery-post.yaml": None,
               "recipes/new-one.yaml": b"title: New One\nslug: new-one\n"})
    res = pub.sync()
    assert sorted(res.downloaded) == ["new-one", "peanut-noodles"] and res.deleted == ["mystery-post"]
    assert res.conflicts == [] and pub.changes() == []
    assert (store.root / "peanut-noodles.yaml").read_bytes() == edited
    assert not (store.root / "mystery-post.yaml").exists()


def test_edits_in_both_places_conflict(gh):
    pub, fake, store = gh
    pub.sync()
    path = store.root / "peanut-noodles.yaml"
    mine = path.read_bytes() + b"notes: mine\n"
    path.write_bytes(mine)
    fake.push({"recipes/peanut-noodles.yaml": fake.files()["recipes/peanut-noodles.yaml"] + b"notes: theirs\n"})

    with pytest.raises(PublishError, match="Changed on GitHub since your last sync"):
        pub.publish(["peanut-noodles"])
    res = pub.sync()
    assert res.conflicts == ["peanut-noodles"] and path.read_bytes() == mine  # local copy kept
    with pytest.raises(PublishError, match="Changed on GitHub"):
        pub.publish(["peanut-noodles"])  # still refused: nothing silently overwritten


def test_publish_deletion_and_unrelated_github_change(gh):
    pub, fake, store = gh
    pub.sync()
    store.delete("mystery-post")
    fake.push({"README.md": b"updated elsewhere"})  # not a recipe we touch: no clash
    [c] = pub.changes()
    assert c.kind == "deleted"
    pub.publish(["mystery-post"])
    files = fake.files()
    assert "recipes/mystery-post.yaml" not in files and files["README.md"] == b"updated elsewhere"
    assert pub.changes() == []


def test_publish_race_and_guards(gh):
    pub, fake, store = gh
    pub.sync()
    store.delete("mystery-post")
    with pytest.raises(PublishError, match="Nothing to publish for: nope"):
        pub.publish(["nope"])
    with pytest.raises(PublishError, match="at least one"):
        pub.publish([])
    fake.race = True
    with pytest.raises(PublishError, match="at the same moment"):
        pub.publish(["mystery-post"])
    assert [c.kind for c in pub.changes()] == ["deleted"]  # nothing recorded; can retry
    pub.publish(["mystery-post"])
    assert "recipes/mystery-post.yaml" not in fake.files()


def test_info_and_make_publisher(tmp_path, monkeypatch):
    store = RecipeStore(tmp_path)
    assert isinstance(make_publisher(store), GitPublisher)
    monkeypatch.setenv("RECIPEBOX_GITHUB_REPO", "me/recipes")
    monkeypatch.delenv("RECIPEBOX_GITHUB_TOKEN", raising=False)
    pub = make_publisher(store)
    assert isinstance(pub, GitHubPublisher) and pub.api.repo == "me/recipes"
    info = pub.info()
    assert not info.ok and "RECIPEBOX_GITHUB_TOKEN" in info.error
    assert publish.Publisher is GitPublisher  # old name still works

    class Denied(FakeGitHub):
        def request(self, method, path, body=None):
            raise GitHubError(401, "GitHub rejected the token")
    info = GitHubPublisher(store, Denied({})).info()
    assert not info.ok and "rejected the token" in info.error


# ---------------------------------------------------------------- through the web app
def test_publish_page_with_github(gh):
    pub, fake, store = gh
    c = TestClient(create_app(store.root, auth=admin_auth(), publisher=pub))
    c.post("/login/", data={"username": "admin", "password": ADMIN_PW})
    page = c.get("/publish/").text
    assert "Sync from GitHub" in page and "hasn't loaded the recipes" in page

    r = c.post("/publish/sync/")
    assert r.status_code == 200 and "Updated: " in r.text and "Peanut" in c.get("/").text

    c.post("/new/", data=NEW)
    r = c.post("/publish/", data={"slug": "ube-halaya", "message": ""})
    assert r.status_code == 200, r.text
    assert "recipes/ube-halaya.yaml" in fake.files()

    anon = TestClient(create_app(store.root, publisher=pub))
    assert anon.post("/publish/sync/").status_code == 401


# ---------------------------------------------------------------- behind Azure's proxy
@pytest.mark.parametrize("xff,hops,expected", [
    ("203.0.113.9:51234", "1", "203.0.113.9"),
    ("127.0.0.1, 203.0.113.9:51234", "1", "203.0.113.9"),   # a visitor can't fake localhost
    ("[2001:db8::1]:443", "1", "2001:db8::1"),
    ("2001:db8::1", "1", "2001:db8::1"),
    ("127.0.0.1", "0", "testclient"),                        # header ignored without hops
])
def test_client_ip_behind_proxy(tmp_path, monkeypatch, xff, hops, expected):
    from starlette.requests import Request
    from recipebox.app import client_ip
    monkeypatch.setenv("RECIPEBOX_PROXY_HOPS", hops)
    req = Request({"type": "http", "headers": [(b"x-forwarded-for", xff.encode())],
                   "client": ("testclient", 5000)})
    assert client_ip(req) == expected


def test_default_login_off_on_azure(tmp_path, monkeypatch):
    for k in ("RECIPEBOX_ADMIN_PASSWORD_HASH", "RECIPEBOX_ALLOW_DEFAULT_LOGIN", "RECIPEBOX_ENTRA_TENANT_ID"):
        monkeypatch.delenv(k, raising=False)
    assert AuthConfig.from_env().default_password_active
    monkeypatch.setenv("WEBSITE_SITE_NAME", "my-recipes")  # set by App Service
    cfg = AuthConfig.from_env()
    assert not cfg.default_password_active and not cfg.any_enabled
    page = TestClient(create_app(tmp_path, auth=cfg), client=("127.0.0.1", 1)).get("/login/").text
    assert "No login method is set up" in page


def test_entra_redirect_uses_base_url(tmp_path, monkeypatch):
    monkeypatch.setenv("RECIPEBOX_BASE_URL", "https://my-recipes.azurewebsites.net")
    from test_auth import TENANT, FakeMsal
    fake = FakeMsal({})
    monkeypatch.setattr(EntraLogin, "client", lambda self: fake)
    cfg = AuthConfig(secret_key="k", entra_tenant=TENANT, entra_client_id="cid", entra_client_secret="s")
    TestClient(create_app(tmp_path, auth=cfg)).get("/login/entra/", follow_redirects=False)
    assert fake.redirect_uri == "https://my-recipes.azurewebsites.net/auth/entra/callback"


def test_static_site_links_to_editor(tmp_path, monkeypatch):
    (tmp_path / "r").mkdir()
    (tmp_path / "r" / "a.yaml").write_bytes((FIX / "recipes" / "peanut-noodles.yaml").read_bytes())
    build(tmp_path / "r", tmp_path / "plain", SiteConfig(static_mode=True))
    assert "Admin login" not in (tmp_path / "plain" / "index.html").read_text(encoding="utf-8")
    monkeypatch.setenv("RECIPEBOX_EDITOR_URL", "https://my-recipes.azurewebsites.net/")
    build(tmp_path / "r", tmp_path / "linked", SiteConfig(static_mode=True))
    assert 'href="https://my-recipes.azurewebsites.net/login/"' in \
        (tmp_path / "linked" / "index.html").read_text(encoding="utf-8")
