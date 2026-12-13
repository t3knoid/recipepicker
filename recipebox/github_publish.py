"""Publish recipes through the GitHub REST API (no git clone needed).

Used by a hosted editor, e.g. on Azure App Service. Settings:

  RECIPEBOX_GITHUB_REPO     owner/name, e.g. t3knoid/recipepicker
  RECIPEBOX_GITHUB_TOKEN    fine-grained token: this repo only, "Contents: Read and write"
  RECIPEBOX_GITHUB_BRANCH   branch to read and commit to (default: main)
  RECIPEBOX_GITHUB_PATH     folder of recipe files in the repo (default: recipes)

How it keeps the editor's copy and GitHub in step:
  * The recipes folder on the server (e.g. /home/data/recipes) is a working copy. A small state
    file, .github-sync.json, records the GitHub version (blob SHA) of each recipe at the last
    sync or publish.
  * Sync downloads what changed on GitHub (e.g. recipes you pushed from your computer). A recipe
    changed both here and on GitHub is a conflict: the local copy is kept and reported.
  * Changes are worked out locally by comparing files with the state file, so the Publish count
    costs no API calls.
  * Publish makes one commit with all selected files (Git Data API) and refuses to overwrite a
    recipe that changed on GitHub since the last sync.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import threading
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from .publish import Change, PublishError, PublishResult, RepoInfo, SyncResult, default_message
from .storage import RecipeStore

API = "https://api.github.com"
STATE_FILE = ".github-sync.json"
TIMEOUT = 30


def blob_sha(data: bytes) -> str:
    """The SHA git (and GitHub) gives a file with these exact bytes."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


class GitHubError(PublishError):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class GitHubAPI:
    """Just enough of the GitHub REST API, using the standard library."""

    def __init__(self, repo: str, token: str, api: str = API):
        self.repo, self.token, self.api = repo, token, api.rstrip("/")

    def request(self, method: str, path: str, body: dict | None = None) -> Any:
        url = f"{self.api}/repos/{self.repo}/{path.lstrip('/')}"
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": f"Bearer {self.token}", "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "recipebox-editor",
            **({"Content-Type": "application/json"} if data else {})})
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as e:
            try:
                detail = json.loads(e.read() or b"{}").get("message", "")
            except ValueError:
                detail = ""
            raise GitHubError(e.code, _explain(e.code, detail, self.repo)) from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise GitHubError(0, f"Couldn't reach GitHub: {getattr(e, 'reason', e)}") from None
        return json.loads(raw) if raw else None


def _explain(status: int, detail: str, repo: str) -> str:
    if status == 401:
        return "GitHub rejected the token (RECIPEBOX_GITHUB_TOKEN). It may have expired or been revoked."
    if status == 403:
        return (f"The token isn't allowed to do that on {repo}. It needs 'Contents: Read and write' "
                f"for this repository. ({detail})")
    if status == 404:
        return f"GitHub couldn't find {repo} (or the branch/folder), or the token can't see it."
    return f"GitHub error {status}: {detail or 'unknown error'}"


class GitHubPublisher:
    def __init__(self, store: RecipeStore, api: GitHubAPI, branch: str = "main", folder: str = "recipes"):
        self.store, self.api, self.branch = store, api, branch
        self.folder = folder.strip("/")
        self._lock = threading.Lock()

    @classmethod
    def from_env(cls, store: RecipeStore) -> "GitHubPublisher":
        repo = os.environ.get("RECIPEBOX_GITHUB_REPO", "").strip()
        token = os.environ.get("RECIPEBOX_GITHUB_TOKEN", "").strip()
        return cls(store, GitHubAPI(repo, token), os.environ.get("RECIPEBOX_GITHUB_BRANCH") or "main",
                   os.environ.get("RECIPEBOX_GITHUB_PATH") or "recipes")

    # ---------------------------------------------------------------- local state
    @property
    def state_path(self) -> Path:
        return self.store.root / STATE_FILE

    def _state(self) -> dict[str, str]:
        try:
            return json.loads(self.state_path.read_text(encoding="utf-8")).get("files", {})
        except (OSError, ValueError):
            return {}

    def _save_state(self, files: dict[str, str]) -> None:
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"branch": self.branch, "files": files}, indent=1, sort_keys=True),
                       encoding="utf-8")
        os.replace(tmp, self.state_path)

    @property
    def synced(self) -> bool:
        return self.state_path.exists()

    def _repo_path(self, slug: str) -> str:
        return f"{self.folder}/{slug}.yaml" if self.folder else f"{slug}.yaml"

    def _local(self) -> dict[str, bytes]:
        return {self._repo_path(p.stem): p.read_bytes() for p in sorted(self.store.root.glob("*.yaml"))}

    # ---------------------------------------------------------------- GitHub reads
    def _head(self) -> tuple[str, str]:
        """(commit SHA, tree SHA) of the branch tip."""
        ref = self.api.request("GET", f"git/ref/heads/{self.branch}")
        commit = ref["object"]["sha"]
        return commit, self.api.request("GET", f"git/commits/{commit}")["tree"]["sha"]

    def _remote(self, commit: str) -> dict[str, str]:
        """{repo path: blob SHA} of the recipe files at this commit."""
        try:
            items = self.api.request("GET", f"contents/{self.folder}?ref={commit}") if self.folder else \
                self.api.request("GET", f"contents?ref={commit}")
        except GitHubError as e:
            if e.status == 404:
                return {}  # folder doesn't exist yet
            raise
        return {i["path"]: i["sha"] for i in items if i.get("type") == "file" and i["path"].endswith(".yaml")}

    def _download(self, sha: str) -> bytes:
        blob = self.api.request("GET", f"git/blobs/{sha}")
        return base64.b64decode(blob["content"])

    # ---------------------------------------------------------------- interface used by the app
    def info(self) -> RepoInfo:
        if not (self.api.repo and self.api.token):
            return RepoInfo(ok=False, kind="github",
                            error="Set RECIPEBOX_GITHUB_REPO and RECIPEBOX_GITHUB_TOKEN to publish to GitHub.")
        try:
            self.api.request("GET", f"git/ref/heads/{self.branch}")
        except GitHubError as e:
            return RepoInfo(ok=False, kind="github", error=str(e), branch=self.branch, upstream=self.api.repo)
        return RepoInfo(ok=True, kind="github", can_sync=True, branch=self.branch,
                        upstream=self.api.repo, remote="GitHub")

    def changes(self) -> list[Change]:
        state, local = self._state(), self._local()
        found: dict[str, Change] = {}
        for path, data in local.items():
            base = state.get(path)
            if base is None or blob_sha(data) != base:
                slug = Path(path).stem
                r = self.store.get(slug)
                found[slug] = Change(slug, path, "new" if base is None else "modified",
                                     r.title if r else slug, bool(r and r.draft))
        for path in state:
            if path not in local:
                slug = Path(path).stem
                found[slug] = Change(slug, path, "deleted", slug)
        for r in self.store.all():  # drafts that match GitHub still need publishing
            if r.draft and r.slug not in found:
                found[r.slug] = Change(r.slug, self._repo_path(r.slug), "draft", r.title, True)
        order = {"new": 0, "draft": 1, "modified": 2, "deleted": 3}
        return sorted(found.values(), key=lambda c: (order[c.kind], c.title.lower()))

    def sync(self) -> SyncResult:
        """Bring GitHub's changes into the local folder without losing local edits."""
        with self._lock:
            commit, _ = self._head()
            remote, state, local = self._remote(commit), self._state(), self._local()
            res, new_state, fetch = SyncResult(), {}, []
            for path, rsha in remote.items():
                base, data = state.get(path), local.get(path)
                lsha = blob_sha(data) if data is not None else None
                if lsha == rsha:
                    new_state[path] = rsha                       # already identical
                elif data is None:
                    if base == rsha:
                        new_state[path] = base                   # deleted here, not yet published
                    elif base is None:
                        fetch.append((path, rsha))               # new on GitHub
                        new_state[path] = rsha
                        res.downloaded.append(Path(path).stem)
                    else:                                        # deleted here, changed on GitHub
                        new_state[path] = base
                        res.conflicts.append(Path(path).stem)
                elif lsha == base:
                    fetch.append((path, rsha))                   # changed only on GitHub
                    new_state[path] = rsha
                    res.downloaded.append(Path(path).stem)
                elif base == rsha:
                    new_state[path] = base                       # changed only here: publish later
                else:
                    if base:
                        new_state[path] = base                   # changed in both places
                    res.conflicts.append(Path(path).stem)
            for path, base in state.items():
                if path in remote:
                    continue                                     # deleted on GitHub:
                data = local.get(path)
                if data is not None and blob_sha(data) == base:
                    (self.store.root / Path(path).name).unlink()  # unchanged here, so delete too
                    res.deleted.append(Path(path).stem)
                elif data is not None:
                    res.conflicts.append(Path(path).stem)        # edited here: keep, will re-add
            # Download in parallel: the first sync fetches every recipe. If one fails, the state
            # isn't saved, and the next sync treats files that did arrive as already identical.
            with ThreadPoolExecutor(max_workers=8) as pool:
                for (path, _), data in zip(fetch, pool.map(lambda f: self._download(f[1]), fetch)):
                    self._write(path, data)
            self._save_state(new_state)
            self.store.generation += 1
            return res

    def _write(self, path: str, data: bytes) -> None:
        target = self.store.root / Path(path).name
        tmp = target.with_suffix(".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, target)

    def publish(self, slugs: list[str], message: str | None = None) -> PublishResult:
        with self._lock:
            available = {c.slug: c for c in self.changes()}
            unknown = [s for s in slugs if s not in available]
            if unknown:
                raise PublishError(f"Nothing to publish for: {', '.join(unknown)}. Reload the page and try again.")
            chosen = [available[s] for s in slugs]
            if not chosen:
                raise PublishError("Choose at least one recipe to publish.")

            commit, tree = self._head()
            remote, state = self._remote(commit), self._state()
            clashes = [c.title for c in chosen if remote.get(c.path) != state.get(c.path)]
            if clashes:
                raise PublishError(f"Changed on GitHub since your last sync: {', '.join(clashes)}. "
                                   "Click Sync from GitHub, check the recipe, then publish again.")

            for c in chosen:  # drafts become published recipes
                r = self.store.get(c.slug)
                if r and r.draft:
                    self.store.write_raw(r.model_copy(update={"draft": False}))

            entries, new_shas = [], {}
            for c in chosen:
                f = self.store.root / Path(c.path).name
                if f.exists():
                    data = f.read_bytes()
                    entries.append({"path": c.path, "mode": "100644", "type": "blob",
                                    "content": data.decode("utf-8")})
                    new_shas[c.path] = blob_sha(data)
                else:
                    entries.append({"path": c.path, "mode": "100644", "type": "blob", "sha": None})
                    new_shas[c.path] = None
            new_tree = self.api.request("POST", "git/trees", {"base_tree": tree, "tree": entries})["sha"]
            msg = (message or "").strip() or default_message(chosen)
            new_commit = self.api.request("POST", "git/commits",
                                          {"message": msg, "tree": new_tree, "parents": [commit]})["sha"]
            try:
                self.api.request("PATCH", f"git/refs/heads/{self.branch}", {"sha": new_commit, "force": False})
            except GitHubError as e:
                if e.status == 422:
                    raise PublishError("Someone pushed to GitHub at the same moment. Click Publish again.") from None
                raise

            for path, sha in new_shas.items():
                if sha is None:
                    state.pop(path, None)
                else:
                    state[path] = sha
            self._save_state(state)
            self.store.generation += 1
            return PublishResult(published=[c.title for c in chosen], commit=new_commit[:7], pushed=True,
                                 log=[f"Committed {len(chosen)} recipe file(s) to {self.api.repo} "
                                      f"({self.branch}) as {new_commit[:7]}. The site rebuilds in a minute or two."])
