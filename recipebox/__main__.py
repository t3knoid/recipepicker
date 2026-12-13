"""Command line: python -m recipebox <command> --help"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def main(argv=None):
    p = argparse.ArgumentParser(prog="recipebox", description="YAML recipe site tools")
    p.add_argument("--recipes", default="recipes", help="folder of recipe YAML files (default: recipes)")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("serve", help="run the editor + API locally")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8000)
    s.add_argument("--reload", action="store_true")

    b = sub.add_parser("build", help="render the static site")
    b.add_argument("--out", default="site")
    b.add_argument("--base-path", default=None, help="URL prefix, e.g. /recipes/ for a GitHub project page")
    b.add_argument("--base-url", default=None, help="absolute site URL for sitemap and API links")
    b.add_argument("--title", default=None)

    sub.add_parser("hash-password", help="make RECIPEBOX_ADMIN_PASSWORD_HASH for the admin login")

    t = sub.add_parser("import-text", help="(experimental) recipe text/caption -> YAML via an LLM")
    t.add_argument("file", type=Path)
    t.add_argument("--source-url")
    t.add_argument("--source-name")

    g = sub.add_parser("list-instagram", help="(future) list saved posts from an Instagram data export")
    g.add_argument("export_json", type=Path)
    g.add_argument("--collection")

    a = p.parse_args(argv)

    if a.cmd == "serve":
        import os

        import uvicorn
        os.environ["RECIPEBOX_RECIPES"] = a.recipes
        uvicorn.run("recipebox.app:app_from_env", factory=True, host=a.host, port=a.port, reload=a.reload)

    elif a.cmd == "build":
        from .build import build
        from .render import SiteConfig
        cfg = SiteConfig(title=a.title, base_path=a.base_path, static_mode=True, base_url=a.base_url)
        print(json.dumps(build(a.recipes, a.out, cfg)))

    elif a.cmd == "hash-password":
        import getpass
        import secrets

        from .auth import hash_password
        pw = getpass.getpass("New admin password: ")
        if len(pw) < 12:
            sys.exit("Use at least 12 characters.")
        if getpass.getpass("Again: ") != pw:
            sys.exit("Passwords don't match.")
        print("\nSet these environment variables for `serve` (keep them out of git):\n")
        print(f"RECIPEBOX_ADMIN_PASSWORD_HASH={hash_password(pw)}")
        print(f"RECIPEBOX_SECRET_KEY={secrets.token_urlsafe(32)}   # any long random value; reuse it")

    elif a.cmd == "import-text":
        from .importers.llm import recipe_from_text
        from .models import Source
        from .storage import RecipeStore
        src = Source(url=a.source_url, name=a.source_name, imported_from="text")
        r = RecipeStore(a.recipes).save(recipe_from_text(a.file.read_text(encoding="utf-8"), src))
        print(f"Saved {a.recipes}/{r.slug}.yaml (marked needs_review)")

    elif a.cmd == "list-instagram":
        from .importers.instagram import list_saved_posts
        for post in list_saved_posts(a.export_json, a.collection):
            print(f"{post.collection}\t{post.author or ''}\t{post.url}")


if __name__ == "__main__":
    sys.exit(main())
