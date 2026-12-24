"""Command line: python -m recipebox <command> --help"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .config import (ConfigError, env_file_path, load_env_file, min_password_length, set_env_values,
                     working_copy_dir)


def main(argv=None):
    try:
        return _main(argv)
    except ConfigError as e:
        sys.exit(f"Configuration error: {e}")


def _main(argv=None):
    load_env_file()  # .env in the current folder; real environment variables take priority
    p = argparse.ArgumentParser(prog="recipebox", description="YAML recipe site tools")
    p.add_argument("--recipes", default=None,
                   help="folder of recipe YAML files (default: $RECIPEBOX_RECIPES or recipes; "
                        "serve with $RECIPEBOX_GITHUB_REPO set: a temporary folder)")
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

    h = sub.add_parser("hash-password", help="make RECIPEBOX_ADMIN_PASSWORD_HASH for the admin login")
    h.add_argument("--save", action="store_true",
                   help="write the hash (plus a secret key and API token, if missing) to the .env file")

    w = sub.add_parser("swa-bundle", help="build the editor for Azure Static Web Apps (dist/site + dist/api)")
    w.add_argument("--out", type=Path, default=Path("dist"))
    w.add_argument("--requirements", type=Path, default=Path("requirements.txt"))
    w.add_argument("--no-install", action="store_true", help="skip installing the Linux packages")

    t = sub.add_parser("import-text", help="(experimental) recipe text/caption -> YAML via an LLM")
    t.add_argument("file", type=Path)
    t.add_argument("--source-url")
    t.add_argument("--source-name")

    g = sub.add_parser("list-instagram", help="(future) list saved posts from an Instagram data export")
    g.add_argument("export_json", type=Path)
    g.add_argument("--collection")

    a = p.parse_args(argv)
    a.explicit_recipes = a.recipes
    a.recipes = a.recipes or os.environ.get("RECIPEBOX_RECIPES") or "recipes"

    if a.cmd == "serve":
        import uvicorn

        from .auth import AuthConfig
        AuthConfig.from_env()  # report bad settings here, not as a uvicorn startup traceback
        os.environ["RECIPEBOX_RECIPES"] = a.explicit_recipes or working_copy_dir()
        uvicorn.run("recipebox.app:app_from_env", factory=True, host=a.host, port=a.port, reload=a.reload)

    elif a.cmd == "build":
        from .build import build
        from .render import SiteConfig
        cfg = SiteConfig(title=a.title, base_path=a.base_path, static_mode=True, base_url=a.base_url)
        print(json.dumps(build(a.recipes, a.out, cfg)))

    elif a.cmd == "swa-bundle":
        from .swa import bundle
        print(json.dumps(bundle(a.out, a.requirements, install=not a.no_install)))

    elif a.cmd == "hash-password":
        import getpass
        import secrets

        from .auth import hash_password
        minimum = min_password_length()
        pw = getpass.getpass(f"New admin password (at least {minimum} characters): ")
        if len(pw) < minimum:
            sys.exit(f"Use at least {minimum} characters (RECIPEBOX_MIN_PASSWORD_LENGTH).")
        if getpass.getpass("Again: ") != pw:
            sys.exit("Passwords don't match.")
        values = {"RECIPEBOX_ADMIN_PASSWORD_HASH": hash_password(pw)}
        for key in ("RECIPEBOX_SECRET_KEY", "RECIPEBOX_API_TOKEN"):  # create, but never replace
            if not os.environ.get(key):
                values[key] = secrets.token_urlsafe(32)
        if a.save:
            path = set_env_values(values)
            print(f"Saved {', '.join(values)} to {path}. Restart `serve` to use it.")
        else:
            print(f"\nAdd these lines to {env_file_path()} (or run again with --save). Keep that file out of git:\n")
            for k, v in values.items():
                print(f"{k}='{v}'")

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
