# Recipe Box

A recipe site with no database. Each recipe is one YAML file in `recipes/`. An admin adds and edits recipes in a FastAPI app with a rich-text editor, and a build step turns the files into a fast static site, with a read-only JSON API, hosted for free on **GitHub Pages** or **Cloudflare Pages**.

Live example: [recipepicker.refol.us](https://recipepicker.refol.us)

```
recipes/*.yaml ──► python -m recipebox serve   editor + admin login + full REST API
                                               (your computer, or Azure Static Web Apps)
             └───► python -m recipebox build   static HTML + JSON API ──► GitHub Pages
```

The site is split in two: a **static public site** that visitors read, and an **editor** that only the admin uses. Git connects them: Publish commits recipes to the repository, and GitHub Actions rebuilds the public site. [architecture.md](docs/architecture.md) explains how this works and why.

## Features

* Rich-text (HTML) editor with live preview
* Drafts: new recipes and edits stay private until you publish them
* One-click **Publish**: commits to GitHub, and the site rebuilds itself
* A–Z index and tag pages
* Servings scaler
* Original-source tracking
* Ranked search that works on the static site too
* Admin login with a password and/or Microsoft Entra ID, or Static Web Apps sign-in when hosted
* REST API, and a static JSON API on the public site
* Optional hosted editor on Azure Static Web Apps' free plan, to edit from anywhere, with drafts kept on GitHub
* Experimental importer for text and Instagram posts

## Quick start

Needs Python 3.10 or later.

```bash
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
cp .env.example .env                                   # Windows: copy .env.example .env
python -m recipebox hash-password --save               # set your admin password
python -m recipebox serve                              # http://127.0.0.1:8000 → "Admin login"
```

To run your own copy of the site, start with [Getting started](docs/getting-started.md).

## Documentation

| Document | Contents |
| --- | --- |
| [Getting started](docs/getting-started.md) | Fork, install, configure and run the editor on your computer |
| [Architecture](docs/architecture.md) | How the static site and the editor are split and hosted, and why |
| [Deployment](docs/deploy.md) | Public site on GitHub Pages or Cloudflare Pages; the editor on Azure Static Web Apps; GitHub variables |
| [Editing and publishing](docs/editing.md) | The editor, previews, drafts and the Publish button, on your computer and hosted |
| [Admin login](docs/authentication.md) | Password login, the default login, Microsoft Entra ID, hosted sign-in |
| [Configuration](docs/configuration.md) | The `.env` file and every `RECIPEBOX_*` setting |
| [Recipe file format](docs/recipe-format.md) | The YAML fields, and how ingredient scaling works |
| [API](docs/api.md) | The live REST API and the static JSON API |
| [Importing recipes](docs/importing.md) | Experimental import from text and Instagram |

## License

MIT. See [LICENSE](LICENSE).
