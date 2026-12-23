"""Publish recipes: mark drafts as published, commit the recipe files and send them to GitHub.

Two backends, picked by make_publisher():
  * GitPublisher (this file): runs `git` in your local clone. Used when the editor runs on your
    computer. Only files inside the recipes folder are committed; other staged changes are left alone.
  * GitHubPublisher (github_publish.py): commits through the GitHub REST API, and keeps unpublished
    drafts on a drafts branch. Used by the hosted editor, which has no clone. Turned on by
    RECIPEBOX_GITHUB_REPO + RECIPEBOX_GITHUB_TOKEN.

Either way the commit lands on GitHub, which triggers the Pages workflow (or a Git-connected
Cloudflare Pages project) to rebuild the public site.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import threading
from dataclasses import dataclass, field
from pathlib import Path

from .storage import RecipeStore

GIT_TIMEOUT = 120


class PublishError(Exception):
    pass


@dataclass
class Change:
    slug: str
    path: str            # relative to the repository root, forward slashes
    kind: str            # new | modified | deleted | draft (committed, but still marked draft)
    title: str
    draft: bool = False
    saved: bool = True       # GitHub backend: False while the edit is only on this server
    conflict: bool = False   # GitHub backend: the recipe changed on GitHub since the edit started


@dataclass
class RepoInfo:
    ok: bool
    error: str | None = None
    branch: str | None = None
    upstream: str | None = None
    remote: str | None = None
    unpushed: int = 0
    kind: str = "git"            # git | github
    can_sync: bool = False       # offers "Sync from GitHub" (github backend)


@dataclass
class PublishResult:
    published: list[str] = field(default_factory=list)
    commit: str | None = None
    pushed: bool = False
    log: list[str] = field(default_factory=list)


@dataclass
class SyncResult:
    downloaded: list[str] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)


class GitPublisher:
    def __init__(self, store: RecipeStore):
        self.store = store
        self._lock = threading.Lock()

    # ---------------------------------------------------------------- git plumbing
    def _git(self, *args: str, check: bool = True, cwd: Path | None = None) -> subprocess.CompletedProcess:
        """Run git. Pass cwd=<repo root> for commands that take root-relative paths."""
        if not shutil.which("git"):
            raise PublishError("git isn't installed (or isn't on PATH).")
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_LITERAL_PATHSPECS": "1", "LC_ALL": "C"}
        try:
            p = subprocess.run(["git", "-C", str(cwd or self.store.root), *args], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", env=env, timeout=GIT_TIMEOUT)
        except subprocess.TimeoutExpired as e:
            raise PublishError(f"git {args[0]} took too long and was stopped.") from e
        if check and p.returncode != 0:
            raise PublishError((p.stderr or p.stdout).strip() or f"git {args[0]} failed")
        return p

    def _root(self) -> Path:
        return Path(self._git("rev-parse", "--show-toplevel").stdout.strip())

    def _rel(self, root: Path, slug: str) -> str:
        return self.store.path(slug).resolve().relative_to(root.resolve()).as_posix()

    def info(self) -> RepoInfo:
        try:
            self._root()
        except PublishError as e:
            msg = str(e)
            if "not a git repository" in msg.lower():
                msg = f"The recipes folder ({self.store.root}) isn't inside a git repository."
            return RepoInfo(ok=False, error=msg)
        branch = self._git("branch", "--show-current").stdout.strip() or None
        up = self._git("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}", check=False)
        upstream = up.stdout.strip() if up.returncode == 0 else None
        remotes = self._git("remote").stdout.split()
        remote = upstream.split("/", 1)[0] if upstream else ("origin" if "origin" in remotes else None)
        unpushed = 0
        if upstream:
            unpushed = int(self._git("rev-list", "--count", "@{u}..HEAD").stdout.strip() or 0)
        if not branch:
            return RepoInfo(ok=False, error="git is in 'detached HEAD' state; check out a branch first.")
        if not remote:
            return RepoInfo(ok=False, error="This repository has no remote to push to (add one called origin).",
                            branch=branch)
        return RepoInfo(ok=True, branch=branch, upstream=upstream, remote=remote, unpushed=unpushed)

    # ---------------------------------------------------------------- what would be published
    def changes(self) -> list[Change]:
        root = self._root()
        rel_dir = self.store.root.resolve().relative_to(root.resolve()).as_posix()
        out = self._git("status", "--porcelain=v1", "-z", "--untracked-files=all", "--", rel_dir, cwd=root).stdout
        entries = out.split("\0")
        found: dict[str, Change] = {}
        i = 0
        while i < len(entries):
            entry = entries[i]
            i += 1
            if len(entry) < 4:
                continue
            xy, path = entry[:2], entry[3:]
            if "R" in xy or "C" in xy:
                i += 1  # skip the original path of a rename/copy
            prefix = "" if rel_dir == "." else rel_dir + "/"
            if not (path.endswith(".yaml") and path.startswith(prefix)) or "/" in path[len(prefix):]:
                continue  # only recipe files directly in the recipes folder
            slug = Path(path).stem
            kind = "new" if xy in ("??", "A ", "AM") else "deleted" if "D" in xy else "modified"
            r = self.store.get(slug) if kind != "deleted" else None
            found[slug] = Change(slug, path, kind, r.title if r else slug, bool(r and r.draft))
        for r in self.store.all():  # drafts already committed still need publishing
            if r.draft and r.slug not in found:
                found[r.slug] = Change(r.slug, self._rel(root, r.slug), "draft", r.title, True)
        order = {"new": 0, "draft": 1, "modified": 2, "deleted": 3}
        return sorted(found.values(), key=lambda c: (order[c.kind], c.title.lower()))

    # ---------------------------------------------------------------- publish
    def publish(self, slugs: list[str], message: str | None = None) -> PublishResult:
        with self._lock:
            info = self.info()
            if not info.ok:
                raise PublishError(info.error)
            root = self._root()
            available = {c.slug: c for c in self.changes()}
            unknown = [s for s in slugs if s not in available]
            if unknown:
                raise PublishError(f"Nothing to publish for: {', '.join(unknown)}. Reload the page and try again.")
            chosen = [available[s] for s in slugs]
            if not chosen and not info.unpushed:
                raise PublishError("Choose at least one recipe to publish.")

            res = PublishResult()
            for c in chosen:  # drafts become published recipes
                r = self.store.get(c.slug)
                if r and r.draft:
                    self.store.write_raw(r.model_copy(update={"draft": False}))
            if chosen:
                paths = [c.path for c in chosen]
                self._git("add", "-A", "--", *paths, cwd=root)
                msg = (message or "").strip() or default_message(chosen)
                self._git("commit", "-q", "-m", msg, "--", *paths, cwd=root)
                res.commit = self._git("rev-parse", "--short", "HEAD").stdout.strip()
                res.published = [c.title for c in chosen]
                res.log.append(f"Committed {len(chosen)} recipe file(s) as {res.commit}.")

            push = (["push"] if info.upstream else ["push", "-u", info.remote, "HEAD"])
            p = self._git(*push, check=False)
            if p.returncode != 0:
                err = (p.stderr or p.stdout).strip()
                hint = ""
                if "rejected" in err or "fetch first" in err or "non-fast-forward" in err:
                    hint = (" The repository on GitHub has changes you don't have yet. Run "
                            "`git pull --rebase` in a terminal, then click Publish again.")
                elif "Authentication" in err or "could not read Username" in err or "403" in err:
                    hint = " git couldn't sign in to GitHub. Run `git push` once in a terminal to sign in."
                res.log.append("Push failed: " + err + hint)
                return res
            res.pushed = True
            res.log.append(f"Pushed {info.branch} to {info.remote}. The site rebuilds in a minute or two.")
            return res


    def sync(self) -> SyncResult:
        raise PublishError("Use `git pull` in a terminal to get changes from GitHub.")


Publisher = GitPublisher  # backwards-compatible name


def make_publisher(store: RecipeStore):
    """GitHub API backend when RECIPEBOX_GITHUB_REPO is set, otherwise local git."""
    if os.environ.get("RECIPEBOX_GITHUB_REPO"):
        from .github_publish import GitHubPublisher
        return GitHubPublisher.from_env(store)
    return GitPublisher(store)


def default_message(chosen: list[Change]) -> str:
    def verb(c: Change) -> str:
        return {"new": "Add", "draft": "Add", "modified": "Update", "deleted": "Remove"}[c.kind]
    if len(chosen) == 1:
        return f"{verb(chosen[0])} {chosen[0].title}"
    titles = ", ".join(c.title for c in chosen[:5]) + (f" and {len(chosen) - 5} more" if len(chosen) > 5 else "")
    return f"Publish {len(chosen)} recipes: {titles}"
