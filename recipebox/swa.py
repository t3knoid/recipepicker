"""Running the editor on Azure Static Web Apps (Free), as a managed Azure Function.

How a request gets to the app:
  * staticwebapp.config.json rewrites every route except /static/* to the one Function, at
    /api/editor. Static Web Apps serves /static/* itself.
  * The Function hands the request to the FastAPI app through azure.functions.AsgiMiddleware.
    The original URL arrives in the x-ms-original-url header; restore_original_url() puts its
    path, query and host back, so the app sees the address the browser asked for. Direct /api/...
    calls (the REST API) carry the header too.
  * Sign-in is Static Web Apps' own (RECIPEBOX_AUTH=swa): a Python Function can't set cookies there.

`python -m recipebox swa-bundle` builds what gets deployed:

  dist/site/   static content: /static/*, staticwebapp.config.json, and an index.html that
               Static Web Apps requires but never serves (the rewrite takes "/" first)
  dist/api/    the Function app: host.json, editor/ (the Function), the recipebox package and
               python_packages/ (Linux wheels for the Function's Python: Static Web Apps doesn't
               install requirements.txt for a prebuilt Function)
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit

log = logging.getLogger("recipebox")

PYTHON = "3.11"                # the newest Python Static Web Apps' managed Functions run
FUNCTION = "editor"            # the Function's folder, and its URL: /api/editor
PKG = Path(__file__).resolve().parent
NOT_IN_FUNCTION = {"uvicorn"}  # the Functions host serves HTTP itself


# ---------------------------------------------------------------- inside the Function
def restore_original_url(app):
    """ASGI wrapper: route by the URL the browser asked for, not the rewritten /api/editor."""
    async def asgi(scope, receive, send):
        if scope["type"] == "http":
            headers = scope.get("headers") or []
            original = next((v.decode("latin-1") for k, v in headers if k.lower() == b"x-ms-original-url"), None)
            if original:
                u = urlsplit(original)
                raw_path = u.path or "/"
                scheme = u.scheme or "https"
                port = u.port or (443 if scheme == "https" else 80)
                headers = [(k, v) for k, v in headers if k.lower() != b"host"] + [(b"host", u.netloc.encode("latin-1"))]
                scope = {**scope, "path": unquote(raw_path), "raw_path": raw_path.encode("latin-1"),
                         "query_string": u.query.encode("latin-1"), "root_path": "", "scheme": scheme,
                         "server": (u.hostname or "", port), "headers": headers}
        await app(scope, receive, send)
    return asgi


_asgi = None


def editor_app():
    """The app, built once per instance. Loads the recipes from GitHub before the first request:
    a fresh instance has an empty working copy, and a background load would show an empty site."""
    global _asgi
    if _asgi is None:
        os.environ.setdefault("RECIPEBOX_AUTH", "swa")
        from .app import app_from_env
        from .publish import PublishError
        app = app_from_env(background_sync=False)
        pub = app.state.publisher
        if getattr(pub, "drafts_enabled", False):   # the GitHub backend: the working copy starts empty
            try:
                pub.sync()
            except PublishError as e:
                log.warning("Loading recipes from GitHub failed: %s (use Publish → Sync from GitHub)", e)
        _asgi = restore_original_url(app)
    return _asgi


async def main(req, context):  # the Function's entry point (editor/__init__.py)
    import azure.functions as func
    return await func.AsgiMiddleware(editor_app()).handle_async(req, context)


# ---------------------------------------------------------------- building the bundle
FUNCTION_INIT = '''"""Azure Function: every request goes to the Recipe Box editor (see recipebox/swa.py)."""
import sys
from pathlib import Path

# Static Web Apps doesn't install requirements.txt for a prebuilt Function, so the packages ship in
# python_packages/. Appended, so modules the Functions host provides (azure.functions) win.
_API = Path(__file__).resolve().parent.parent
for _p in (str(_API), str(_API / "python_packages")):
    if _p not in sys.path:
        sys.path.append(_p)

from recipebox.swa import main  # noqa: E402,F401
'''


def function_json() -> dict:
    return {"scriptFile": "__init__.py", "bindings": [
        {"authLevel": "anonymous", "type": "httpTrigger", "direction": "in", "name": "req",
         "methods": ["get", "head", "post", "put", "patch", "delete", "options"], "route": "{*path}"},
        {"type": "http", "direction": "out", "name": "$return"}]}


def host_json() -> dict:
    return {"version": "2.0",
            "extensionBundle": {"id": "Microsoft.Azure.Functions.ExtensionBundle", "version": "[4.*, 5.0.0)"},
            "extensions": {"http": {"routePrefix": "api"}},
            "logging": {"logLevel": {"default": "Warning", "Function": "Information"}}}


PLACEHOLDER_INDEX = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Recipe Box editor</title></head>
<body><p>The editor didn't start. Reload the page in a minute.</p></body></html>
"""


def static_web_app_config(providers: list[str]) -> dict:
    """Routes: /static/* served as files, everything else rewritten to the Function. Sign-in
    providers that aren't offered are switched off. Access itself is checked by the app."""
    from .auth import SWA_PROVIDERS
    routes = [{"route": "/static/*", "headers": {"cache-control": "public, max-age=3600"}}]
    routes += [{"route": f"/.auth/login/{p}", "statusCode": 404} for p in SWA_PROVIDERS if p not in providers]
    routes += [{"route": "/api/*"},                       # already the Function: don't rewrite
               {"route": "/*", "rewrite": f"/api/{FUNCTION}"}]
    return {"routes": routes, "platform": {"apiRuntime": f"python:{PYTHON}"},
            "globalHeaders": {"X-Content-Type-Options": "nosniff", "Referrer-Policy": "same-origin"}}


def function_requirements(requirements: Path) -> list[str]:
    """requirements.txt minus what the Function doesn't need."""
    out = []
    for line in requirements.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        name = line.split("[", 1)[0].split(">", 1)[0].split("=", 1)[0].split("<", 1)[0].strip().lower()
        if line and not line.startswith("-") and name not in NOT_IN_FUNCTION:
            out.append(line)
    return out


def bundle(out: str | Path, requirements: str | Path = "requirements.txt", providers: list[str] | None = None,
           install: bool = True) -> dict:
    """Build dist/site and dist/api. install=False skips the packages (for tests)."""
    from .auth import AuthConfig
    out = Path(out)
    providers = providers or AuthConfig.from_env().swa_providers
    site, api = out / "site", out / "api"
    for d in (site, api):
        if d.exists():
            shutil.rmtree(d)
    shutil.copytree(PKG / "static", site / "static")
    # Static Web Apps refuses a deploy without index.html. The "/*" rewrite sends "/" to the
    # Function, so this page is never served; it's only there to satisfy the check.
    (site / "index.html").write_text(PLACEHOLDER_INDEX, encoding="utf-8")
    (site / "staticwebapp.config.json").write_text(json.dumps(static_web_app_config(providers), indent=2) + "\n",
                                                   encoding="utf-8")

    shutil.copytree(PKG, api / "recipebox", ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "static"))
    (api / "host.json").write_text(json.dumps(host_json(), indent=2) + "\n", encoding="utf-8")
    (api / FUNCTION).mkdir()
    (api / FUNCTION / "function.json").write_text(json.dumps(function_json(), indent=2) + "\n", encoding="utf-8")
    (api / FUNCTION / "__init__.py").write_text(FUNCTION_INIT, encoding="utf-8", newline="\n")
    reqs = function_requirements(Path(requirements))
    (api / "requirements.txt").write_text("azure-functions\n" + "".join(r + "\n" for r in reqs), encoding="utf-8")
    if install:
        subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check",
                        "--target", str(api / "python_packages"), "--platform", "manylinux2014_x86_64",
                        "--python-version", PYTHON, "--implementation", "cp", "--only-binary=:all:", *reqs],
                       check=True)
    return {"site": str(site), "api": str(api), "requirements": reqs, "providers": providers}
