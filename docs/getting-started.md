# Getting started

You can use this code for your own recipe site. It costs nothing to run: you edit recipes on your own computer, and GitHub Pages hosts the finished site. You need a free GitHub account and Python 3.10 or later.

This page gets the editor running on your computer. To put the site online, continue with [deploy.md](deploy.md).

## 1. Make your own copy

On GitHub, click **Fork** at the top of this repository. This creates a copy under your account, for example `github.com/<you>/recipepicker`. A fork lets you pull in improvements later (see [Get updates](#get-updates)). Then clone your copy:

```bash
git clone https://github.com/<you>/recipepicker.git
cd recipepicker
```

The code is MIT-licensed. Keep the `LICENSE` file in your copy.

## 2. Remove the existing recipes

The YAML files in `recipes/` are the original owner's recipes. Delete them so you start with an empty box:

```bash
git rm -q recipes/*.yaml
git commit -m "Start with an empty recipe box"
```

## 3. Install

```bash
python -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
```

## 4. Configure your settings

Settings go in a file called `.env` in the project folder. Create it from the example:

```bash
cp .env.example .env               # Windows: copy .env.example .env
```

`.env` holds secrets. Git ignores it so it never gets committed. Don't share it.

**Set these three.** One command sets all of them:

```bash
python -m recipebox hash-password --save
```

It asks for your admin password, then writes the password's hash, plus a new secret key and API token if you don't have them yet, into `.env`. Running it again later changes only the password. Your existing secret key and API token stay as they are.

| Setting | What it's for |
| --- | --- |
| `RECIPEBOX_ADMIN_PASSWORD_HASH` | Your admin password (at least 12 characters), stored as a hash rather than the password itself. Without it, the only login is `admin` / `admin`, and only on this computer. |
| `RECIPEBOX_SECRET_KEY` | Signs your login cookie. Without it, a new random key is made each time the server starts, so every restart logs you out. |
| `RECIPEBOX_API_TOKEN` | Protects the REST API's write endpoints. Without it, anything that can reach the server can add, change or delete recipes through the API, without logging in. Programs that use the API send it as `Authorization: Bearer <token>`. |

To create a secret key or API token yourself, for example to replace one, run:

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

This prints a random 43-character value. Paste it into `.env` in single quotes, then restart `serve`. Use a different value for the secret key and the API token, so that if one leaks, the other stays safe. Replacing the secret key logs you out. Replacing the API token makes the old token stop working.

**Also worth setting:**

| Setting | Example | Why |
| --- | --- | --- |
| `RECIPEBOX_TITLE` | `Mia's Kitchen` | Your site's name, instead of "Recipe Picker". This sets it in the editor; set it on GitHub too for the published site (see [deploy.md](deploy.md#github-secrets-and-variables)). |
| `RECIPEBOX_ADMIN_USER` | `mia` | Your login name, instead of `admin`. |
| `RECIPEBOX_MIN_PASSWORD_LENGTH` | `16` | Require longer passwords. Set it before you run `hash-password`. |
| `RECIPEBOX_SESSION_HOURS` | `24` | How long you stay logged in without activity (default 8). |

A finished `.env` looks like this:

```bash
RECIPEBOX_ADMIN_PASSWORD_HASH='scrypt$32768$8$1$...'    # written by hash-password --save
RECIPEBOX_SECRET_KEY='...'                              # written by hash-password --save
RECIPEBOX_API_TOKEN='...'                               # written by hash-password --save
RECIPEBOX_TITLE=Mia's Kitchen
RECIPEBOX_ADMIN_USER=mia
```

Keep the single quotes around values that contain `$`. Restart `serve` after you change `.env`.

To sign in with a Microsoft work account, see [Signing in with Microsoft Entra ID](authentication.md#signing-in-with-microsoft-entra-id). Every other setting is described in [`.env.example`](../.env.example) and in [configuration.md](configuration.md).

Leave `RECIPEBOX_BASE_URL` out of your local `.env`. The publish workflow sets it for the public site. If it starts with `https://`, the editor's login cookie becomes HTTPS-only, and your browser may refuse it on `http://127.0.0.1`.

## 5. Add recipes

```bash
python -m recipebox serve
```

Open <http://127.0.0.1:8000>, click **Admin login** at the bottom of the page, then **+ New recipe**. Each recipe you save becomes a file such as `recipes/chicken-adobo.yaml`. A new recipe is a **draft**: only you can see it until you publish it. You can also write these files by hand (see [recipe-format.md](recipe-format.md)).

How the editor, drafts and Publish work: [editing.md](editing.md). Putting the site online: [deploy.md](deploy.md).

## Quick start (for developers)

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt

# 1. Settings: create .env, then set your admin password (at least 12 characters).
#    This writes RECIPEBOX_ADMIN_PASSWORD_HASH, RECIPEBOX_SECRET_KEY and RECIPEBOX_API_TOKEN into .env.
cp .env.example .env              # Windows: copy .env.example .env
python -m recipebox hash-password --save

# 2. Browse at http://127.0.0.1:8000, then click "Admin login" at the bottom to edit
python -m recipebox serve

# 3. Preview the static build
python -m recipebox build --out site && python -m http.server -d site 8080

# 4. Run the tests
python -m pytest -q
```

## Get updates

When this repository gets fixes or features, open your fork on GitHub and click **Sync fork**. Then run `git pull` on your computer. Your recipes are in their own files, so updates don't touch them.
