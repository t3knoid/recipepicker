# Editing and publishing recipes

## Who can edit?

The published site is static and read-only: GitHub Pages can't run a login or an editor. You
can edit recipes in two ways:

* **On your computer** (the default): run `python -m recipebox serve`, log in, edit, and click
  **Publish**. This pushes with your own git sign-in.
* **From anywhere**: run the editor on Azure App Service's free tier. The public site's footer
  then gets an **Admin login** link to it, and **Publish** commits straight to GitHub. See
  [deploy.md](deploy.md#editor-on-azure-app-service).

Either way, only you (the admin) can change recipes. Visitors only read them. How to log in:
[authentication.md](authentication.md).

## Using the editor

* Click **Admin login** at the bottom of any page and log in.
* **+ New recipe** in the top bar starts a recipe.
* To change a recipe, click **Edit** on its page or **edit** on any recipe card.
* **Preview** in the editor shows the unsaved recipe in another tab, rendered exactly as it will
  be published. Nothing is written until you click **Save**.

You can also edit the YAML files by hand. The app picks up changes immediately. See
[recipe-format.md](recipe-format.md).

## Drafts and publishing

Saving and publishing are separate steps:

* **Save** writes the recipe to the editor's recipes folder (`recipes/` on your computer).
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
* Publishing needs `git` and a recipes folder inside a clone that has a remote. The
  [Azure editor](deploy.md#editor-on-azure-app-service) doesn't use git: it commits through
  the GitHub API instead.
* Drafts never reach the public site, even if you commit one by hand: the build skips them.

## On the Azure editor

Publishing works the same way, with two additions on the Publish page:

* **Sync from GitHub** downloads recipes that changed on GitHub, for example ones you pushed
  from your computer. The editor also syncs on every start.
* A recipe changed both in the editor and on GitHub is a **conflict**. Sync keeps the editor's
  copy, and Publish refuses to overwrite the GitHub version until you've synced. Nothing is lost
  silently.

How this works: [architecture.md](architecture.md#the-active-half-what-the-admin-uses).
