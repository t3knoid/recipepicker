"""FastAPI app: browse + HTML editor + REST API, all backed by YAML files.

Run:  python -m recipebox serve        (http://127.0.0.1:8000, API docs at /docs)
"""
from __future__ import annotations

import logging
import os
import secrets
import threading
import time
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from fastapi import Depends, FastAPI, Form, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from pydantic import ValidationError
from starlette.middleware.sessions import SessionMiddleware

from . import __version__
from .auth import (LOCAL_HOSTS, SWA_PROVIDERS, AuthConfig, EntraError, EntraLogin, LoginThrottle, safe_next,
                   swa_principal)
from .config import env_bool, env_int, load_env_file, working_copy_dir
from .models import RecipeIn, Source
from .publish import PublishError, make_publisher
from .render import STATIC, SiteConfig, make_env
from .scaling import scale_factor
from .search import build_index, search
from .site import (api_bundle, az_ctx, home_ctx, ingredients_to_text, jsonld, recipe_full,
                   recipe_summary, tag_ctx, text_to_ingredients)
from .storage import RecipeStore
from .text import slugify

log = logging.getLogger("recipebox")


def client_ip(request: Request) -> str:
    """The visitor's address. Behind a reverse proxy (nginx, a load balancer), set
    RECIPEBOX_PROXY_HOPS to the number of proxies: the address is then read from the right-hand
    end of X-Forwarded-For, the part the proxy itself added (so visitors can't fake it)."""
    hops = env_int("RECIPEBOX_PROXY_HOPS", 0, minimum=0)
    direct = request.client.host if request.client else "?"
    if not hops:
        return direct
    chain = [x.strip() for x in request.headers.get("x-forwarded-for", "").split(",") if x.strip()]
    if len(chain) < hops:
        return direct
    ip = chain[-hops]
    if ip.startswith("["):                     # [IPv6]:port
        return ip[1:ip.find("]")] if "]" in ip else ip
    if ip.count(":") == 1:                     # IPv4:port (some proxies add the port)
        return ip.split(":")[0]
    return ip


DESCRIPTION = """
Recipes stored as one YAML file each. Read endpoints are public; write endpoints need
`Authorization: Bearer <RECIPEBOX_API_TOKEN>` when that environment variable is set.

The static site publishes the same read data at `/api/v1/*.json`, so integrations can
target either the live API or the free static host.
"""


def create_app(recipes_dir: str | os.PathLike | None = None, config: SiteConfig | None = None,
               auth: AuthConfig | None = None, publisher=None) -> FastAPI:
    recipes_dir = recipes_dir or working_copy_dir()
    store = RecipeStore(recipes_dir)
    readonly = env_bool("RECIPEBOX_READONLY")
    cfg = config or SiteConfig(base_path="/", editable=not readonly)
    env = make_env(cfg)
    api_token = os.environ.get("RECIPEBOX_API_TOKEN")
    auth = auth or AuthConfig.from_env()
    entra = EntraLogin(auth) if auth.entra_enabled and not auth.swa else None
    throttle = LoginThrottle(auth.login_max_attempts, auth.login_lockout_minutes * 60)
    secure_cookie = env_bool("RECIPEBOX_SECURE_COOKIE") or cfg.base_url.startswith("https://")
    # Behind Static Web Apps: the public site, e.g. https://recipes.example.com. Visitors who aren't
    # signed in as admin are sent there, so the editor's address is only for editing.
    public_url = os.environ.get("RECIPEBOX_PUBLIC_URL", "").strip().rstrip("/")
    if not public_url.startswith(("https://", "http://")):
        public_url = ""

    app = FastAPI(title=f"{cfg.title} API", version=__version__, description=DESCRIPTION)
    app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
    if auth.swa:
        # Static Web Apps signs people in itself (the app can't set cookies there) with a
        # SameSite=None cookie, so a form on another site would carry the admin's sign-in:
        # refuse changes that don't come from this site's own pages.
        @app.middleware("http")
        async def same_origin_only(request: Request, call_next):
            if request.method not in ("GET", "HEAD", "OPTIONS") and not cross_site_allowed(request):
                return JSONResponse({"detail": "Cross-site request refused"}, status_code=403)
            return await call_next(request)
    else:
        # Signed cookie; SameSite=Lax keeps other sites from POSTing to the editor with it.
        app.add_middleware(SessionMiddleware, secret_key=auth.secret_key, session_cookie="recipebox_session",
                           max_age=int(auth.session_hours * 3600), same_site="lax", https_only=secure_cookie)
    # check_dir=False: the Static Web Apps bundle leaves static/ out of the Function, since the
    # platform serves /static/* itself. The mount still lets templates build /static/ URLs.
    app.mount("/static", StaticFiles(directory=STATIC, check_dir=False), name="static")
    app.state.store = store
    app.state.auth = auth
    app.state.entra = entra
    publisher = publisher or make_publisher(store)
    app.state.publisher = publisher
    drafts_on = bool(getattr(publisher, "drafts_enabled", False))  # GitHub backend: drafts branch

    def current_admin(request: Request) -> dict | None:
        if not cfg.editable:
            return None
        if auth.swa:
            user = swa_principal(request.headers.get("x-ms-client-principal"))
            if not user or auth.swa_admin_role not in user["roles"]:
                return None
            return {"name": user["name"], "method": "swa", "provider": SWA_PROVIDERS.get(user["provider"], user["provider"])}
        return request.session.get("admin")

    def visible(request: Request) -> list:
        """Drafts are only shown to a logged-in admin."""
        return store.all() if current_admin(request) else store.published()

    pending_cache: dict = {}

    def pending_count() -> int | None:
        """Number shown next to Publish. Cached briefly: it costs a couple of git calls."""
        key, now = store.generation, time.monotonic()
        if pending_cache.get("key") == key and now - pending_cache.get("at", 0) < 30:
            return pending_cache["n"]
        try:
            n = len(publisher.changes())
        except PublishError:
            n = None
        pending_cache.update(key=key, at=now, n=n)
        return n

    def page(request: Request, name: str, status: int = 200, **ctx) -> HTMLResponse:
        admin = current_admin(request)
        ctx.setdefault("pending", pending_count() if admin else None)
        unsaved = publisher.unsaved_count() if admin and drafts_on else 0
        html = env.get_template(name).render(admin=admin, can_edit=bool(admin), drafts_on=drafts_on,
                                             unsaved=unsaved, **ctx)
        return HTMLResponse(html, status_code=status)

    def require_token(authorization: str | None = Header(default=None)):
        if not api_token:
            if auth.swa:  # on the internet: without a token, writes would be open to anyone
                raise HTTPException(403, "The write API is off: set RECIPEBOX_API_TOKEN to use it")
            return
        expected = f"Bearer {api_token}"
        if not authorization or not secrets.compare_digest(authorization, expected):
            raise HTTPException(401, "Missing or invalid bearer token")

    def require_editor():
        if not cfg.editable:
            raise HTTPException(403, "Editor is disabled (RECIPEBOX_READONLY)")

    def require_admin(request: Request):
        require_editor()
        if current_admin(request):
            return
        if request.method == "GET":
            target = cfg.url("login/") + "?" + urlencode({"next": request.url.path})
            raise HTTPException(303, headers={"Location": target})
        raise HTTPException(401, "Log in to make changes")

    def to_public_site(request: Request):
        """On Static Web Apps, send visitors who aren't admins to the same page on the public site.

        The editor renders the whole site, so without this a signed-out visitor (for example after
        Log out, which returns here) would browse a copy of the public site at the editor's address.
        """
        if not (auth.swa and public_url) or current_admin(request):
            return
        if urlsplit(public_url).netloc == request.url.netloc:
            return  # misconfigured to point at the editor itself: don't loop
        path = request.url.path
        base = cfg.url()
        path = path[len(base) - 1:] if path.startswith(base) else path
        target = public_url + path + ("?" + request.url.query if request.url.query else "")
        raise HTTPException(302, headers={"Location": target})

    def login_page(request: Request, status: int = 200, error: str | None = None, next_url: str = "/"):
        next_url = safe_next(next_url, cfg.url())
        swa_logins, signed_in_as = [], None
        if auth.swa:
            swa_logins = [(SWA_PROVIDERS[p], "/.auth/login/" + p + "?" + urlencode({"post_login_redirect_uri": next_url}))
                          for p in auth.swa_providers]
            user = swa_principal(request.headers.get("x-ms-client-principal"))
            signed_in_as = user["name"] if user else None
        return page(request, "login.html", status=status, error=error, next=next_url, auth=auth,
                    secret_is_random=auth.secret_is_random, swa_logins=swa_logins, signed_in_as=signed_in_as)

    def start_session(request: Request, admin: dict) -> None:
        request.session.clear()  # new session on login (no fixation)
        request.session["admin"] = {**admin, "at": int(time.time())}

    # ------------------------------------------------------------------ login / logout
    @app.get("/login/", response_class=HTMLResponse, include_in_schema=False, dependencies=[Depends(require_editor)])
    def login_form(request: Request, next: str = "/"):
        if current_admin(request):
            return RedirectResponse(safe_next(next, cfg.url()), status_code=303)
        if auth.swa and len(auth.swa_providers) == 1 and not request.headers.get("x-ms-client-principal"):
            target = safe_next(next, cfg.url())   # one provider: straight to its sign-in
            return RedirectResponse(f"/.auth/login/{auth.swa_providers[0]}?" +
                                    urlencode({"post_login_redirect_uri": target}), status_code=303)
        return login_page(request, next_url=next)

    @app.post("/login/", include_in_schema=False, dependencies=[Depends(require_editor)])
    def login_submit(request: Request, username: str = Form(""), password: str = Form(""), next: str = Form("/")):
        if auth.swa:
            raise HTTPException(404)
        if not auth.password_enabled:
            return login_page(request, 400, "Password login isn't set up.", next)
        who = client_ip(request)
        if auth.default_password_active and who not in LOCAL_HOSTS:
            return login_page(request, 403, "The default admin password only works on this computer "
                              "(localhost). Set your own password to log in from elsewhere.", next)
        if throttle.blocked(who):
            return login_page(request, 429, f"Too many failed attempts. Try again in {auth.login_lockout_minutes:g} minute{'' if auth.login_lockout_minutes == 1 else 's'}.", next)
        user_ok = secrets.compare_digest(username.strip().lower(), auth.admin_user.lower())
        if not (auth.check_password(password) and user_ok):
            throttle.fail(who)
            return login_page(request, 401, "Wrong username or password.", next)
        throttle.reset(who)
        start_session(request, {"name": auth.admin_user, "method": "password",
                                "default_password": auth.default_password_active})
        return RedirectResponse(safe_next(next, cfg.url()), status_code=303)

    @app.post("/logout/", include_in_schema=False)
    def logout(request: Request):
        if auth.swa:
            return RedirectResponse("/.auth/logout?" + urlencode({"post_logout_redirect_uri": cfg.url()}), status_code=303)
        request.session.clear()
        return RedirectResponse(cfg.url(), status_code=303)

    @app.get("/login/entra/", include_in_schema=False, dependencies=[Depends(require_editor)])
    def entra_start(request: Request, next: str = "/"):
        if not entra:
            raise HTTPException(404)
        redirect_uri = (auth.entra_redirect_uri
                        or (cfg.base_url + "/auth/entra/callback" if cfg.base_url else None)
                        or str(request.url_for("entra_callback")))
        try:
            url, flow = entra.start(redirect_uri)
        except EntraError as e:
            return login_page(request, 500, str(e), next)
        request.session["entra_flow"] = flow
        request.session["entra_next"] = safe_next(next, cfg.url())
        return RedirectResponse(url, status_code=303)

    @app.get("/auth/entra/callback", include_in_schema=False, name="entra_callback",
             dependencies=[Depends(require_editor)])
    def entra_callback(request: Request):
        if not entra:
            raise HTTPException(404)
        flow = request.session.pop("entra_flow", None)
        next_url = request.session.pop("entra_next", cfg.url())
        try:
            admin = entra.finish(flow, dict(request.query_params))
        except EntraError as e:
            return login_page(request, 403, str(e), next_url)
        start_session(request, admin)
        return RedirectResponse(next_url, status_code=303)

    # ------------------------------------------------------------------ HTML pages
    @app.get("/", response_class=HTMLResponse, include_in_schema=False,
             dependencies=[Depends(to_public_site)])
    def home(request: Request):
        recipes = visible(request)
        return page(request, "home.html", **home_ctx(recipes, store.tags(recipes)))

    @app.get("/az/", response_class=HTMLResponse, include_in_schema=False,
             dependencies=[Depends(to_public_site)])
    def az(request: Request):
        return page(request, "list.html", **az_ctx(visible(request)))

    @app.get("/tags/", response_class=HTMLResponse, include_in_schema=False,
             dependencies=[Depends(to_public_site)])
    def tags_page(request: Request):
        return page(request, "tags.html", tags=store.tags(visible(request)))

    @app.get("/tags/{tag}/", response_class=HTMLResponse, include_in_schema=False,
             dependencies=[Depends(to_public_site)])
    def tag_page(request: Request, tag: str):
        ctx = tag_ctx(visible(request), tag)
        if not ctx:
            return page(request, "404.html", status=404)
        return page(request, "list.html", **ctx)

    @app.get("/search/", response_class=HTMLResponse, include_in_schema=False,
             dependencies=[Depends(to_public_site)])
    def search_page(request: Request, q: str = ""):
        return page(request, "search.html", q=q)

    @app.get("/recipes/{slug}/", response_class=HTMLResponse, include_in_schema=False,
             dependencies=[Depends(to_public_site)])
    def recipe_page(request: Request, slug: str):
        r = store.get(slug)
        if not r or (r.draft and not current_admin(request)):
            return page(request, "404.html", status=404)
        return page(request, "recipe.html", r=r, jsonld=jsonld(r, cfg))

    # ------------------------------------------------------------------ editor
    def form_values(r=None) -> dict:
        if not r:
            return {"yield_unit": "servings"}
        s = r.source or Source()
        return {
            **r.model_dump(), "tags": ", ".join(r.tags),
            "servings": f"{r.servings:g}" if r.servings else "",
            "ingredients_text": ingredients_to_text(r.ingredients),
            "source_name": s.name or "", "source_url": s.url or "",
            "source_author": s.author or "", "source_notes": s.notes or "",
        }

    def recipe_from_form(form, existing=None) -> RecipeIn:
        g = lambda k: (form.get(k) or "").strip()  # noqa: E731
        src = existing.source.model_dump() if existing and existing.source else {}
        src.update(name=g("source_name") or None, url=g("source_url") or None,
                   author=g("source_author") or None, notes=g("source_notes") or None)
        return RecipeIn(
            title=g("title"), slug=g("slug") or None, description=form.get("description") or "",
            servings=g("servings") or None, yield_unit=g("yield_unit") or "servings",
            prep_time=g("prep_time") or None, cook_time=g("cook_time") or None,
            total_time=g("total_time") or None, tags=g("tags"), image=g("image") or None,
            ingredients=text_to_ingredients(form.get("ingredients_text") or ""),
            instructions=form.get("instructions") or "", notes=form.get("notes") or "",
            source=Source(**src) if any(src.values()) else None,
            needs_review=bool(form.get("needs_review")),
            draft=existing.draft if existing else True,
        )

    def editor(request: Request, r=None, f=None, error=None, status=200):
        return page(request, "edit.html", status=status, r=r, f=f or form_values(r), error=error,
                    all_tags=list(store.tags()))

    @app.get("/new/", response_class=HTMLResponse, include_in_schema=False, dependencies=[Depends(require_admin)])
    def new_form(request: Request):
        return editor(request)

    @app.post("/new/", include_in_schema=False, dependencies=[Depends(require_admin)])
    async def new_submit(request: Request):
        form = await request.form()
        try:
            r = store.save(recipe_from_form(form))
        except (ValidationError, ValueError, FileExistsError) as e:
            return editor(request, f=dict(form), error=_err(e), status=400)
        return RedirectResponse(cfg.url(f"recipes/{r.slug}/"), status_code=303)

    @app.get("/recipes/{slug}/edit/", response_class=HTMLResponse, include_in_schema=False,
             dependencies=[Depends(require_admin)])
    def edit_form(request: Request, slug: str):
        r = store.get(slug)
        if not r:
            return page(request, "404.html", status=404)
        return editor(request, r)

    @app.post("/recipes/{slug}/edit/", include_in_schema=False, dependencies=[Depends(require_admin)])
    async def edit_submit(slug: str, request: Request):
        existing = store.get(slug)
        if not existing:
            raise HTTPException(404)
        form = await request.form()
        try:
            r = store.save(recipe_from_form(form, existing), slug=slug)
        except (ValidationError, ValueError, FileExistsError) as e:
            return editor(request, existing, f=dict(form), error=_err(e), status=400)
        return RedirectResponse(cfg.url(f"recipes/{r.slug}/"), status_code=303)

    def preview(request: Request, form, slug: str | None = None):
        existing = store.get(slug) if slug else None
        if slug and not existing:
            raise HTTPException(404)
        try:
            r = store.preview(recipe_from_form(form, existing), slug=slug)
        except (ValidationError, ValueError, FileExistsError) as e:
            return page(request, "preview_error.html", status=400, error=_err(e))
        return page(request, "recipe.html", r=r, jsonld=jsonld(r, cfg), preview=True)

    # The editor's Preview button posts the unsaved form here (into a separate tab).
    @app.post("/new/preview/", response_class=HTMLResponse, include_in_schema=False,
              dependencies=[Depends(require_admin)])
    async def new_preview(request: Request):
        return preview(request, await request.form())

    @app.post("/recipes/{slug}/preview/", response_class=HTMLResponse, include_in_schema=False,
              dependencies=[Depends(require_admin)])
    async def edit_preview(slug: str, request: Request):
        return preview(request, await request.form(), slug)

    @app.post("/recipes/{slug}/delete/", include_in_schema=False, dependencies=[Depends(require_admin)])
    def delete_submit(slug: str):
        store.delete(slug)
        return RedirectResponse(cfg.url(), status_code=303)

    # ------------------------------------------------------------------ drafts (GitHub backend)
    # Every page shows the unsaved-edit status; the page then posts here in the background, so the
    # commit to the drafts branch runs inside a request (a serverless host may freeze an instance
    # as soon as no request is in progress).
    @app.post("/drafts/save/", include_in_schema=False, dependencies=[Depends(require_admin)])
    async def drafts_save():
        if not drafts_on:
            raise HTTPException(404)
        try:
            saved = await run_in_threadpool(publisher.save_drafts)
        except PublishError as e:
            return JSONResponse({"error": str(e)}, status_code=502)
        return {"saved": saved, "unsaved": publisher.unsaved_count()}

    @app.post("/recipes/{slug}/discard/", include_in_schema=False, dependencies=[Depends(require_admin)])
    async def discard_submit(slug: str, request: Request):
        if not drafts_on:
            raise HTTPException(404)
        try:
            await run_in_threadpool(publisher.discard, slugify(slug))
        except PublishError as e:
            return publish_page(request, 400, error=str(e))
        return RedirectResponse(cfg.url("publish/"), status_code=303)

    # ------------------------------------------------------------------ publish (git or GitHub API)
    def publish_page(request: Request, status: int = 200, result=None, error: str | None = None, sync=None):
        info = publisher.info()
        changes, err = [], error
        if info.ok:
            try:
                changes = publisher.changes()
            except PublishError as e:
                err = err or str(e)
        pending_cache.update(key=store.generation, at=time.monotonic(), n=len(changes) if info.ok else None)
        return page(request, "publish.html", status=status, info=info, changes=changes, result=result,
                    error=err or (None if info.ok else info.error), pending=len(changes), sync=sync,
                    never_synced=info.can_sync and not getattr(publisher, "synced", True))

    @app.get("/publish/", response_class=HTMLResponse, include_in_schema=False,
             dependencies=[Depends(require_admin)])
    def publish_form(request: Request):
        return publish_page(request)

    @app.post("/publish/", response_class=HTMLResponse, include_in_schema=False,
              dependencies=[Depends(require_admin)])
    async def publish_submit(request: Request):
        form = await request.form()
        slugs = [str(s) for s in form.getlist("slug")]
        extra = {"overwrite": [str(s) for s in form.getlist("overwrite")]} if drafts_on else {}
        try:
            result = await run_in_threadpool(publisher.publish, slugs, str(form.get("message") or ""), **extra)
        except PublishError as e:
            return publish_page(request, 400, error=str(e))
        return publish_page(request, 200 if result.pushed else 502, result=result)

    @app.post("/publish/sync/", response_class=HTMLResponse, include_in_schema=False,
              dependencies=[Depends(require_admin)])
    async def publish_sync(request: Request):
        try:
            result = await run_in_threadpool(publisher.sync)
        except PublishError as e:
            return publish_page(request, 400, error=str(e))
        return publish_page(request, sync=result)

    # ------------------------------------------------------------------ static-compatible JSON
    # Same paths the static site publishes, so clients can switch hosts freely.
    def bundle():
        recipes = store.published()
        return api_bundle(recipes, store.tags(recipes), cfg)

    @app.get("/api/v1/recipes.json", tags=["static-compatible"])
    def s_recipes():
        return bundle()["api/v1/recipes.json"]

    @app.get("/api/v1/tags.json", tags=["static-compatible"])
    def s_tags():
        return bundle()["api/v1/tags.json"]

    @app.get("/api/v1/search-index.json", tags=["static-compatible"])
    def s_index():
        return build_index(store.published())

    @app.get("/api/v1/recipes/{slug}.json", tags=["static-compatible"])
    def s_recipe(slug: str):
        r = store.get(slug)
        if not r or r.draft:
            raise HTTPException(404, "Recipe not found")
        return recipe_full(r)

    @app.get("/api/v1/tags/{tag}.json", tags=["static-compatible"])
    def s_tag(tag: str):
        data = bundle().get(f"api/v1/tags/{slugify(tag)}.json")
        if not data:
            raise HTTPException(404, "Tag not found")
        return data

    # ------------------------------------------------------------------ REST API
    @app.get("/api/v1/recipes", tags=["recipes"])
    def list_recipes(q: str | None = None, tag: str | None = None,
                     limit: int = Query(100, ge=1, le=1000), offset: int = Query(0, ge=0)):
        recipes = store.published()
        if tag:
            ts = slugify(tag)
            recipes = [r for r in recipes if ts in {slugify(t) for t in r.tags}]
        if q:
            order = [h["slug"] for h in search(build_index(recipes), q, limit=10_000)]
            by = {r.slug: r for r in recipes}
            recipes = [by[s] for s in order]
        return {"count": len(recipes), "limit": limit, "offset": offset,
                "recipes": [recipe_summary(r, cfg) for r in recipes[offset:offset + limit]]}

    @app.get("/api/v1/recipes/{slug}", tags=["recipes"])
    def get_recipe(slug: str, servings: float | None = Query(None, gt=0, description="Scale to this many servings"),
                   scale: float | None = Query(None, gt=0, description="Multiply quantities by this factor")):
        r = store.get(slug)
        if not r or r.draft:
            raise HTTPException(404, "Recipe not found")
        if servings and not r.servings and not scale:
            raise HTTPException(422, "Recipe has no base servings; use ?scale= instead")
        return recipe_full(r, scale_factor(r.servings, servings, scale))

    @app.post("/api/v1/recipes", status_code=201, tags=["recipes"], dependencies=[Depends(require_token)])
    def create_recipe(data: RecipeIn):
        if "draft" not in data.model_fields_set:
            data = data.model_copy(update={"draft": True})  # new recipes wait for Publish
        try:
            r = store.save(data)
        except FileExistsError as e:
            raise HTTPException(409, f"Slug already exists: {e}")
        return recipe_full(r)

    @app.put("/api/v1/recipes/{slug}", tags=["recipes"], dependencies=[Depends(require_token)])
    def update_recipe(slug: str, data: RecipeIn):
        existing = store.get(slug)
        if not existing:
            raise HTTPException(404, "Recipe not found")
        if "draft" not in data.model_fields_set:
            data = data.model_copy(update={"draft": existing.draft})
        try:
            r = store.save(data, slug=slug)
        except FileExistsError as e:
            raise HTTPException(409, f"Slug already exists: {e}")
        return recipe_full(r)

    @app.delete("/api/v1/recipes/{slug}", status_code=204, tags=["recipes"], dependencies=[Depends(require_token)])
    def delete_recipe(slug: str):
        if not store.delete(slug):
            raise HTTPException(404, "Recipe not found")

    @app.get("/api/v1/tags", tags=["tags"])
    def list_tags():
        return {"tags": [{"name": t, "slug": slugify(t), "count": n} for t, n in store.tags(store.published()).items()]}

    @app.get("/api/v1/search", tags=["search"])
    def api_search(q: str, limit: int = Query(25, ge=1, le=200)):
        return {"q": q, "results": search(build_index(store.published()), q, limit)}

    @app.exception_handler(404)
    async def not_found(request: Request, exc):
        if request.url.path.startswith("/api/"):
            return JSONResponse({"detail": getattr(exc, "detail", "Not found")}, status_code=404)
        return page(request, "404.html", status=404)

    @app.exception_handler(401)
    async def unauthorized(request: Request, exc):
        if request.url.path.startswith("/api/"):
            return JSONResponse({"detail": getattr(exc, "detail", "Unauthorized")}, status_code=401,
                                headers=getattr(exc, "headers", None))
        # e.g. the session expired while editing: the form is still there with Back.
        referer = request.headers.get("referer", "")
        back = referer.split(str(request.base_url).rstrip("/"), 1)[-1] if referer else "/"
        return login_page(request, 401, "Your session has expired. Log in, then go back and save again.", back)

    return app


def cross_site_allowed(request: Request) -> bool:
    """True if a state-changing request comes from this site's own pages (or isn't a browser's).

    Browsers send Sec-Fetch-Site; older ones at least Origin on a POST. Calls with an API token
    are fine: another site can't send the token."""
    if request.url.path.startswith("/api/") and request.headers.get("authorization", "").lower().startswith("bearer "):
        return True
    site = request.headers.get("sec-fetch-site")
    if site:
        return site in ("same-origin", "none")
    origin = request.headers.get("origin")
    if origin:
        return urlsplit(origin).netloc == request.url.netloc
    return False


def _err(e: Exception) -> str:
    if isinstance(e, ValidationError):
        return "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors())
    if isinstance(e, FileExistsError):
        return f"A recipe with the slug '{e}' already exists — pick another slug."
    return str(e)


def app_from_env(background_sync: bool = True) -> FastAPI:  # for `uvicorn recipebox.app:app_from_env --factory`
    load_env_file()  # again here: `serve --reload` runs the app in a fresh process
    app = create_app(Path(working_copy_dir()))
    pub = app.state.publisher
    if background_sync and hasattr(pub, "sync") and getattr(pub, "synced", None) is not None:
        # GitHub backend on your own server (`serve` with RECIPEBOX_GITHUB_REPO): build the working
        # copy from GitHub (main, with the drafts on top) at every start, in the background so the
        # first page load isn't held up. On Static Web Apps, swa.editor_app() syncs before the first
        # request instead (background_sync=False): a fresh instance would show an empty site.
        def startup_sync():
            try:
                r = pub.sync()
                log.info("Synced from GitHub: %d downloaded, %d deleted, %d conflicts",
                         len(r.downloaded), len(r.deleted), len(r.conflicts))
            except PublishError as e:
                log.warning("Sync from GitHub failed: %s (use Publish → Sync from GitHub)", e)
        threading.Thread(target=startup_sync, name="recipebox-sync", daemon=True).start()
    return app
