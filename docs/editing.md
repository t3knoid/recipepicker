# Editing and publishing recipes

## Who can edit?

The published site is static and read-only: GitHub Pages can't run a login or an editor. You can edit recipes in two ways:

* **On your computer** (the default): run `python -m recipebox serve`, log in, edit, and click **Publish**. This pushes with your own git sign-in.
* **From anywhere**: run the editor on Azure Static Web Apps' free plan. The public site's footer then gets an **Admin login** link to it. Saves are kept as drafts on GitHub, and **Publish** commits straight to `main`. See [deploy.md](deploy.md#editor-on-azure-static-web-apps).

Either way, only an admin can change recipes. Visitors only read them. How to sign in: [authentication.md](authentication.md).

## Using the editor

* Click **Admin login** at the bottom of any page and log in.
* **+ New recipe** in the top bar starts a recipe.
* To change a recipe, click **Edit** on its page or **edit** on any recipe card.
* **Preview** in the editor shows the unsaved recipe in another tab, rendered exactly as it will be published. Nothing is written until you click **Save**.

You can also edit the YAML files by hand. The app picks up changes immediately. See [recipe-format.md](recipe-format.md).

## Drafts and publishing

Saving and publishing are separate steps:

* **Save** writes the recipe to the editor's recipes folder (`recipes/` on your computer).
  * A **new** recipe is saved as a draft (`draft: true` in its file). Drafts show a **draft** badge and are visible only to you when you're logged in. They are left out of the public pages, the JSON API, search and the static build.
  * Saving changes to a recipe that's **already published** keeps it published. The public site keeps showing the old version until you publish the changes.
* **Publish** (in the top bar, with the number of waiting changes) lists new recipes, drafts, changed recipes and deleted recipes. Check the ones you want and click **Publish selected**. The app then:
  1. marks the selected drafts as published,
  2. commits only those recipe files, using your message or one it writes, such as "Add Chicken Adobo",
  3. pushes to GitHub.

  GitHub Pages, or a Cloudflare Pages project connected to the repo, then rebuilds the site.

A few details:
* Only files in `recipes/` are committed. Anything else you have staged in git stays out of the commit.
* If the push fails, the commit stays on your computer, and the Publish page offers to push it again. Pushes usually fail because the repo on GitHub has newer changes (run `git pull --rebase`) or because git isn't signed in to GitHub (run `git push` once in a terminal).
* The Publish page warns you if you aren't on the `main` branch, since the Pages workflow only builds `main`.
* Publishing needs `git` and a recipes folder inside a clone that has a remote. The [hosted editor](deploy.md#editor-on-azure-static-web-apps) doesn't use git: it commits through the GitHub API instead.
* Drafts never reach the public site, even if you commit one by hand: the build skips them.

## On the hosted editor

The hosted editor has no lasting disk: Azure stops it when it's idle, and every start rebuilds its recipes from GitHub. So it keeps your saved edits on GitHub as **drafts**, on a branch called `drafts`. No workflow builds that branch, so drafts never change the public site.

### Save, draft, publish

1. **Save** writes the recipe to the editor straight away, as on your computer.
2. A few seconds later, the editor commits your saved edits to the `drafts` branch. The status next to **Publish** in the top bar shows where your edits are:

   | Status | Meaning |
   | --- | --- |
   | **Unsaved: only on this server** | Saved in the editor, but not yet on GitHub. It will be in a moment. |
   | **Saving draft…** | Committing to the `drafts` branch. |
   | **Draft saved** | On GitHub. Safe even if the editor stops. |
   | **Draft not saved** | The commit failed. Hover over it for the reason, then click **Retry**. |

   If you leave the page before the draft is saved, the browser sends the save anyway. It warns you before leaving only while a save is running or has failed.
3. **Publish** lists every recipe with a draft or unsaved edits. Check the ones you want and click **Publish selected**. The editor marks the selected drafts as published, commits those recipes to `main` in one commit, and the public site rebuilds. It then **squashes** the `drafts` branch: the published recipes leave it, and what's still unpublished stays, as a single commit. The step-by-step history of your drafts isn't kept; the commit on `main` is the record.

On the Publish page, a recipe that isn't on GitHub yet has an **unsaved** badge. Publishing it works anyway: Publish saves pending edits first.

### Discarding a draft

**Discard**, next to a recipe on the Publish page, throws away its draft and unsaved edits. The recipe goes back to the version on `main`; a recipe that was never published is removed. It asks first, and can't be undone.

### Changes from elsewhere, and conflicts

* **Sync from GitHub** downloads recipes that changed on `main`, for example ones you pushed from your computer. The editor also does this every time it starts.
* A recipe changed both in the editor and on `main` since you started editing it is a **conflict**. The editor keeps your draft and shows a **conflict** badge on the Publish page. Publish won't overwrite GitHub's version unless you tick **Overwrite GitHub's version** for that recipe. To take GitHub's version instead, click **Discard**. Nothing is lost silently.
* If a draft ends up identical to the recipe on `main`, for example because the same change was pushed from your computer, the editor drops it.

How this works: [architecture.md](architecture.md#drafts-on-github).
