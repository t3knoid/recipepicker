# API

Recipe Box has two APIs with the same read paths: a full API served by the editor app, and a read-only copy published with the static site. A client can point at either host.

## Live API (the editor app)

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/api/v1/recipes?q=&tag=&limit=&offset=` | list / filter / search |
| GET | `/api/v1/recipes/{slug}?servings=6` or `?scale=2` | scaled ingredients + `ingredients_parsed` (numeric quantities) |
| POST | `/api/v1/recipes` | create (JSON body = recipe) |
| PUT | `/api/v1/recipes/{slug}` | update / rename slug |
| DELETE | `/api/v1/recipes/{slug}` | delete |
| GET | `/api/v1/tags`, `/api/v1/search?q=` | |

Write endpoints require `Authorization: Bearer $RECIPEBOX_API_TOKEN` when that variable is set. Interactive docs are at `/docs`.

Read endpoints return published recipes only. A recipe created with `POST` is a draft unless the body includes `"draft": false`. `PUT` keeps a recipe's draft state unless the body sets `draft`. The API saves files only: use the **Publish** page, or git, to put changes online (see [editing.md](editing.md#drafts-and-publishing)).

## Static API (published with the site)

`/api/v1/recipes.json`, `/api/v1/recipes/{slug}.json`, `/api/v1/tags.json`, `/api/v1/tags/{tag}.json`, `/api/v1/search-index.json`

The live server serves the same paths. CORS is open: GitHub Pages allows it by default, and the build writes a `_headers` file for Cloudflare.
