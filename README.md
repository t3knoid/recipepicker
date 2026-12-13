# Recipe Box

A recipe site with no database. Each recipe is one YAML file in `recipes/`. You add and edit
recipes in a local FastAPI app with a rich-text (HTML) editor. A build step turns the YAML files
into a static site, including a read-only JSON API, that runs for free on **GitHub Pages** or
**Cloudflare Pages**.

``` bash
recipes/*.yaml ──► python -m recipebox serve   (editor + full REST API, on your machine)
             └───► python -m recipebox build   (static HTML + JSON API ─► Pages)
```

Features: HTML editor · YAML storage · A–Z index and tag pages · tags · serving scaler ·
original-source tracking · simple ranked search (works on the static host too) · REST API +
static JSON API · Instagram/LLM importer scaffold.

## Host your own Recipe Box

You can use this code for your own recipe site. It costs nothing to run: you edit recipes
on your own computer, and GitHub Pages hosts the finished site. You need a free GitHub account
and Python 3.10 or later.

### 1. Make your own copy

On GitHub, click **Fork** at the top of this repository. This creates a copy under your account,
for example `github.com/<you>/recipepicker`. A fork lets you pull in improvements later
(step 7). Then clone your copy:

```bash
git clone https://github.com/<you>/recipepicker.git
cd recipepicker
```

The code is MIT-licensed. Keep the `LICENSE` file in your copy.

### 2. Remove the existing recipes

The YAML files in `recipes/` are the original owner's recipes. Delete them so you start with an
empty box:

```bash
git rm -q recipes/*.yaml
git commit -m "Start with an empty recipe box"
```

### 3. Install and set up your login

```bash
python -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
cp .env.example .env                       # Windows: copy .env.example .env
python -m recipebox hash-password --save   # choose your admin password
```

Settings live in `.env`; see [Configuration](#configuration). `hash-password --save` asks for a
password of at least 12 characters (change the minimum with
`RECIPEBOX_MIN_PASSWORD_LENGTH`). It then writes the password's hash, and a random
`RECIPEBOX_SECRET_KEY` if you don't have one, into `.env`. `.env` holds secrets, and git
ignores it so it doesn't get committed.

Until you set a password, you can log in as `admin` with the password `admin`, but only from
the same computer. To sign in with a Microsoft work account instead, see
[Admin login](#admin-login).

### 4. Name your site

The default name is "Recipe Picker". To use your own name on your computer, set
`RECIPEBOX_TITLE` in `.env`, for example `RECIPEBOX_TITLE=Mia's Kitchen`. For the published
site, see step 6.

### 5. Add recipes

```bash
python -m recipebox serve
```

Open <http://127.0.0.1:8000>, click **Admin login** at the bottom of the page, then
**+ New recipe**. Each recipe you save becomes a file such as `recipes/chicken-adobo.yaml`. A new
recipe is a **draft**: only you can see it until you publish it (step 6). You can also write
these files by hand (see [Recipe file format](#recipe-file-format)).

### 6. Publish on GitHub Pages

1. In your fork on GitHub, open the **Actions** tab. If you see a message about workflows,
   click **I understand my workflows, go ahead and enable them**. GitHub turns Actions off in
   new forks.
2. Go to **Settings → Pages** and set **Source** to **GitHub Actions**.
3. Optional: to set the site name, go to **Settings → Secrets and variables → Actions →
   Variables** and add a variable called `RECIPEBOX_TITLE`.
4. In the editor, click **Publish** in the top bar, check the recipes you want to publish, and
   click **Publish selected**. This commits the recipe files and pushes them to GitHub for you.
   It uses your normal git sign-in, so run `git push` once in a terminal first if you've never
   pushed from this computer.

Each push to `main` runs the tests, builds the site and publishes it, which takes about a
minute. Your site will be at `https://<you>.github.io/recipepicker/`. Progress shows in the
**Actions** tab. To use your own domain, add it under **Settings → Pages → Custom domain**. The
next build picks it up.

To host on Cloudflare Pages instead, see [Hosting for free](#hosting-for-free).

From then on, adding a recipe works like this: run `serve`, add or edit recipes, then click
**Publish**. See [Drafts and publishing](#drafts-and-publishing).

### 7. Get updates

When this repository gets fixes or features, open your fork on GitHub and click **Sync fork**.
Then run `git pull` on your computer. Your recipes are in their own files, so updates don't touch
them.

### Who can edit?

The published site is read-only: it has no login and no editor. Only people who can push to your
GitHub repository can change recipes. Keep the editor on your own computer. If you run it on a
server, recipes are saved on that server's disk and are not pushed to GitHub. See the notes under
[Hosting for free](#hosting-for-free).

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt

# 1. Browse at http://127.0.0.1:8000, then click "Admin login" at the bottom to edit.
#    Default login on this computer: admin / admin
python -m recipebox serve

# 2. Set your own admin password (recommended; at least 12 characters). Saved to .env.
python -m recipebox hash-password --save

# 3. Preview the static build
python -m recipebox build --out site && python -m http.server -d site 8080
```

Once you're logged in, click **Edit** on a recipe page or **edit** on any recipe card. Click
**Preview** in the editor to see the unsaved recipe in another tab, rendered exactly as it will
be published. Nothing is written until you click **Save**.

## Drafts and publishing

Saving and publishing are separate steps:

* **Save** writes the recipe to `recipes/` on your computer.
  * A **new** recipe is saved as a draft (`draft: true` in its file). Drafts show a **draft**
    badge and are visible only to you when you're logged in. They are left out of the public
    pages, the JSON API, search and the static build.
  * Saving changes to a recipe that's **already published** keeps it published. The public site
    keeps showing the old version until you publish the changes.
* **Publish** (in the top bar, with the number of waiting changes) lists new recipes, drafts,
  changed recipes and deleted recipes. Check the ones you want and click **Publish selected**.
  The app then:
  1. marks the selected drafts as published,
  2. commits only those recipe files, using your message or one it writes, such as
     "Add Chicken Adobo",
  3. pushes to GitHub.

  GitHub Pages, or a Cloudflare Pages project connected to the repo, then rebuilds the site.

A few details:
* Only files in `recipes/` are committed. Anything else you have staged in git stays out of
  the commit.
* If the push fails, the commit stays on your computer, and the Publish page offers to push it
  again. Pushes usually fail because the repo on GitHub has newer changes (run
  `git pull --rebase`) or because git isn't signed in to GitHub (run `git push` once in a
  terminal).
* The Publish page warns you if you aren't on the `main` branch, since the Pages workflow only
  builds `main`.
* Publishing needs `git` and a recipes folder inside a clone that has a remote.
* Drafts never reach the public site, even if you commit one by hand: the build skips them.

## Admin login

Anyone can browse recipes. Adding, editing, previewing and deleting need an admin login.
There are two ways to log in, and you can turn on either or both. The login page shows the
ones that are set up.

**Default login.** If neither a password nor Entra ID is set up, you can log in as `admin` with
the password `admin`. This works only from the computer the app runs on (localhost), and a
banner reminds you to change it. Setting `RECIPEBOX_ADMIN_PASSWORD_HASH` or Entra ID turns the
default off. If you put the app behind a reverse proxy on the same machine, set a password
first: some proxies make every visitor look like localhost.

Set these in `.env` (see [Configuration](#configuration)):

| Variable | Default | Purpose |
|---|---|---|
| `RECIPEBOX_SECRET_KEY` | random per run | Signs the session cookie. Use a long random value and keep it the same; if it's unset, every restart logs you out. `hash-password --save` creates one. |
| `RECIPEBOX_ADMIN_PASSWORD_HASH` | none | Turns on password login. Create it with `python -m recipebox hash-password --save`. |
| `RECIPEBOX_ADMIN_USER` | `admin` | Username for password login. |
| `RECIPEBOX_MIN_PASSWORD_LENGTH` | `12` | Shortest password `hash-password` accepts. |
| `RECIPEBOX_SESSION_HOURS` | `8` | Log out after this many hours without activity. |
| `RECIPEBOX_LOGIN_MAX_ATTEMPTS` | `5` | Wrong passwords allowed from one address… |
| `RECIPEBOX_LOGIN_LOCKOUT_MINUTES` | `15` | …within this many minutes, before that address has to wait this long. |
| `RECIPEBOX_SECURE_COOKIE` | off | Send the cookie over HTTPS only. On automatically when `RECIPEBOX_BASE_URL` starts with `https://`. |

Only the password hash is stored, never the password.

### Signing in with Microsoft Entra ID

1. Install the extra package: `pip install -r requirements-entra.txt`.
2. In the Azure portal, open **Microsoft Entra ID → App registrations → New registration**.
   * Supported account types: **Accounts in this organizational directory only**.
   * Redirect URI: platform **Web**, `http://localhost:8000/auth/entra/callback`. Add your public
     URL as well if you host the editor, for example `https://recipes.example.com/auth/entra/callback`.
3. Under **Certificates & secrets**, create a client secret and copy its **Value**.
4. Decide who counts as an admin. Do one or both of these:
   * List the accounts in `RECIPEBOX_ENTRA_ADMINS`.
   * Under **App roles**, create a role with the value `Recipes.Admin`. Then, in **Enterprise
     applications → your app → Users and groups**, assign it to people or groups.
5. Set these variables and restart `serve`:

| Variable | Value |
|---|---|
| `RECIPEBOX_ENTRA_TENANT_ID` | **Directory (tenant) ID** from the app's Overview page |
| `RECIPEBOX_ENTRA_CLIENT_ID` | **Application (client) ID** |
| `RECIPEBOX_ENTRA_CLIENT_SECRET` | The secret value from step 3 |
| `RECIPEBOX_ENTRA_ADMINS` | Comma-separated emails, UPNs or object IDs, for example `me@contoso.com` |
| `RECIPEBOX_ENTRA_ADMIN_ROLE` | Optional. App role that grants access (default `Recipes.Admin`). |
| `RECIPEBOX_ENTRA_REDIRECT_URI` | Optional. Set it when the app runs behind a reverse proxy, so the callback URL matches what you registered. |

Signing in to Microsoft is not enough by itself: the account must also be in
`RECIPEBOX_ENTRA_ADMINS` or have the app role. Accounts from other tenants are refused.

The login only protects the editor pages. The REST write API keeps using
`RECIPEBOX_API_TOKEN`, and the static site has no login or editor at all.

## Recipe file format

```yaml
title: Chicken Adobo
slug: chicken-adobo
servings: 4                 # optional; enables "scale to N servings"
yield_unit: servings        # or cookies, loaves, cups… (omitted when "servings")
prep_time: 10 min
cook_time: 45 min
tags: [Filipino, Chicken]
source:                     # all optional
  name: Lola
  url: https://…
  author: …
  notes: halved the vinegar
ingredients:
- items:
  - 2 lbs chicken thighs
  - 1/2 cup soy sauce
- name: Aromatics           # sub-list
  items:
  - 6 cloves garlic, smashed
instructions: <ol><li>Marinate…</li><li>Simmer…</li></ol>   # HTML from the editor
notes: <p>Better the next day.</p>
draft: true                 # only while unpublished; omitted once published
created: '2026-12-13T12:40:17+00:00'
updated: '2026-12-13T12:40:17+00:00'
```

You can edit the files by hand as well. The app picks up changes immediately.

**Scaling.** Each ingredient line can start with a quantity: `2`, `1.5`, `1/2`, `1 1/2`, `½`,
`1½` or `2-3`. That number scales. The rest of the line stays as written.
* A recipe with `servings` gets a −/+ servings control.
* A recipe without it gets ½× / 1× / 2× / 3× buttons.
* The scaled amount is kept in the URL (`?servings=6`), so you can share it.

## API

### Live API (FastAPI: `serve` or any Python host)

| Method | Path | Notes |
|---|---|---|
| GET | `/api/v1/recipes?q=&tag=&limit=&offset=` | list / filter / search |
| GET | `/api/v1/recipes/{slug}?servings=6` or `?scale=2` | scaled ingredients + `ingredients_parsed` (numeric quantities) |
| POST | `/api/v1/recipes` | create (JSON body = recipe) |
| PUT | `/api/v1/recipes/{slug}` | update / rename slug |
| DELETE | `/api/v1/recipes/{slug}` | delete |
| GET | `/api/v1/tags`, `/api/v1/search?q=` | |

Write endpoints require `Authorization: Bearer $RECIPEBOX_API_TOKEN` when that variable is
set. Interactive docs are at `/docs`.

Read endpoints return published recipes only. A recipe created with `POST` is a draft unless
the body includes `"draft": false`. `PUT` keeps a recipe's draft state unless the body sets
`draft`. The API saves files only: use the **Publish** page, or git, to put changes online.

### Static API (published with the site, works on Pages)

`/api/v1/recipes.json`, `/api/v1/recipes/{slug}.json`, `/api/v1/tags.json`,
`/api/v1/tags/{tag}.json`, `/api/v1/search-index.json`

The live server serves the same paths. A third-party client can therefore point at either host.
CORS is open: GitHub Pages allows it by default, and the build writes a `_headers` file for
Cloudflare.

## Hosting for free

**GitHub Pages.** Push this repo, then go to *Settings → Pages → Source: GitHub Actions*.
`.github/workflows/pages.yml` runs the tests, builds the site and deploys it on every change to
`recipes/`. Project sites (`user.github.io/repo/`) get the right base path automatically. Set
the repository variable `RECIPEBOX_TITLE` to change the site name.

**Cloudflare Pages.** Connect the repo with these settings:
* Build command: `pip install -r requirements.txt && python -m recipebox build --out site --base-url https://<project>.pages.dev`
* Output directory: `site`
* Environment variables: `PYTHON_VERSION=3.12`, and optionally `RECIPEBOX_TITLE` for the site name

**Workflow:** run `serve` locally, add and edit recipes, then click **Publish**. Running
`git commit` and `git push` yourself works too. Either host rebuilds within a minute or two of
the push.

> If you run the FastAPI app somewhere public, put it behind HTTPS, set a strong
> `RECIPEBOX_SECRET_KEY`, and set `RECIPEBOX_API_TOKEN` to protect the write API. To turn the
> editor off completely, set `RECIPEBOX_READONLY=1`.

For every setting, see [Configuration](#configuration).

## Configuration

All settings are environment variables that start with `RECIPEBOX_`. The easiest way to set
them is a `.env` file in the folder you run `python -m recipebox` from:

```bash
cp .env.example .env    # Windows: copy .env.example .env
```

[`.env.example`](.env.example) lists every setting with its default and a short explanation.

How `.env` is read:
* An empty value (`RECIPEBOX_TITLE=`) or a missing line means "use the default".
* Values are taken literally. To include `$` or `#`, wrap the value in single quotes, for
  example `RECIPEBOX_ADMIN_PASSWORD_HASH='scrypt$32768$...'`. `hash-password --save` does
  this for you.
* Real environment variables take priority over `.env`. CI and hosting services, such as the
  Pages workflow and Cloudflare, keep using their own settings.
* To use a different file, set `RECIPEBOX_ENV_FILE=/path/to/file`.
* Restart `serve` after changing `.env`.
* An invalid value, such as `RECIPEBOX_SESSION_HOURS=forever`, stops the command with a message
  naming the setting.

`.env` holds secrets, such as your password hash and secret key. It's in `.gitignore`; don't
commit it. `.env.example` is committed and should contain no secrets.

## Instagram import (future)

The scaffold lives in `recipebox/importers/`:

* `instagram.list_saved_posts()` reads `saved_collections.json` from Instagram's
  *Download your information* export. No scraping or login is needed:
  `python -m recipebox list-instagram saved_collections.json --collection Recipes`
* `llm.recipe_from_text()` turns a caption into a structured recipe. It works with any
  OpenAI-compatible endpoint: llama.cpp, Ollama, or Cloudflare Workers AI. It works today on a
  pasted caption:
  ```bash
  export RECIPEBOX_LLM_BASE_URL=http://localhost:8080/v1  RECIPEBOX_LLM_MODEL=local
  python -m recipebox import-text caption.txt --source-url https://www.instagram.com/p/… --source-name "@chef"
  ```
* Still to do: fetching captions automatically (`instagram.fetch_caption`). The module's
  docstring lists the options.

## Layout

```
recipebox/
  app.py          FastAPI: pages, editor, REST + static-compatible JSON
  auth.py         admin login: password (scrypt) and Microsoft Entra ID (OIDC via msal)
  config.py       settings: .env loading and typed RECIPEBOX_* values
  build.py        static site generator (published recipes only)
  publish.py      Publish button: drafts → published, git commit + push of recipes/
  models.py       pydantic schema        storage.py   YAML read/write
  scaling.py      quantity parse/scale   search.py    ranked search (mirrored in static/app.js)
  site.py         page contexts + API shapes shared by app and build
  importers/      llm.py, instagram.py
  templates/      Jinja2 (shared by live + static)
  static/         css, app.js (scaler + search), editor.js, vendor/quill (BSD-3)
recipes/          your recipes (*.yaml)
tests/            pytest suite + fixtures
```
