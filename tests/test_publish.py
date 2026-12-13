"""Drafts and the Publish button, against a real git repo with a local bare 'GitHub' remote."""
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from recipebox.app import create_app
from recipebox.build import build
from recipebox.render import SiteConfig
from recipebox.storage import RecipeStore

from test_recipebox import ADMIN_PW, admin_auth, sample_recipes

pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="git not installed")

NEW = {"title": "Ube Halaya", "tags": "Filipino, Dessert", "ingredients_text": "2 lbs purple yam"}


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    """work/ is a clone of remote.git with the sample recipes committed and pushed."""
    remote, work = tmp_path / "remote.git", tmp_path / "work"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(work)], check=True)
    for k, v in [("user.name", "Test"), ("user.email", "t@example.com"), ("core.autocrlf", "false")]:
        git(work, "config", k, v)
    sample_recipes(work / "recipes")
    (work / "README.md").write_text("hi")
    git(work, "add", ".")
    git(work, "commit", "-qm", "init")
    git(work, "remote", "add", "origin", str(remote))
    git(work, "push", "-q", "-u", "origin", "main")
    return work, remote


def admin_client(recipes_dir):
    c = TestClient(create_app(recipes_dir, auth=admin_auth()))
    c.post("/login/", data={"username": "admin", "password": ADMIN_PW})
    return c


def remote_files(remote):
    return set(git(remote, "ls-tree", "--name-only", "main", "recipes/").split())


def test_draft_is_hidden_until_published(repo):
    work, remote = repo
    admin = admin_client(work / "recipes")
    assert "Save draft" in admin.get("/new/").text
    admin.post("/new/", data=NEW)
    assert RecipeStore(work / "recipes").get("ube-halaya").draft

    # the admin sees it, marked as a draft; visitors and the public API don't
    assert "draft" in admin.get("/").text and "Draft: only you" in admin.get("/recipes/ube-halaya/").text
    public = TestClient(create_app(work / "recipes", auth=admin_auth()))
    assert "Ube Halaya" not in public.get("/").text and "Ube Halaya" not in public.get("/az/").text
    assert public.get("/recipes/ube-halaya/").status_code == 404
    assert "dessert" not in public.get("/tags/").text.lower()
    assert public.get("/tags/dessert/").status_code == 404
    assert public.get("/api/v1/recipes/ube-halaya").status_code == 404
    assert public.get("/api/v1/recipes.json").json()["count"] == 5
    assert all(r["slug"] != "ube-halaya" for r in public.get("/api/v1/search-index.json").json())

    # the static build leaves drafts out, even if a draft were committed
    stats = build(work / "recipes", work.parent / "site", SiteConfig(static_mode=True))
    assert stats["recipes"] == 5 and not (work.parent / "site/recipes/ube-halaya").exists()


def test_publish_commits_and_pushes(repo):
    work, remote = repo
    admin = admin_client(work / "recipes")
    admin.post("/new/", data=NEW)
    # edit a published recipe: it stays published, the change waits for Publish
    admin.post("/recipes/peanut-noodles/edit/", data={"title": "Peanut Noodles (spicy)", "ingredients_text": "1 lb noodles"})
    assert not RecipeStore(work / "recipes").get("peanut-noodles").draft
    admin.post("/recipes/mystery-post/delete/")
    (work / "README.md").write_text("unrelated change")
    git(work, "add", "README.md")  # staged by the user: must not be committed by Publish

    page = admin.get("/publish/").text
    assert "Publish <span class=\"count\">3</span>" in admin.get("/").text
    for text in ["Ube Halaya", "Peanut Noodles (spicy)", "mystery-post", "deleted", "branch <strong>main</strong>"]:
        assert text in page, text

    r = admin.post("/publish/", data={"slug": ["ube-halaya", "peanut-noodles", "mystery-post"]})
    assert r.status_code == 200 and "Published." in r.text
    files = remote_files(remote)
    assert "recipes/ube-halaya.yaml" in files and "recipes/mystery-post.yaml" not in files
    assert "draft" not in git(remote, "show", "main:recipes/ube-halaya.yaml")
    assert "Peanut Noodles (spicy)" in git(remote, "show", "main:recipes/peanut-noodles.yaml")
    assert git(remote, "log", "-1", "--format=%s", "main") == "Publish 3 recipes: Ube Halaya, Peanut Noodles (spicy), mystery-post"
    assert git(work, "status", "--porcelain") == "M  README.md"  # left alone, still staged
    assert "Nothing to publish" in admin.get("/publish/").text

    # now public
    public = TestClient(create_app(work / "recipes", auth=admin_auth()))
    assert public.get("/recipes/ube-halaya/").status_code == 200


def test_publish_only_selected_with_custom_message(repo):
    work, remote = repo
    admin = admin_client(work / "recipes")
    admin.post("/new/", data=NEW)
    admin.post("/new/", data={"title": "Turon", "ingredients_text": "6 saba bananas"})
    r = admin.post("/publish/", data={"slug": ["turon"], "message": "Add turon"})
    assert "Published." in r.text
    assert git(remote, "log", "-1", "--format=%s", "main") == "Add turon"
    assert "recipes/turon.yaml" in remote_files(remote) and "recipes/ube-halaya.yaml" not in remote_files(remote)
    assert RecipeStore(work / "recipes").get("ube-halaya").draft  # still a draft


def test_committed_draft_still_needs_publishing(repo):
    work, remote = repo
    admin = admin_client(work / "recipes")
    admin.post("/new/", data=NEW)
    git(work, "add", "recipes")
    git(work, "commit", "-qm", "manual")  # the user committed the draft by hand
    assert "Ube Halaya" in admin.get("/publish/").text
    assert "Published." in admin.post("/publish/", data={"slug": ["ube-halaya"]}).text
    assert "draft" not in git(remote, "show", "main:recipes/ube-halaya.yaml")


def test_push_rejected_keeps_commit_and_retries(repo, tmp_path):
    work, remote = repo
    # someone else pushes first (e.g. an edit made on github.com)
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", str(remote), str(other)], check=True)
    git(other, "config", "user.email", "o@example.com")
    git(other, "config", "user.name", "Other")
    (other / "README.md").write_text("edited on GitHub")
    git(other, "commit", "-qam", "edit readme")
    git(other, "push", "-q")

    admin = admin_client(work / "recipes")
    admin.post("/new/", data=NEW)
    r = admin.post("/publish/", data={"slug": ["ube-halaya"]})
    assert r.status_code == 502 and "Not published yet" in r.text and "git pull --rebase" in r.text
    assert "recipes/ube-halaya.yaml" not in remote_files(remote)

    git(work, "pull", "-q", "--rebase")
    page = admin.get("/publish/").text
    assert "1 commit on this computer hasn&#39;t been pushed yet" in page and "Push to GitHub" in page
    assert "Published." in admin.post("/publish/", data={}).text
    assert "recipes/ube-halaya.yaml" in remote_files(remote)


def test_publish_guards(repo, tmp_path):
    work, _ = repo
    admin = admin_client(work / "recipes")
    # only recipes that have something to publish can be named
    r = admin.post("/publish/", data={"slug": ["../README"]})
    assert r.status_code == 400 and "Nothing to publish for" in r.text
    assert admin.post("/publish/", data={}).status_code == 400  # nothing chosen, nothing unpushed
    # not logged in
    anon = TestClient(create_app(work / "recipes", auth=admin_auth()))
    assert anon.get("/publish/", follow_redirects=False).status_code == 303
    assert anon.post("/publish/", data={"slug": ["x"]}).status_code == 401
    # recipes folder outside any git repo
    loose = tmp_path / "loose"
    sample_recipes(loose)
    page = admin_client(loose).get("/publish/").text
    assert "isn&#39;t inside a git repository" in page


def test_api_create_is_draft_by_default(repo, monkeypatch):
    work, _ = repo
    monkeypatch.setenv("RECIPEBOX_API_TOKEN", "tok")
    c = TestClient(create_app(work / "recipes", auth=admin_auth()))
    h = {"Authorization": "Bearer tok"}
    assert c.post("/api/v1/recipes", json={"title": "Draft Toast"}, headers=h).json()["slug"] == "draft-toast"
    assert c.get("/api/v1/recipes/draft-toast").status_code == 404
    c.post("/api/v1/recipes", json={"title": "Live Toast", "draft": False}, headers=h)
    assert c.get("/api/v1/recipes/live-toast").status_code == 200
    c.put("/api/v1/recipes/live-toast", json={"title": "Live Toast 2"}, headers=h)  # stays published
    assert c.get("/api/v1/recipes/live-toast").json()["title"] == "Live Toast 2"
