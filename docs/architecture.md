# Architecture

Recipe Box splits into two halves that run in different places:

* **The static half** is what visitors read. These are plain HTML, CSS, JavaScript and JSON files, built ahead of time and served by a static host (GitHub Pages or Cloudflare Pages).
* **The active half** is what the admin uses to change recipes: the login, the editor and the Publish button. It's a Python (FastAPI) app hosted on Azure App Service, so the admin can edit from any browser. It can also run on your own computer (see [getting-started.md](getting-started.md)).

The two halves never talk to each other directly. They meet in the **Git repository**, which is the only place recipes are stored for good.

## The big picture

```mermaid
flowchart TB
    admin([admin])

    subgraph azure["ACTIVE HALF (write): Microsoft Azure, resource group rg-#lt;name#gt;"]
        direction TB
        editor["<b>Editor app</b> on App Service F1<br/>#lt;name#gt;.azurewebsites.net<br/>login, editor, preview, drafts, Publish"]
        kv[("<b>Key Vault</b><br/>password hash, session key,<br/>API token, GitHub token")]
        disk[("<b>/home/data/recipes</b><br/>working copy, drafts as YAML")]
        kv -. "read with the app's<br/>managed identity" .-> editor
        editor -- "1. Save (draft)" --> disk
    end

    subgraph github["GitHub"]
        direction TB
        repo["<b>Repository</b><br/>recipes/*.yaml: the only permanent copy<br/>recipebox/: the code for both halves"]
        pagesWf["<b>pages.yml</b><br/>test, then python -m recipebox build"]
        azureWf["<b>azure-editor.yml</b><br/>test, then deploy the editor code"]
        infraWf["<b>azure-infra.yml</b><br/>deploy infra/main.bicep"]
        repo -- "3. push to main<br/>(recipes changed)" --> pagesWf
        repo -- "push to main<br/>(code changed)" --> azureWf
        repo -- "push to main<br/>(infra changed)" --> infraWf
    end

    subgraph static["STATIC HALF (read)"]
        site["<b>GitHub Pages / Cloudflare Pages</b><br/>recipepicker.refol.us<br/>HTML pages, search, scaler,<br/>read-only JSON API"]
    end

    visitors([visitors])

    admin -- "HTTPS: password<br/>or Entra ID" --> editor
    disk -- "2. Publish = one commit<br/>through the GitHub API" --> repo
    repo -. "Sync from GitHub<br/>(on start, or on request)" .-> disk
    azureWf -. "deploy code<br/>(OpenID Connect, no password)" .-> editor
    infraWf -. "deploy resources<br/>(OpenID Connect, no password)" .-> azure
    pagesWf -- "4. deploy" --> site
    site -- "browse" --- visitors
    site -. "Admin login link" .-> editor
```

The Azure resources (App Service plan, web app, Key Vault, role assignments) are declared in [`infra/main.bicep`](../infra/main.bicep). A script, [`infra/prime.sh`](../infra/prime.sh) or its PowerShell version [`infra/prime.ps1`](../infra/prime.ps1), sets them up once with your own Azure rights, and puts the secrets straight into Key Vault ([deploy.md](deploy.md#3-prime-azure-and-github)). The Ansible role can do the same ([ansible.md](ansible.md)). After that, GitHub Actions deploys both: `azure-infra.yml` when `infra/` changes, and `azure-editor.yml` when the code changes. Neither workflow handles a secret.

The numbers show what happens when the admin adds a recipe:

1. **Save.** The editor writes a YAML file to its working copy in `/home/data/recipes`, which survives restarts. A new recipe is a draft, which only the logged-in admin can see.
2. **Publish.** The editor marks the selected drafts as published and commits those files to the repository in one commit through the GitHub REST API, using a fine-grained token kept in Key Vault. An editor on your own computer makes the same commit with `git commit` and `git push` instead.
3. **Build.** The push to `main` starts the Pages workflow. It runs the tests, then `python -m recipebox build`, which renders every published recipe to static files.
4. **Deploy.** The workflow uploads those files to GitHub Pages. About a minute after Publish, visitors see the change.

Recipes changed on GitHub by other means, such as a push from your computer, reach the editor through **Sync from GitHub**. It runs on every start and when you click the button.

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

* login with a password (scrypt hash) and/or Microsoft Entra ID, with a lockout after repeated failed passwords;
* the editor (Quill rich-text editor; the HTML is cleaned with `nh3` before it's saved);
* preview of unsaved changes, rendered with the public templates;
* drafts, visible only to the logged-in admin;
* the Publish page, which lists what changed and commits the selected recipes;
* a full REST API, with writes protected by `RECIPEBOX_API_TOKEN`.

It stores nothing permanently. The recipes folder it works on is a **working copy**, and its publish backend depends on where it runs:

| Where the editor runs | Working copy | Publish does | Picks up changes made elsewhere |
| --- | --- | --- | --- |
| Your computer | `recipes/` in your git clone | `git commit` + `git push` (`publish.py`) | `git pull` |
| Azure App Service | `/home/data/recipes`, no git clone | One commit through the GitHub API (`github_publish.py`) | Automatically on every start, or **Sync from GitHub** |

The Azure editor tracks which GitHub version of each file it last saw in `.github-sync.json`. With that, it can tell three cases apart:

* changed only on GitHub: it downloads the new version;
* changed only in the editor: it waits for Publish;
* changed in both places: it reports a conflict and keeps the editor's copy.

Publish refuses to overwrite a recipe that changed on GitHub since the last sync. It also updates the branch with a non-forced ref update, so a push that lands at the same moment is rejected instead of lost.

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

### Why the editor is separate, and on Azure's free tier

GitHub Pages and Cloudflare Pages can't run the Python editor: they serve files, nothing else. The editor therefore needs its own host. These options were considered:

| Option | Verdict |
| --- | --- |
| Editor on your own computer only | Free and simple, and still supported. But you can only edit at that computer. |
| Everything (public site + editor) on one Azure App Service F1 app | Rejected. F1 can't use a custom domain, sleeps after about 20 idle minutes (slow first visit), and has a 60 CPU-minute daily quota that visitors would use up. |
| Everything on Azure App Service Basic (B1) | Works, but costs about US$13 a month for what is mostly a static site. |
| Self-host the editor in the homelab and expose it to the internet | Possible, but it opens a path into the home network for a rarely used tool. |
| **Public site on Pages + editor on Azure F1 (chosen)** | Visitors get the free, fast static site on the custom domain. The admin gets a free editor at `<name>.azurewebsites.net`, which has HTTPS built in. F1's limits only affect the admin, and they don't matter at that scale. |

The free tier's limits, and how the editor works within them, are listed in [deploy.md](deploy.md#free-tier-f1-limits).

### Linking the two halves

The halves are linked in only two places, both one-way:

* **The public site links to the editor.** If `RECIPEBOX_EDITOR_URL` is set at build time, the public footer has an **Admin login** link to the hosted editor. It's an ordinary link; the public site doesn't know whether anyone is logged in.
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
| Who can change recipes | Only a logged-in admin (password and/or Entra ID with an allow-list or app role), or a REST client with `RECIPEBOX_API_TOKEN`. |
| Password guessing | scrypt-hashed password, and a lockout per client address after repeated failures. Behind a proxy, the address comes from the right-most `X-Forwarded-For` entry (`RECIPEBOX_PROXY_HOPS`). |
| Session theft | Signed, `HttpOnly`, `SameSite=Lax` cookie; HTTPS-only when the editor's URL is `https://`. `SameSite=Lax` also blocks cross-site form posts. |
| The development login `admin`/`admin` | Only from localhost, only while no other login is configured, and off by default on Azure. |
| Script injection through recipe HTML | The editor's HTML is cleaned with `nh3` on save. |
| Draft leaks | Drafts are filtered out of the public pages, API, search and the static build. |
| GitHub access from Azure | A fine-grained token for one repository, with *Contents: Read and write* only. |
| Azure deploys | GitHub Actions signs in with OpenID Connect; no Azure password is stored. The code deploy identity may change only the web app. The infrastructure identity may change only the resource group, and may grant only the three roles `main.bicep` uses. Each identity is trusted only for runs in its own GitHub environment. |
| Secrets | Kept in the editor's `.env` (git-ignored) or, on Azure, in Key Vault, read by the app through its managed identity. Never in the repository, and never on the static host. |

## Limitations

* **Publishing isn't instant.** The public site updates about a minute after Publish.
* **One editor at a time works best.** Two editors (for example your computer and Azure) can both publish. Edits to the same recipe in both places are caught as conflicts, not merged.
* **Cold starts.** On Azure F1, the first editor request after about 20 idle minutes takes 10–30 seconds.
* **Client-side search.** The whole search index is downloaded once. That works well for hundreds of recipes. Many thousands would need a server-side search.

## Code layout

```
recipebox/
  app.py             FastAPI: pages, editor, REST + static-compatible JSON
  auth.py            admin login: password (scrypt) and Microsoft Entra ID (OIDC via msal)
  config.py          settings: .env loading and typed RECIPEBOX_* values
  build.py           static site generator (published recipes only)
  publish.py         Publish with git: drafts → published, commit + push of recipes/
  github_publish.py  Publish + Sync through the GitHub API (hosted editor, e.g. Azure)
  models.py          pydantic schema
  storage.py         YAML read/write
  scaling.py         quantity parsing and scaling
  search.py          ranked search (mirrored in static/app.js)
  site.py            page contexts + API shapes shared by app and build
  importers/         llm.py, instagram.py
  templates/         Jinja2 (shared by live + static)
  static/            css, app.js (scaler + search), editor.js, vendor/quill (BSD-3)
recipes/             the recipes (*.yaml)
infra/               main.bicep: the Azure resources for the hosted editor (plan, app, Key Vault);
                     prime.sh / prime.ps1: one-time setup of Azure and GitHub (Bash / PowerShell)
tests/               pytest suite + fixtures
docs/                documentation
.github/workflows/   pages.yml (public site), azure-editor.yml and azure-infra.yml (optional Azure editor)
```
