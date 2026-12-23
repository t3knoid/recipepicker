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
    """The Git Data endpoints GitHubPublisher uses, for any number of branches, in memory."""

    def __init__(self, files: dict[str, bytes], repo="me/recipes", token="tok"):
        self.repo, self.token = repo, token
        self.blobs: dict[str, bytes] = {}
        self.trees: dict[str, dict[str, str]] = {}
        self.commits: dict[str, dict] = {}
        self.refs: dict[str, str] = {}
        self.calls: list[tuple[str, str]] = []
        self.race: set[str] = set()  # branches whose next ref update fails as if someone pushed first
        self.refs["main"] = self._commit(self._tree({p: self._blob(d) for p, d in files.items()}), [], "init")

    @property
    def ref(self) -> str:
        return self.refs["main"]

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

    def files(self, branch="main") -> dict[str, bytes]:
        return {p: self.blobs[s] for p, s in self.trees[self.commits[self.refs[branch]]["tree"]].items()}

    def history(self, branch: str) -> list[str]:
        """Commit messages from the branch tip back to its root."""
        out, sha = [], self.refs[branch]
        while sha:
            out.append(self.commits[sha]["message"])
            sha = (self.commits[sha]["parents"] or [None])[0]
        return out

    def manifest(self) -> dict:
        return json.loads(self.files("drafts")["drafts.json"])["drafts"]

    def push(self, changes: dict[str, bytes | None], message="push from laptop", branch="main"):
        entries = dict(self.trees[self.commits[self.refs[branch]]["tree"]])
        for p, d in changes.items():
            if d is None:
                entries.pop(p)
            else:
                entries[p] = self._blob(d)
        self.refs[branch] = self._commit(self._tree(entries), [self.refs[branch]], message)

    def request(self, method, path, body=None):
        self.calls.append((method, path))
        if method == "GET" and path.startswith("git/ref/heads/"):
            branch = path[len("git/ref/heads/"):]
            if branch not in self.refs:
                raise GitHubError(404, "Not Found")
            return {"object": {"sha": self.refs[branch]}}
        if method == "GET" and path.startswith("git/commits/"):
            return {"tree": {"sha": self.commits[path.split("/")[-1]]["tree"]}}
        if method == "GET" and path.startswith("git/trees/"):
            tree = path[len("git/trees/"):].split("?")[0]
            return {"tree": [{"path": p, "sha": s, "type": "blob"} for p, s in self.trees[tree].items()],
                    "truncated": False}
        if method == "GET" and path.startswith("git/blobs/"):
            return {"content": base64.b64encode(self.blobs[path.split("/")[-1]]).decode()}
        if method == "POST" and path == "git/trees":
            entries = dict(self.trees[body["base_tree"]]) if body.get("base_tree") else {}
            for e in body["tree"]:
                if "content" in e:
                    entries[e["path"]] = self._blob(e["content"].encode("utf-8"))
                elif e["sha"] is None:
                    if e["path"] not in entries:
                        raise GitHubError(422, "GitHub tree entry not found")
                    entries.pop(e["path"])
                else:
                    assert e["sha"] in self.blobs, "tree entry points at a blob GitHub doesn't have"
                    entries[e["path"]] = e["sha"]
            return {"sha": self._tree(entries)}
        if method == "POST" and path == "git/commits":
            return {"sha": self._commit(body["tree"], body["parents"], body["message"])}
        if method == "POST" and path == "git/refs":
            branch = body["ref"][len("refs/heads/"):]
            if branch in self.refs or branch in self.race:
                self.race.discard(branch)
                raise GitHubError(422, "Reference already exists")
            self.refs[branch] = body["sha"]
            return {"object": {"sha": body["sha"]}}
        if method == "PATCH" and path.startswith("git/refs/heads/"):
            branch = path[len("git/refs/heads/"):]
            if branch in self.race or (not body.get("force") and self.commits[body["sha"]]["parents"] != [self.refs[branch]]):
                self.race.discard(branch)
                raise GitHubError(422, "Update is not a fast forward")
            self.refs[branch] = body["sha"]
            return {"object": {"sha": body["sha"]}}
        raise AssertionError(f"unexpected call {method} {path}")


def sample_files() -> dict[str, bytes]:
    return {f"recipes/{p.name}": p.read_bytes() for p in (FIX / "recipes").glob("*.yaml")}


@pytest.fixture
def gh(tmp_path):
    """(publisher, fake GitHub, store) with an empty working copy, like a fresh serverless instance."""
    fake = FakeGitHub({**sample_files(), "README.md": b"hi"})
    store = RecipeStore(tmp_path / "data")
    return GitHubPublisher(store, fake), fake, store


def edit(store, slug, extra=b"notes: more garlic\n"):
    p = store.root / f"{slug}.yaml"
    p.write_bytes(p.read_bytes() + extra)


def test_blob_sha_matches_git():
    assert blob_sha(b"") == "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"
    assert blob_sha(b"hello\n") == "ce013625030ba8dba906f756967f9e9ca394464a"


def test_first_sync_downloads_everything(gh):
    pub, fake, store = gh
    assert not pub.synced and pub.changes() == [] and pub.save_drafts() == []
    res = pub.sync()
    assert sorted(res.downloaded) == sorted(p.stem for p in (FIX / "recipes").glob("*.yaml"))
    assert pub.synced and pub.changes() == [] and len(store.all()) == 5
    assert pub.sync().downloaded == []  # nothing new the second time
    assert "drafts" not in fake.refs    # no drafts branch until the first draft


def test_changes_cost_no_api_calls(gh):
    pub, fake, store = gh
    pub.sync()
    fake.calls.clear()
    edit(store, "peanut-noodles")
    [c] = pub.changes()
    assert (c.kind, c.saved, c.conflict) == ("modified", False, False) and pub.unsaved_count() == 1
    assert fake.calls == []


def test_save_drafts_commits_to_the_drafts_branch_only(gh):
    pub, fake, store = gh
    pub.sync()
    main_before = fake.ref
    edit(store, "peanut-noodles")
    assert pub.save_drafts() == ["peanut-noodles"]
    assert fake.ref == main_before                                  # main untouched: no site rebuild
    drafts = fake.files("drafts")
    assert drafts["recipes/peanut-noodles.yaml"] == (store.root / "peanut-noodles.yaml").read_bytes()
    assert fake.manifest() == {"recipes/peanut-noodles.yaml":
                               {"base": blob_sha(sample_files()["recipes/peanut-noodles.yaml"])}}
    assert fake.commits[fake.refs["drafts"]]["parents"] == []       # an orphan branch
    [c] = pub.changes()
    assert c.saved and pub.unsaved_count() == 0
    assert pub.save_drafts() == []                                  # nothing new: no commit

    edit(store, "peanut-noodles", b"notes: even more\n")
    pub.save_drafts()
    assert len(fake.history("drafts")) == 2                         # one commit per draft save


def test_publish_squashes_the_recipes_drafts(gh):
    pub, fake, store = gh
    pub.sync()
    for i in range(3):                                              # three draft saves of one recipe
        edit(store, "peanut-noodles", f"# edit {i}\n".encode())
        pub.save_drafts()
    edit(store, "pork-bbq-skewers")                                 # another recipe, still pending
    pub.save_drafts()
    assert len(fake.history("drafts")) == 4

    before = fake.ref
    res = pub.publish(["peanut-noodles"])
    assert res.pushed and res.published == ["Peanut Noodles"]
    assert fake.commits[fake.ref]["parents"] == [before]            # exactly one commit on main
    assert fake.files()["recipes/peanut-noodles.yaml"] == (store.root / "peanut-noodles.yaml").read_bytes()
    assert fake.history("drafts") == ["Drafts: 1 pending"]          # squashed: one parentless commit
    assert list(fake.manifest()) == ["recipes/pork-bbq-skewers.yaml"]
    assert "recipes/peanut-noodles.yaml" not in fake.files("drafts")
    assert fake.files("drafts")["recipes/pork-bbq-skewers.yaml"] == (store.root / "pork-bbq-skewers.yaml").read_bytes()
    assert [c.slug for c in pub.changes()] == ["pork-bbq-skewers"]


def test_publish_new_draft_recipe(gh):
    pub, fake, store = gh
    pub.sync()
    from recipebox.models import RecipeIn
    store.save(RecipeIn(title="Ube Halaya", ingredients=[{"items": ["2 lbs purple yam"]}], draft=True))
    [c] = pub.changes()
    assert (c.slug, c.kind, c.draft, c.saved) == ("ube-halaya", "new", True, False)
    pub.publish(["ube-halaya"])                                     # saves the draft first, then publishes
    on_github = fake.files()["recipes/ube-halaya.yaml"]
    assert b"draft" not in on_github and b"\r\n" not in on_github
    assert not store.get("ube-halaya").draft and pub.changes() == [] and fake.manifest() == {}


def test_drafts_survive_a_restart(gh, tmp_path):
    pub, fake, store = gh
    pub.sync()
    edit(store, "peanut-noodles")
    store.delete("mystery-post")
    pub.save_drafts()
    edit(store, "pork-bbq-skewers")                                 # unsaved: lost with the instance

    fresh_store = RecipeStore(tmp_path / "new-instance")
    fresh = GitHubPublisher(fresh_store, fake)
    fresh.sync()
    assert (fresh_store.root / "peanut-noodles.yaml").read_bytes() == (store.root / "peanut-noodles.yaml").read_bytes()
    assert not (fresh_store.root / "mystery-post.yaml").exists()
    assert {(c.slug, c.kind, c.saved) for c in fresh.changes()} == {("peanut-noodles", "modified", True),
                                                                    ("mystery-post", "deleted", True)}
    fresh.publish(["mystery-post"])
    assert "recipes/mystery-post.yaml" not in fake.files()


def test_sync_brings_in_github_changes_and_keeps_unsaved_edits(gh):
    pub, fake, store = gh
    pub.sync()
    edit(store, "pork-bbq-skewers")                                 # unsaved edit GitHub doesn't touch
    edited = fake.files()["recipes/peanut-noodles.yaml"].replace(b"Peanut", b"Spicy Peanut", 1)
    fake.push({"recipes/peanut-noodles.yaml": edited, "recipes/mystery-post.yaml": None,
               "recipes/new-one.yaml": b"title: New One\nslug: new-one\n"})
    res = pub.sync()
    assert sorted(res.downloaded) == ["new-one", "peanut-noodles"] and res.deleted == ["mystery-post"]
    assert res.conflicts == []
    assert (store.root / "peanut-noodles.yaml").read_bytes() == edited
    assert [(c.slug, c.saved) for c in pub.changes()] == [("pork-bbq-skewers", False)]


def test_edit_changed_on_github_is_a_conflict(gh):
    pub, fake, store = gh
    pub.sync()
    edit(store, "peanut-noodles", b"notes: mine\n")
    pub.save_drafts()
    theirs = fake.files()["recipes/peanut-noodles.yaml"] + b"notes: theirs\n"
    fake.push({"recipes/peanut-noodles.yaml": theirs})

    main_before = fake.ref
    with pytest.raises(PublishError, match="Changed on GitHub since you started editing"):
        pub.publish(["peanut-noodles"])
    assert fake.ref == main_before                                  # nothing written
    [c] = pub.changes()
    assert c.conflict                                               # the page offers Overwrite / Discard

    pub.publish(["peanut-noodles"], overwrite=["peanut-noodles"])
    assert fake.files()["recipes/peanut-noodles.yaml"].endswith(b"notes: mine\n")


def test_unsaved_edit_changed_on_github_conflicts_on_sync(gh):
    pub, fake, store = gh
    pub.sync()
    path = store.root / "peanut-noodles.yaml"
    edit(store, "peanut-noodles", b"notes: mine\n")
    mine = path.read_bytes()
    fake.push({"recipes/peanut-noodles.yaml": fake.files()["recipes/peanut-noodles.yaml"] + b"notes: theirs\n"})
    res = pub.sync()
    assert res.conflicts == ["peanut-noodles"] and path.read_bytes() == mine  # local copy kept
    pub.save_drafts()                                               # its base is still the old version
    with pytest.raises(PublishError, match="Changed on GitHub"):
        pub.publish(["peanut-noodles"])


def test_discard_goes_back_to_main(gh):
    pub, fake, store = gh
    pub.sync()
    original = (store.root / "peanut-noodles.yaml").read_bytes()
    edit(store, "peanut-noodles")
    pub.save_drafts()
    edit(store, "pork-bbq-skewers")
    pub.save_drafts()
    pub.discard("peanut-noodles")
    assert (store.root / "peanut-noodles.yaml").read_bytes() == original
    assert list(fake.manifest()) == ["recipes/pork-bbq-skewers.yaml"]
    assert [c.slug for c in pub.changes()] == ["pork-bbq-skewers"]

    from recipebox.models import RecipeIn
    store.save(RecipeIn(title="Ube Halaya", draft=True))           # a new recipe: discard removes it
    pub.save_drafts()
    pub.discard("ube-halaya")
    assert store.get("ube-halaya") is None and "recipes/ube-halaya.yaml" not in fake.files("drafts")


def test_new_recipe_deleted_before_publishing_leaves_nothing(gh):
    pub, fake, store = gh
    pub.sync()
    from recipebox.models import RecipeIn
    store.save(RecipeIn(title="Ube Halaya", draft=True))
    pub.save_drafts()
    store.delete("ube-halaya")
    assert pub.changes() == []
    pub.save_drafts()
    assert fake.manifest() == {} and "recipes/ube-halaya.yaml" not in fake.files("drafts")


def test_rename_is_a_new_recipe_and_a_deletion(gh):
    pub, fake, store = gh
    pub.sync()
    from recipebox.models import RecipeIn
    r = store.get("peanut-noodles")
    store.save(RecipeIn(**{**r.model_dump(), "slug": "sesame-noodles"}), slug="peanut-noodles")
    assert {(c.slug, c.kind) for c in pub.changes()} == {("sesame-noodles", "new"), ("peanut-noodles", "deleted")}
    pub.publish(["sesame-noodles", "peanut-noodles"])
    files = fake.files()
    assert "recipes/sesame-noodles.yaml" in files and "recipes/peanut-noodles.yaml" not in files
    assert fake.manifest() == {}


def test_draft_save_retries_after_a_race(gh):
    pub, fake, store = gh
    pub.sync()
    edit(store, "peanut-noodles")
    pub.save_drafts()
    edit(store, "pork-bbq-skewers")
    fake.race.add("drafts")                                         # another tab saved at the same moment
    assert pub.save_drafts() == ["pork-bbq-skewers"]
    assert set(fake.manifest()) == {"recipes/peanut-noodles.yaml", "recipes/pork-bbq-skewers.yaml"}


def test_failed_tidy_up_is_finished_by_the_next_sync(gh, monkeypatch):
    pub, fake, store = gh
    pub.sync()
    edit(store, "peanut-noodles")
    pub.save_drafts()

    def broken(self, remove):
        raise PublishError("GitHub hiccup")
    with monkeypatch.context() as m:
        m.setattr(GitHubPublisher, "_rewrite_drafts", broken)
        res = pub.publish(["peanut-noodles"])
    assert res.pushed and "next sync" in res.log[-1]
    assert "recipes/peanut-noodles.yaml" in fake.manifest()         # left behind on the drafts branch
    assert pub.changes() == []                                      # but it matches main: not shown

    pub.sync()
    assert fake.manifest() == {}                                    # dropped: identical to main


def test_publish_race_and_guards(gh):
    pub, fake, store = gh
    with pytest.raises(PublishError, match="hasn't loaded"):
        pub.publish(["x"])
    pub.sync()
    store.delete("mystery-post")
    with pytest.raises(PublishError, match="Nothing to publish for: nope"):
        pub.publish(["nope"])
    with pytest.raises(PublishError, match="at least one"):
        pub.publish([])
    fake.race.add("main")
    with pytest.raises(PublishError, match="at the same moment"):
        pub.publish(["mystery-post"])
    assert [c.kind for c in pub.changes()] == ["deleted"]           # still pending; can retry
    pub.publish(["mystery-post"])
    assert "recipes/mystery-post.yaml" not in fake.files() and fake.manifest() == {}


def test_publish_deletion_and_unrelated_github_change(gh):
    pub, fake, store = gh
    pub.sync()
    store.delete("mystery-post")
    fake.push({"README.md": b"updated elsewhere"})                  # not a recipe we touch: no clash
    [c] = pub.changes()
    assert c.kind == "deleted"
    pub.publish(["mystery-post"])
    files = fake.files()
    assert "recipes/mystery-post.yaml" not in files and files["README.md"] == b"updated elsewhere"
    assert pub.changes() == []


def test_info_and_make_publisher(tmp_path, monkeypatch):
    store = RecipeStore(tmp_path)
    assert isinstance(make_publisher(store), GitPublisher)
    monkeypatch.setenv("RECIPEBOX_GITHUB_REPO", "me/recipes")
    monkeypatch.setenv("RECIPEBOX_GITHUB_DRAFTS_BRANCH", "wip")
    monkeypatch.delenv("RECIPEBOX_GITHUB_TOKEN", raising=False)
    pub = make_publisher(store)
    assert isinstance(pub, GitHubPublisher) and pub.api.repo == "me/recipes" and pub.drafts_branch == "wip"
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
    assert anon.post("/drafts/save/").status_code == 401
    assert anon.post("/recipes/peanut-noodles/discard/").status_code == 401


def test_drafts_through_the_web_app(gh):
    pub, fake, store = gh
    pub.sync()
    c = TestClient(create_app(store.root, auth=admin_auth(), publisher=pub))
    c.post("/login/", data={"username": "admin", "password": ADMIN_PW})
    assert 'data-unsaved="0"' in c.get("/").text

    r = c.post("/new/", data=NEW, follow_redirects=True)            # saved here, not yet on GitHub
    assert 'data-draft-status data-unsaved="1"' in r.text
    page = c.get("/publish/").text
    assert "unsaved" in page and "Discard" in page

    r = c.post("/drafts/save/")                                     # what the page does in the background
    assert r.status_code == 200 and r.json() == {"saved": ["ube-halaya"], "unsaved": 0}
    assert "recipes/ube-halaya.yaml" in fake.files("drafts") and "recipes/ube-halaya.yaml" not in fake.files()
    assert 'data-unsaved="0"' in c.get("/").text

    # A conflict: offered Overwrite, refused without it, published with it.
    edit(store, "peanut-noodles", b"notes: mine\n")
    c.post("/drafts/save/")
    fake.push({"recipes/peanut-noodles.yaml": fake.files()["recipes/peanut-noodles.yaml"] + b"notes: theirs\n"})
    r = c.post("/publish/", data={"slug": "peanut-noodles"})
    assert r.status_code == 400 and "Changed on GitHub" in r.text and 'name="overwrite"' in r.text
    r = c.post("/publish/", data={"slug": "peanut-noodles", "overwrite": "peanut-noodles"})
    assert r.status_code == 200 and fake.files()["recipes/peanut-noodles.yaml"].endswith(b"notes: mine\n")

    # Discard throws the draft away.
    r = c.post("/recipes/ube-halaya/discard/", follow_redirects=True)
    assert r.status_code == 200 and store.get("ube-halaya") is None and fake.manifest() == {}

    class Down(FakeGitHub):
        def request(self, method, path, body=None):
            raise GitHubError(0, "Couldn't reach GitHub: offline")
    edit(store, "pork-bbq-skewers")
    pub.api = Down({})
    r = c.post("/drafts/save/")
    assert r.status_code == 502 and "offline" in r.json()["error"]


def test_local_git_editor_has_no_drafts(tmp_path):
    c = TestClient(create_app(tmp_path, auth=admin_auth(), publisher=GitPublisher(RecipeStore(tmp_path))))
    c.post("/login/", data={"username": "admin", "password": ADMIN_PW})
    assert "data-draft-status" not in c.get("/").text
    assert c.post("/drafts/save/").status_code == 404
    assert c.post("/recipes/x/discard/").status_code == 404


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
