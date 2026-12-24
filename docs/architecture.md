# Architecture

Recipe Box splits into two halves that run in different places:

* **The static half** is what visitors read. These are plain HTML, CSS, JavaScript and JSON files, built ahead of time and served by a static host (GitHub Pages or Cloudflare Pages).
* **The active half** is what the admin uses to change recipes: sign-in, the editor and the Publish button. It's a Python (FastAPI) app hosted on Azure Static Web Apps, so the admin can edit from any browser. It can also run on your own computer (see [getting-started.md](getting-started.md)).

The two halves never talk to each other directly. They meet in the **Git repository**, which is the only place recipes are stored for good.

## The big picture

```mermaid
flowchart TB
    admin([admin])

    subgraph azure["ACTIVE HALF (write): Azure Static Web Apps (Free), resource group rg-#lt;name#gt;"]
        direction TB
        signin["<b>Built-in sign-in</b><br/>GitHub or Microsoft account,<br/>admin role by invitation"]
        editor["<b>Editor app</b>, a managed Python Function<br/>#lt;name#gt;.azurestaticapps.net<br/>editor, preview, drafts, Publish"]
        tmp[("<b>Temporary folder</b><br/>working copy, rebuilt at every start")]
        signin -- "x-ms-client-principal" --> editor
        editor -- "1. Save" --> tmp
    end

    subgraph github["GitHub"]
        direction TB
        drafts["<b>drafts branch</b><br/>unpublished edits; nothing builds it"]
        repo["<b>main branch</b><br/>recipes/*.yaml: the published copy<br/>recipebox/: the code for both halves"]
        pagesWf["<b>pages.yml</b><br/>test, then python -m recipebox build"]
        azureWf["<b>azure-editor.yml</b><br/>test, bundle, deploy the editor"]
        repo -- "4. push to main<br/>(recipes changed)" --> pagesWf
        repo -- "push to main<br/>(code changed)" --> azureWf
    end

    subgraph static["STATIC HALF (read)"]
        site["<b>GitHub Pages / Cloudflare Pages</b><br/>recipepicker.refol.us<br/>HTML pages, search, scaler,<br/>read-only JSON API"]
    end

    visitors([visitors])

    admin -- "HTTPS" --> signin
    tmp -- "2. a few seconds later:<br/>commit to drafts" --> drafts
    tmp -- "3. Publish = one commit<br/>through the GitHub API" --> repo
    repo -. "on start, or Sync from GitHub" .-> tmp
    drafts -. "on start" .-> tmp
    azureWf -. "deploy code<br/>(OpenID Connect, no password)" .-> editor
    pagesWf -- "5. deploy" --> site
    site -- "browse" --- visitors
    site -. "Admin login link" .-> signin
```

The Azure resources (the Static Web App, and the deploy identity's role on it) are declared in [`infra/main.bicep`](../infra/main.bicep). A script, [`infra/prime.sh`](../infra/prime.sh) or its PowerShell version [`infra/prime.ps1`](../infra/prime.ps1), sets them up with your own Azure rights, sets the editor's settings (including the GitHub token) and invites you as admin ([deploy.md](deploy.md#3-prime-azure-and-github)). After that, `azure-editor.yml` deploys the code on every push. It reads the Static Web App's deployment token from Azure at run time, so no secret is stored in GitHub.

The numbers show what happens when the admin adds a recipe:

1. **Save.** The editor writes a YAML file to its working copy, a temporary folder. A new recipe is a draft, which only a signed-in admin can see.
2. **Draft.** A few seconds later, the page asks the editor to commit its unsaved edits to the `drafts` branch on GitHub. No workflow builds that branch, so nothing is published, but the edit is now safe if the editor stops.
3. **Publish.** The editor marks the selected drafts as published and commits those files to `main` in one commit through the GitHub REST API. It then squashes the `drafts` branch into a single commit holding only what's still unpublished. An editor on your own computer has no drafts branch: it makes the same commit with `git commit` and `git push`.
4. **Build.** The push to `main` starts the Pages workflow. It runs the tests, then `python -m recipebox build`, which renders every published recipe to static files.
5. **Deploy.** The workflow uploads those files to GitHub Pages. About a minute after Publish, visitors see the change.

Recipes changed on GitHub by other means, such as a push from your computer, reach the editor when it next starts (every start rebuilds the working copy from GitHub), or when you click **Sync from GitHub**.

## The static half (what visitors use)

`python -m recipebox build` produces a folder of files:

| Output | Purpose |
| --- | --- |
| `index.html`, `recipes/<slug>/index.html`, `tags/<tag>/index.html`, A–Z index | The pages. Same Jinja2 templates as the editor app, so both look identical. |
| `static/app.js` | Search and the servings scaler, run in the visitor's browser. |
| `api/v1/*.json` | A read-only JSON API with the same paths as the live API. |
| `api/v1/search-index.json` | The search data. `app.js` ranks results the same way the server's search does. |
| `sitemap.xml`, `.nojekyll`, `_headers` | Search engines, GitHub Pages and Cloudflare settings. |

Everything a visitor can do works without a server: browsing, tags, search and scaling. The build includes **published recipes only**. Drafts are skipped even if one is committed by hand, so a draft can't leak onto the public site.

## The active half (what the admin uses)

`python -m recipebox serve` runs the FastAPI app:

* sign-in: on your computer or your own server, a password (scrypt hash) and/or Microsoft Entra ID, with a lockout after repeated failed passwords; on Azure, Static Web Apps' built-in sign-in and an `admin` role (see [authentication.md](authentication.md));
* the editor (Quill rich-text editor; the HTML is cleaned with `nh3` before it's saved);
* preview of unsaved changes, rendered with the public templates;
* drafts, visible only to a signed-in admin;
* the Publish page, which lists what changed and commits the selected recipes;
* a full REST API, with writes protected by `RECIPEBOX_API_TOKEN`.

It stores nothing permanently. The recipes folder it works on is a **working copy**, and its publish backend depends on where it runs:

| Where the editor runs | Working copy | Save does | Publish does | Picks up changes made elsewhere |
| --- | --- | --- | --- | --- |
| Your computer | `recipes/` in your git clone | Writes the file | `git commit` + `git push` (`publish.py`) | `git pull` |
| Azure Static Web Apps | A temporary folder, no git clone | Writes the file, then commits it to the `drafts` branch | One commit on `main` through the GitHub API, then squashes `drafts` (`github_publish.py`) | On every start, or **Sync from GitHub** |

On Azure, `python -m recipebox swa-bundle` packages the app as a managed Function (`swa.py`). Static Web Apps rewrites every request to that Function and passes the original URL in a header, which `swa.py` puts back so the app sees the address the browser asked for.

### Drafts on GitHub

The `drafts` branch has no history in common with `main`. It holds each drafted recipe at the same path as on `main`, plus `drafts.json`, which records the `main` version each draft started from (or that the recipe was deleted). At every start the editor downloads `main` and `drafts`, one archive each, and lays the drafts over `main`. With the recorded starting points it can tell these cases apart:

* changed only on GitHub: it takes the new version;
* changed only in the editor: it keeps the draft until you publish it;
* changed in both places: it keeps the draft and marks it as a **conflict**. Publish then refuses to overwrite `main` unless you tick **Overwrite**, or you **Discard** the draft;
* a draft that ends up the same as `main`: it's dropped.

Publish checks for conflicts before it changes anything. It updates `main` with a non-forced ref update, so a push that lands at the same moment is rejected instead of lost. Squashing rewrites the `drafts` branch with a forced update, after checking that nobody else moved it.

## Why it's split this way

### Requirements

The design started from these goals:

* **Free to run**, including on a custom domain with HTTPS.
* **Always available and fast** for visitors, with no cold starts.
* **Safe**: the public site shouldn't offer any way to change recipes.
* **No database to host, back up or migrate.**
* **One admin** can add and edit recipes, from their computer and ideally from anywhere.

### Why the public site is static

* **Cost and availability.** GitHub Pages and Cloudflare Pages serve static files from a CDN for free, with a custom domain and a managed HTTPS certificate. They don't sleep, and they have no CPU quota.
* **Security.** The public site has no login, no forms and no server code. Nothing on it can change a recipe, and none of the editor's secrets (password hash, session key, API token, GitHub token) are on that host. An attacker who only sees the public site has nothing to log in to.
* **Speed.** Every page is pre-rendered. Search and scaling run in the browser, so a visit doesn't wait on a server.

### Why Git is the database

* A recipe is one small YAML file. Git already gives history, diffs, backups (every clone is one) and review through pull requests.
* Both halves can be rebuilt from the repository at any time. The editor's disk is disposable.
* People can also edit recipes by hand or with their own tools, then commit.

The cost is that changes take about a minute to appear (the build), and Git isn't built for many people editing at once. For a personal recipe site, both are acceptable.

### Why the editor is separate, and on Static Web Apps

GitHub Pages and Cloudflare Pages can't run the Python editor: they serve files, nothing else. The editor therefore needs its own host. These options were considered:

| Option | Verdict |
| --- | --- |
| Editor on your own computer only | Free and simple, and still supported. But you can only edit at that computer. |
| Editor on an always-on Azure web app | The first hosted editor used this. Dropped because of subscription quota: see [Why Static Web Apps](deploy.md#why-static-web-apps-not-app-service). The paid tier that avoids the quota costs about US$13 a month for what is mostly a static site. |
| Self-host the editor in the homelab and expose it to the internet | Possible, but it opens a path into the home network for a rarely used tool. |
| **Public site on Pages + editor on Azure Static Web Apps Free (chosen)** | Visitors get the free, fast static site on the custom domain. The admin gets a free editor with HTTPS, at no cost. |

The editor can have its own domain, such as `edit.recipepicker.example.com` (`AZURE_CUSTOM_DOMAIN`; see [deploy.md](deploy.md#using-your-own-domain-for-the-editor)), so the `azurestaticapps.net` address doesn't show. Embedding the editor in the public site with an iframe was rejected instead:

* GitHub's sign-in page refuses to load in a frame, so signing in would leave the frame anyway.
* In a frame on another site, the sign-in cookie is a third-party cookie, which Safari and Firefox block by default.
* The editor would have to allow framing by other sites, which exposes Publish and Delete to clickjacking.

Static Web Apps sets its own constraints, which shaped the editor:

* **No lasting disk**, and idle instances stop within 15 minutes. So drafts are kept on GitHub, and the working copy is rebuilt at every start.
* **A Python Function can't set cookies there**: Static Web Apps drops every `Set-Cookie` header the Function sends. The editor's own session login can't work, so the hosted editor uses the platform's sign-in.
* **Python 3.11 and 45 seconds per request.** Save and Publish take a second or two.

The full list of limits is in [deploy.md](deploy.md#free-plan-limits).

### Linking the two halves

The halves are linked in only two places, both one-way:

* **The public site links to the editor.** If `RECIPEBOX_EDITOR_URL` is set at build time, the public footer has an **Admin login** link to the hosted editor. The priming scripts rebuild the public site when that address changes, for example on moving to a custom domain. It's an ordinary link; the public site doesn't know whether anyone is logged in.
* **The editor sends visitors back.** On Azure, anyone at the editor's address who isn't signed in as admin is redirected to the same page on the public site (`RECIPEBOX_PUBLIC_URL`). This is a redirect, not a dependency: if the setting is missing, the editor shows its own read-only copy instead.
* **The editor writes to the repository**, never to the public site. The public site only changes when the workflow rebuilds it.

Because of this, the public site keeps working if the editor is down, asleep or deleted. The editor can also be moved to another host without touching the public site.

## Shared code, two outputs

The same package produces both halves:

* `templates/` renders pages for both the live app and the static build. A flag (`static_mode`) turns off the admin parts for the build.
* `site.py` builds the page contexts and API shapes for both, so the static JSON API and the live API return the same data at the same paths. A client can point at either.
* `search.py` and `static/app.js` implement the same ranking, so search gives the same results on both.

## Security model

| Concern | How it's handled |
| --- | --- |
| Who can change recipes | On Azure, only someone signed in through Static Web Apps who holds the `admin` role, given by invitation. On your computer or server, only a logged-in admin (password and/or Entra ID with an allow-list or app role). Anywhere, a REST client with `RECIPEBOX_API_TOKEN`. |
| A forged sign-in on Azure | The app trusts the `x-ms-client-principal` header only in Static Web Apps mode (`RECIPEBOX_AUTH=swa`). Static Web Apps strips that header from incoming requests, and the Function can't be reached except through the Static Web App. The app itself checks the role on every request: the route rules in `staticwebapp.config.json` only route. |
| Cross-site requests | On Azure, the sign-in cookie is `SameSite=None`, so the app refuses any state-changing request that doesn't come from its own pages (checked with `Sec-Fetch-Site`, or `Origin` when that's missing). Locally, the session cookie is `SameSite=Lax`, which blocks cross-site form posts. |
| Password guessing | scrypt-hashed password, and a lockout per client address after repeated failures. Behind a proxy, the address comes from the right-most `X-Forwarded-For` entry (`RECIPEBOX_PROXY_HOPS`). Not used on Azure. |
| Session theft | Signed, `HttpOnly`, `SameSite=Lax` cookie; HTTPS-only when the editor's URL is `https://`. On Azure, Static Web Apps' own `HttpOnly`, `Secure` cookie. |
| The development login `admin`/`admin` | Only from localhost, and only while no other login is configured. Never in Static Web Apps mode. |
| Script injection through recipe HTML | The editor's HTML is cleaned with `nh3` on save. |
| Draft leaks | Drafts are filtered out of the public pages, API, search and the static build. On Azure, visitors who aren't admins don't see the editor's pages at all: they're redirected to the public site. The `drafts` branch isn't built by any workflow. |
| GitHub access from Azure | A fine-grained token for one repository, with *Contents: Read and write* only. |
| The write API on Azure | Off unless `RECIPEBOX_API_TOKEN` is set. |
| Azure deploys | GitHub Actions signs in with OpenID Connect; no Azure password is stored. The deploy identity is Contributor on the Static Web App only, and is trusted only for runs in the `azure-editor` GitHub environment. The deployment token is read at run time and masked in the log. |
| Secrets | Kept in the editor's `.env` (git-ignored) or, on Azure, in the Static Web App's app settings, set from `.env.azure` by the priming script. Never in the repository, and never on the static host. |

## Limitations

* **Publishing isn't instant.** The public site updates about a minute after Publish.
* **One editor at a time works best.** Two editors (for example your computer and Azure) can both publish. Edits to the same recipe in both places are caught as conflicts, not merged.
* **Cold starts.** On Azure, the first request after about 15 idle minutes starts a new instance, which takes a few seconds.
* **Unsaved edits on Azure** live only on the running instance for the few seconds until the draft is saved. The top bar shows when a draft hasn't been saved yet.
* **Client-side search.** The whole search index is downloaded once. That works well for hundreds of recipes. Many thousands would need a server-side search.

## Code layout

```
recipebox/
  __main__.py        command line: serve, build, hash-password, swa-bundle, import-text, …
  app.py             FastAPI: pages, editor, REST + static-compatible JSON
  auth.py            admin login: password (scrypt), Microsoft Entra ID (OIDC via msal), or
                     Static Web Apps sign-in (x-ms-client-principal)
  config.py          settings: .env loading and typed RECIPEBOX_* values
  build.py           static site generator (published recipes only)
  publish.py         Publish with git: drafts → published, commit + push of recipes/
  github_publish.py  drafts, Publish + Sync through the GitHub API (hosted editor)
  swa.py             the editor as an Azure Static Web Apps Function; swa-bundle
  models.py          pydantic schema
  storage.py         YAML read/write
  scaling.py         quantity parsing and scaling
  search.py          ranked search (mirrored in static/app.js)
  site.py            page contexts + API shapes shared by app and build
  render.py          Jinja environment and filters shared by app and build
  sanitize.py        allow-list cleaning of the editor's HTML (nh3)
  text.py            small text helpers: slugs, HTML to plain text
  importers/         llm.py, instagram.py
  templates/         Jinja2 (shared by live + static)
  static/            css, app.js (scaler + search), editor.js, vendor/quill (BSD-3)
recipes/             the recipes (*.yaml)
infra/               main.bicep: the Static Web App for the hosted editor;
                     prime.sh / prime.ps1: setup of Azure and GitHub (Bash / PowerShell)
tests/               pytest suite + fixtures
docs/                documentation
.github/workflows/   pages.yml (public site), azure-editor.yml (optional Azure editor)
```
