"""Publish recipes through the GitHub REST API (no git clone needed), with drafts kept on GitHub.

Used by the hosted editor. Settings:

  RECIPEBOX_GITHUB_REPO            owner/name, e.g. t3knoid/recipepicker
  RECIPEBOX_GITHUB_TOKEN           fine-grained token: this repo only, "Contents: Read and write"
  RECIPEBOX_GITHUB_BRANCH          branch the public site builds from (default: main)
  RECIPEBOX_GITHUB_DRAFTS_BRANCH   branch that holds unpublished drafts (default: drafts)
  RECIPEBOX_GITHUB_PATH            folder of recipe files in the repo (default: recipes)

Where an edit lives:
  1. Save writes the recipe to the editor's working copy, a folder that may not survive a restart.
     Until step 2 it's "unsaved": only on this server.
  2. Saving drafts commits every unsaved edit to the drafts branch: an orphan branch holding the
     drafted recipe files (at the same paths as on main) and drafts.json, which records each
     draft's base: the main version (blob SHA) the edit started from, or null for a new recipe.
     No workflow runs for that branch, so drafts never rebuild the site.
  3. Publish makes one commit on main with the selected recipes, then rewrites the drafts branch
     as a single parentless commit without them: their draft history is squashed away.

The working copy is rebuilt from GitHub on the first sync (main, with the drafts on top), so it can
live in a temporary folder: by default it does (config.working_copy_dir). A fresh start downloads
each branch as one tarball. Nothing is kept on the server that isn't also on GitHub, apart from
unsaved edits.

Conflicts: a draft whose base no longer matches main (the recipe changed on GitHub since the edit
started) isn't published unless the admin chooses to overwrite it or discards the draft.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import tarfile
import threading
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .publish import Change, PublishError, PublishResult, RepoInfo, SyncResult, default_message
from .storage import RecipeStore

API = "https://api.github.com"
DRAFTS_FILE = "drafts.json"
TIMEOUT = 30
RETRIES = 3  # attempts at a ref update that lost a race
MAX_ARCHIVE = 64 * 2**20  # refuse a repository tarball larger than this


def blob_sha(data: bytes) -> str:
    """The SHA git (and GitHub) gives a file with these exact bytes."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


class GitHubError(PublishError):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class _DropAuthOnRedirect(urllib.request.HTTPRedirectHandler):
    """Follow redirects, but don't send the token to another host.

    The tarball endpoint redirects to codeload.github.com with a short-lived link of its own."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and urlsplit(newurl).netloc != urlsplit(req.full_url).netloc:
            new.remove_header("Authorization")
        return new


_opener = urllib.request.build_opener(_DropAuthOnRedirect)


class GitHubAPI:
    """Just enough of the GitHub REST API, using the standard library."""

    def __init__(self, repo: str, token: str, api: str = API):
        self.repo, self.token, self.api = repo, token, api.rstrip("/")

    def request(self, method: str, path: str, body: dict | None = None) -> Any:
        data = json.dumps(body).encode() if body is not None else None
        raw = self._send(method, path, data, "application/vnd.github+json")
        return json.loads(raw) if raw else None

    def archive(self, ref: str) -> bytes:
        """The repository at this commit, as a gzipped tarball: one request for every file."""
        return self._send("GET", f"tarball/{ref}", None, "application/vnd.github+json", limit=MAX_ARCHIVE)

    def _send(self, method: str, path: str, data: bytes | None, accept: str, limit: int | None = None) -> bytes:
        url = f"{self.api}/repos/{self.repo}/{path.lstrip('/')}"
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": f"Bearer {self.token}", "Accept": accept,
            "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "recipebox-editor",
            **({"Content-Type": "application/json"} if data else {})})
        try:
            with _opener.open(req, timeout=TIMEOUT) as resp:
                raw = resp.read(limit + 1) if limit else resp.read()
            if limit and len(raw) > limit:
                raise GitHubError(0, f"The repository download is larger than {limit // 2**20} MB.")
        except urllib.error.HTTPError as e:
            try:
                detail = json.loads(e.read() or b"{}").get("message", "")
            except ValueError:
                detail = ""
            raise GitHubError(e.code, _explain(e.code, detail, self.repo)) from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise GitHubError(0, f"Couldn't reach GitHub: {getattr(e, 'reason', e)}") from None
        return raw


def untar(archive: bytes, wanted: set[str]) -> dict[str, bytes]:
    """The wanted files from a GitHub tarball, whose paths all start with one top folder.

    Only reads members into memory: nothing is written using a name from the archive."""
    out: dict[str, bytes] = {}
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tf:
        for m in tf:
            path = m.name.split("/", 1)[1] if "/" in m.name else ""
            if m.isfile() and path in wanted:
                f = tf.extractfile(m)
                if f is not None:
                    out[path] = f.read()
    return out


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
    drafts_enabled = True  # the app offers background draft saves and Discard
    archive_min = 8        # fetch at least this many files as one tarball rather than one by one

    def __init__(self, store: RecipeStore, api: GitHubAPI, branch: str = "main", folder: str = "recipes",
                 drafts_branch: str = "drafts"):
        self.store, self.api, self.branch, self.drafts_branch = store, api, branch, drafts_branch
        self.folder = folder.strip("/")
        self._lock = threading.RLock()
        self._synced = False
        self._main: dict[str, str] = {}          # repo path -> blob SHA on main, at the last sync/publish
        self._drafts: dict[str, dict] = {}       # repo path -> {"base": SHA | None, "sha": SHA | None (deleted)}
        self._known: dict[str, str] = {}         # repo path -> SHA the working copy held at the last sync/save

    @classmethod
    def from_env(cls, store: RecipeStore) -> "GitHubPublisher":
        repo = os.environ.get("RECIPEBOX_GITHUB_REPO", "").strip()
        token = os.environ.get("RECIPEBOX_GITHUB_TOKEN", "").strip()
        return cls(store, GitHubAPI(repo, token), os.environ.get("RECIPEBOX_GITHUB_BRANCH") or "main",
                   os.environ.get("RECIPEBOX_GITHUB_PATH") or "recipes",
                   os.environ.get("RECIPEBOX_GITHUB_DRAFTS_BRANCH") or "drafts")

    @property
    def synced(self) -> bool:
        return self._synced

    # ---------------------------------------------------------------- the working copy
    def _repo_path(self, slug: str) -> str:
        return f"{self.folder}/{slug}.yaml" if self.folder else f"{slug}.yaml"

    def _is_recipe(self, path: str) -> bool:
        folder, _, name = path.rpartition("/")
        return folder == self.folder and name.endswith(".yaml")

    def _local(self) -> dict[str, bytes]:
        return {self._repo_path(p.stem): p.read_bytes() for p in sorted(self.store.root.glob("*.yaml"))}

    def _unsaved(self) -> dict[str, bytes | None]:
        """Edits that are only in the working copy: {path: new content, or None if deleted here}."""
        local = self._local()
        out: dict[str, bytes | None] = {p: d for p, d in local.items() if blob_sha(d) != self._known.get(p)}
        out.update({p: None for p in self._known if p not in local})
        return out

    def unsaved_count(self) -> int:
        return len(self._unsaved()) if self._synced else 0

    def _base(self, path: str) -> str | None:
        """The main version an edit of this file started from."""
        d = self._drafts.get(path)
        return d["base"] if d else self._known.get(path)

    def _write(self, path: str, data: bytes) -> None:
        target = self.store.root / Path(path).name
        tmp = target.with_suffix(".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, target)

    # ---------------------------------------------------------------- GitHub reads
    def _ref(self, branch: str) -> str | None:
        try:
            return self.api.request("GET", f"git/ref/heads/{branch}")["object"]["sha"]
        except GitHubError as e:
            if e.status == 404:
                return None
            raise

    def _tree_of(self, commit: str) -> str:
        return self.api.request("GET", f"git/commits/{commit}")["tree"]["sha"]

    def _files(self, tree: str) -> dict[str, str]:
        """{path: blob SHA} of every file in a tree."""
        items = self.api.request("GET", f"git/trees/{tree}?recursive=1")["tree"]
        return {i["path"]: i["sha"] for i in items if i.get("type") == "blob"}

    def _download(self, sha: str) -> bytes:
        return base64.b64decode(self.api.request("GET", f"git/blobs/{sha}")["content"])

    def _fetch(self, commit: str, wanted: dict[str, str]) -> dict[str, bytes]:
        """{path: content} of these files ({path: blob SHA}) at this commit.

        Many files come in one tarball request; each is checked against its blob SHA, so anything
        the archive changed (e.g. line endings from .gitattributes) is downloaded on its own instead,
        as are all of them if the tarball fails."""
        out: dict[str, bytes] = {}
        if len(wanted) >= self.archive_min:
            try:
                for path, data in untar(self.api.archive(commit), set(wanted)).items():
                    if blob_sha(data) == wanted[path]:
                        out[path] = data
            except (GitHubError, tarfile.TarError, OSError, EOFError):
                pass
        rest = [(p, sha) for p, sha in wanted.items() if p not in out]
        with ThreadPoolExecutor(max_workers=8) as pool:
            for (path, _), data in zip(rest, pool.map(lambda f: self._download(f[1]), rest)):
                out[path] = data
        return out

    def _read_main(self) -> tuple[str, str, dict[str, str]]:
        commit = self._ref(self.branch)
        if commit is None:
            raise GitHubError(404, _explain(404, "", self.api.repo))
        tree = self._tree_of(commit)
        return commit, tree, {p: s for p, s in self._files(tree).items() if self._is_recipe(p)}

    def _read_drafts(self) -> tuple[str | None, str | None, dict[str, dict]]:
        """(head commit, tree, drafts) of the drafts branch; (None, None, {}) if it doesn't exist."""
        head = self._ref(self.drafts_branch)
        if head is None:
            return None, None, {}
        tree = self._tree_of(head)
        files = self._files(tree)
        manifest = json.loads(self._download(files[DRAFTS_FILE])) if DRAFTS_FILE in files else {}
        drafts = {}
        for path, entry in (manifest.get("drafts") or {}).items():
            if entry.get("deleted"):
                drafts[path] = {"base": entry.get("base"), "sha": None}
            elif path in files:
                drafts[path] = {"base": entry.get("base"), "sha": files[path]}
        return head, tree, drafts

    # ---------------------------------------------------------------- GitHub writes
    def _commit(self, base_tree: str | None, entries: list[dict], parents: list[str], message: str) -> str:
        body: dict = {"tree": entries}
        if base_tree:
            body["base_tree"] = base_tree
        tree = self.api.request("POST", "git/trees", body)["sha"]
        return self.api.request("POST", "git/commits", {"message": message, "tree": tree, "parents": parents})["sha"]

    def _move(self, branch: str, old: str | None, new: str, force: bool = False) -> bool:
        """Point the branch at a new commit. False if someone else moved it first."""
        try:
            if old is None:
                self.api.request("POST", "git/refs", {"ref": f"refs/heads/{branch}", "sha": new})
            else:
                self.api.request("PATCH", f"git/refs/heads/{branch}", {"sha": new, "force": force})
        except GitHubError as e:
            if e.status == 422:
                return False
            raise
        return True

    @staticmethod
    def _manifest_entry(drafts: dict[str, dict]) -> dict:
        manifest = {"drafts": {p: ({"base": d["base"], "deleted": True} if d["sha"] is None else {"base": d["base"]})
                               for p, d in sorted(drafts.items())}}
        return {"path": DRAFTS_FILE, "mode": "100644", "type": "blob",
                "content": json.dumps(manifest, indent=1, sort_keys=True) + "\n"}

    def _titles(self, paths) -> str:
        names = []
        for p in sorted(paths):
            r = self.store.get(Path(p).stem)
            names.append(r.title if r else Path(p).stem)
        return ", ".join(names[:5]) + (f" and {len(names) - 5} more" if len(names) > 5 else "")

    def _save_drafts(self) -> list[str]:
        """Commit every unsaved edit to the drafts branch, in one commit. Returns the slugs saved."""
        unsaved = self._unsaved()
        if not unsaved:
            return []
        bases = {p: self._base(p) for p in unsaved}
        for _ in range(RETRIES):
            head, tree, drafts = self._read_drafts()
            entries = []
            for path, data in unsaved.items():
                prev = drafts.get(path)
                in_tree = bool(prev and prev["sha"])
                base = prev["base"] if prev else bases[path]
                if data is None and base is None:
                    drafts.pop(path, None)               # a new recipe deleted before it was published
                elif data is None:
                    drafts[path] = {"base": base, "sha": None}
                else:
                    drafts[path] = {"base": base, "sha": blob_sha(data)}
                    entries.append({"path": path, "mode": "100644", "type": "blob", "content": data.decode("utf-8")})
                    continue
                if in_tree:
                    entries.append({"path": path, "mode": "100644", "type": "blob", "sha": None})
            entries.append(self._manifest_entry(drafts))
            commit = self._commit(tree, entries, [head] if head else [], f"Draft: {self._titles(unsaved)}")
            if self._move(self.drafts_branch, head, commit):
                break
        else:
            raise PublishError("Couldn't save the draft: GitHub kept changing underneath. Try again.")
        self._drafts = drafts
        for path, data in unsaved.items():
            if data is None:
                self._known.pop(path, None)
            else:
                self._known[path] = blob_sha(data)
        return sorted(Path(p).stem for p in unsaved)

    def _rewrite_drafts(self, remove: set[str]) -> None:
        """Drop these paths from the drafts branch, squashing its history into one parentless commit."""
        for _ in range(RETRIES):
            head, _, drafts = self._read_drafts()
            if head is None or not (remove & drafts.keys()):
                self._drafts = drafts
                return
            for p in remove:
                drafts.pop(p, None)
            entries = [{"path": p, "mode": "100644", "type": "blob", "sha": d["sha"]}
                       for p, d in sorted(drafts.items()) if d["sha"]]
            entries.append(self._manifest_entry(drafts))
            commit = self._commit(None, entries, [], f"Drafts: {len(drafts)} pending")
            # A forced update, so check first that nobody saved a draft meanwhile.
            if self._ref(self.drafts_branch) == head and self._move(self.drafts_branch, head, commit, force=True):
                self._drafts = drafts
                return
        raise PublishError("Couldn't tidy the drafts branch: it kept changing. It's tidied at the next sync.")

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
        """What Publish would send. Costs no API calls: worked out from what the last sync saw."""
        if not self._synced:
            return []
        with self._lock:
            local, unsaved = self._local(), self._unsaved()
            found: dict[str, Change] = {}
            for path in set(self._drafts) | set(unsaved):
                slug, on_main = Path(path).stem, path in self._main
                if path not in local and not on_main:
                    continue                             # a new recipe deleted again: nothing to publish
                r = self.store.get(slug) if path in local else None
                found[slug] = Change(slug, path, "deleted" if path not in local else "modified" if on_main else "new",
                                     r.title if r else slug, bool(r and r.draft), saved=path not in unsaved,
                                     conflict=self._main.get(path) != self._base(path))
            for r in self.store.all():  # on main, but still marked draft: publishing makes it public
                if r.draft and r.slug not in found:
                    found[r.slug] = Change(r.slug, self._repo_path(r.slug), "draft", r.title, True)
            order = {"new": 0, "draft": 1, "modified": 2, "deleted": 3}
            return sorted(found.values(), key=lambda c: (order[c.kind], c.title.lower()))

    def save_drafts(self) -> list[str]:
        """Commit the unsaved edits to the drafts branch. Called by the page in the background."""
        with self._lock:
            if not self._synced:
                return []
            saved = self._save_drafts()
            self.store.generation += 1
            return saved

    def sync(self) -> SyncResult:
        """Rebuild the working copy from main with the drafts on top, keeping unsaved edits.

        The first sync (a fresh start) replaces the whole working copy. Later ones keep edits made
        here: one that GitHub changed too is reported as a conflict.
        """
        with self._lock:
            main_commit, _, main = self._read_main()
            drafts_head, _, drafts = self._read_drafts()
            # A draft identical to main, or deleting what main no longer has, was published already
            # (e.g. the tidy-up after a publish failed): drop it.
            stale = {p for p, d in drafts.items() if d["sha"] == main.get(p)}
            if stale:
                try:
                    self._rewrite_drafts(stale)
                    drafts = self._drafts
                except PublishError:
                    pass                                 # harmless: they match main. Next sync tries again.
            target = dict(main)
            for p, d in drafts.items():
                if d["sha"]:
                    target[p] = d["sha"]
                else:
                    target.pop(p, None)

            local, fresh, res = self._local(), not self._synced, SyncResult()
            known, fetch = {}, []
            for path in sorted(set(target) | set(local) | set(self._known)):
                want, data, before = target.get(path), local.get(path), self._known.get(path)
                have = blob_sha(data) if data is not None else None
                if have == want:
                    if want:
                        known[path] = want
                elif fresh or have == before:            # unchanged here: take GitHub's version
                    if want is None:
                        (self.store.root / Path(path).name).unlink(missing_ok=True)
                        res.deleted.append(Path(path).stem)
                    else:
                        fetch.append((path, want))
                        known[path] = want
                        res.downloaded.append(Path(path).stem)
                else:                                    # edited here and not saved yet: keep it
                    if want != before:
                        res.conflicts.append(Path(path).stem)
                    if before:
                        known[path] = before
            from_drafts = {p: w for p, w in fetch if p in drafts and drafts[p]["sha"] == w}
            from_main = {p: w for p, w in fetch if p not in from_drafts}
            for commit, wanted in ((main_commit, from_main), (drafts_head, from_drafts)):
                if wanted:
                    for path, data in self._fetch(commit, wanted).items():
                        self._write(path, data)
            self._main, self._drafts, self._known, self._synced = main, drafts, known, True
            self.store.generation += 1
            return res

    def discard(self, slug: str) -> None:
        """Throw away this recipe's draft and unsaved edits: the working copy goes back to main."""
        path = self._repo_path(slug)
        with self._lock:
            if path in self._drafts:
                self._rewrite_drafts({path})
            sha = self._main.get(path)
            if sha:
                self._write(path, self._download(sha))
                self._known[path] = sha
            else:
                (self.store.root / Path(path).name).unlink(missing_ok=True)
                self._known.pop(path, None)
            self.store.generation += 1

    def publish(self, slugs: list[str], message: str | None = None, overwrite: list[str] | tuple = ()) -> PublishResult:
        with self._lock:
            if not self._synced:
                raise PublishError("The editor hasn't loaded the recipes from GitHub yet. Click Sync from GitHub.")
            available = {c.slug: c for c in self.changes()}
            unknown = [s for s in slugs if s not in available]
            if unknown:
                raise PublishError(f"Nothing to publish for: {', '.join(unknown)}. Reload the page and try again.")
            chosen = [available[s] for s in slugs]
            if not chosen:
                raise PublishError("Choose at least one recipe to publish.")

            # 1. Refuse anything GitHub changed since the edit started, before writing anything.
            commit, tree, main = self._read_main()
            self._main = main
            clashes = [c.title for c in chosen if c.kind != "draft" and c.slug not in overwrite
                       and main.get(c.path) != self._base(c.path)]
            if clashes:
                raise PublishError(f"Changed on GitHub since you started editing: {', '.join(clashes)}. "
                                   "Choose Overwrite to publish your version anyway, or Discard to keep GitHub's.")

            # 2. Drafts become published recipes, then every pending edit is saved as a draft, so
            #    what lands on main is exactly what's on the drafts branch.
            for c in chosen:
                r = self.store.get(c.slug) if c.kind != "deleted" else None
                if r and r.draft:
                    self.store.write_raw(r.model_copy(update={"draft": False}))
            self._save_drafts()

            # 3. One commit on main, reusing the drafts' blobs.
            missing = [c.title for c in chosen if c.path not in self._drafts]
            if missing:
                raise PublishError(f"Couldn't save {', '.join(missing)} as a draft first. Reload the page and try again.")
            entries = []
            for c in chosen:
                sha = self._drafts[c.path]["sha"]
                if sha is None and c.path not in main:
                    continue
                entries.append({"path": c.path, "mode": "100644", "type": "blob", "sha": sha})
            msg = (message or "").strip() or default_message(chosen)
            new_commit = self._commit(tree, entries, [commit], msg)
            if not self._move(self.branch, commit, new_commit):
                raise PublishError("Someone pushed to GitHub at the same moment. Click Publish again.")
            for c in chosen:
                sha = self._drafts[c.path]["sha"]
                if sha:
                    self._main[c.path] = sha
                else:
                    self._main.pop(c.path, None)

            # 4. Squash: the published recipes' drafts leave the drafts branch.
            log = [f"Committed {len(chosen)} recipe file(s) to {self.api.repo} ({self.branch}) as "
                   f"{new_commit[:7]}. The site rebuilds in a minute or two."]
            try:
                self._rewrite_drafts({c.path for c in chosen})
            except PublishError as e:
                # They're on main now either way; the leftovers match main, so the next sync drops them.
                for c in chosen:
                    self._drafts.pop(c.path, None)
                log.append(f"The drafts weren't tidied up ({e}). Nothing is lost: it's done at the next sync.")
            self.store.generation += 1
            return PublishResult(published=[c.title for c in chosen], commit=new_commit[:7], pushed=True, log=log)
