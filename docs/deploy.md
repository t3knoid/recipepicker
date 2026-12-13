# Deployment

Recipe Box is deployed in two parts. For the reasons behind the split, see
[architecture.md](architecture.md).

| Part | What it is | Where | Required? |
|---|---|---|---|
| **Public site** | Static pages + read-only JSON API | [GitHub Pages](#public-site-on-github-pages) or [Cloudflare Pages](#public-site-on-cloudflare-pages) | Yes |
| **Editor** | Admin login, editor, Publish | Your computer ([getting-started.md](getting-started.md)), or [Azure App Service](#editor-on-azure-app-service) to edit from anywhere | Yes, either one |

## Public site on GitHub Pages

1. In your fork on GitHub, open the **Actions** tab. If you see a message about workflows,
   click **I understand my workflows, go ahead and enable them**. GitHub turns Actions off in
   new forks.
2. Go to **Settings → Pages** and set **Source** to **GitHub Actions**.
3. Optional: set your site's name as a GitHub variable. See
   [GitHub secrets and variables](#github-secrets-and-variables) below.
4. In the editor, click **Publish** in the top bar, check the recipes you want to publish, and
   click **Publish selected**. This commits the recipe files and pushes them to GitHub for you.
   It uses your normal git sign-in, so run `git push` once in a terminal first if you've never
   pushed from this computer.

`.github/workflows/pages.yml` does the rest. Each push to `main` runs the tests, builds the site
and publishes it, which takes about a minute. Your site will be at
`https://<you>.github.io/recipepicker/`. Project sites (`<you>.github.io/<repo>/`) get the right
base path automatically. Progress shows in the **Actions** tab.

To use your own domain, add it under **Settings → Pages → Custom domain**, and turn on
**Enforce HTTPS** once the certificate is ready. The next build picks the domain up.

From then on, adding a recipe works like this: run `serve`, add or edit recipes, then click
**Publish**. Running `git commit` and `git push` yourself works too. See [editing.md](editing.md).

### GitHub secrets and variables

These are under **Settings → Secrets and variables → Actions**. The publish workflow only builds
the public, read-only site, so it needs very little.

**Variables tab:** click **New repository variable**.

| Name | Value | Required? |
|---|---|---|
| `RECIPEBOX_TITLE` | Your site's name, e.g. `Mia's Kitchen` | No. Without it, the site is called "Recipe Picker". Use the same name as in your `.env`. |
| `RECIPEBOX_EDITOR_URL` | Address of your hosted editor, e.g. `https://my-recipes.azurewebsites.net` | Only with the [Azure editor](#editor-on-azure-app-service). Adds an **Admin login** link to the public site's footer. |
| `AZURE_WEBAPP_NAME`, `AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID` | See [the Azure steps](#4-deploy-from-github-actions) | Only with the Azure editor. Without `AZURE_WEBAPP_NAME`, the Azure workflow does nothing. |

**Secrets tab:** add nothing. The workflow publishes with the token GitHub gives every workflow
run, and the site's address comes from your Pages settings, including a custom domain. The Azure
workflow signs in to Azure with OpenID Connect, so it needs no secret either. The Azure IDs above
are identifiers, not passwords.

Don't copy your `.env` values to GitHub:
* `RECIPEBOX_ADMIN_PASSWORD_HASH`, `RECIPEBOX_SECRET_KEY`, `RECIPEBOX_API_TOKEN` and the
  Entra ID settings are only used by the editor. The published site has no login, so they'd do
  nothing there. Fewer copies of a secret means fewer places it can leak. A hosted editor keeps
  its own copies in its host's settings (for Azure, the web app's environment variables).
* `RECIPEBOX_BASE_URL` and `RECIPEBOX_BASE_PATH` are set for you from your Pages settings.

The only other place to check is **Settings → Environments → github-pages**, which GitHub
creates on the first deploy. Leave its deployment rule on the default branch (`main`). If you
add other rules there, `main` must still be allowed to deploy.

## Public site on Cloudflare Pages

Instead of GitHub Pages, connect the repository to a Cloudflare Pages project with these
settings:
* Build command: `pip install -r requirements.txt && python -m recipebox build --out site --base-url https://<project>.pages.dev`
* Output directory: `site`
* Environment variables: `PYTHON_VERSION=3.12`, and optionally `RECIPEBOX_TITLE` for the site
  name and `RECIPEBOX_EDITOR_URL` for the Admin login link
* Secrets: none. As with GitHub, don't add your `.env` secrets: the published site has no login.

Cloudflare rebuilds within a minute or two of each push. The build writes a `_headers` file so
the JSON API allows cross-site requests (CORS).

## Editor on Azure App Service

This is optional. With it, you can log in and edit recipes from any browser, not just your own
computer:

```
visitors ──► recipepicker.example.com   GitHub Pages: static, fast, free, your domain
                     │ footer: "Admin login"
admin ─────► my-recipes.azurewebsites.net   Azure App Service (F1, free): login + editor
                     │ Publish = one commit through the GitHub API
                     ▼
             GitHub repository ──► Pages workflow rebuilds the public site (~1 minute)
```

* The public site stays on GitHub Pages, so it never sleeps, uses no Azure quota, and keeps your
  custom domain.
* The editor runs on Azure's free tier at its `*.azurewebsites.net` address. That address has
  HTTPS built in, which the free tier doesn't offer for a custom domain.
* The editor has no git clone. It keeps a working copy of the recipes in `/home/data/recipes`,
  which survives restarts. On every start, and when you click **Sync from GitHub**, it downloads
  recipes that changed on GitHub, such as ones you pushed from your computer.
* **Publish** commits the selected recipes to GitHub with a token you create. It refuses to
  overwrite a recipe that changed on GitHub since the last sync. A recipe edited in both places
  is reported as a conflict, and the editor's copy is kept.

A longer, general write-up of App Service on the free tier, with Recipe Box as the example, is
in [homelab-azure-app-service.md](homelab-azure-app-service.md).

### Free tier (F1) limits

| Limit | What it means for Recipe Box |
|---|---|
| 60 CPU minutes per day | Plenty for one admin editing recipes. Page views cost milliseconds. If the quota runs out, Azure stops the app until the daily reset. The public site isn't affected. |
| No "Always On": the app unloads after about 20 idle minutes | The first visit after a break takes 10–30 seconds while the app starts. |
| No custom domain or TLS certificate | Use `https://<name>.azurewebsites.net`. A custom domain such as `edit.example.com` needs at least the Basic (B1) tier, about US$13 a month. |
| 1 GB memory, 1 GB disk, a shared CPU | Far more than Recipe Box needs. |
| Only `/home` survives restarts and redeploys | Keep `RECIPEBOX_RECIPES=/home/data/recipes`. |
| One instance; no deployment slots, autoscale or backups | Fine for one editor. A deploy briefly restarts the app. |

Microsoft changes these terms from time to time. Check the
[App Service pricing page](https://azure.microsoft.com/pricing/details/app-service/linux/) for
the current limits.

### 1. Create the web app

With the [Azure CLI](https://learn.microsoft.com/cli/azure/install-azure-cli), logged in with
`az login`. Pick a globally unique app name; it becomes `<name>.azurewebsites.net`.

```bash
APP=my-recipes         # becomes https://my-recipes.azurewebsites.net
RG=recipebox-rg
az group create --name $RG --location eastus
az appservice plan create --resource-group $RG --name recipebox-plan --is-linux --sku F1
az webapp create --resource-group $RG --plan recipebox-plan --name $APP --runtime "PYTHON:3.12"
az webapp update --resource-group $RG --name $APP --https-only true
az webapp config set --resource-group $RG --name $APP \
  --startup-file "python -m recipebox serve --host 0.0.0.0 --port 8000"
```

On Windows, run these in Git Bash or WSL, or change `APP=...` to `$APP="..."` and `\` to a
backtick for PowerShell.

### 2. Create a GitHub token for Publish

On GitHub, go to **Settings → Developer settings → Personal access tokens → Fine-grained
tokens → Generate new token**:
* **Repository access:** *Only select repositories*: your recipe repository.
* **Permissions:** *Contents: Read and write*. Nothing else.
* **Expiration:** your choice. When the token expires, Publish shows "GitHub rejected the
  token". Create a new one and update `RECIPEBOX_GITHUB_TOKEN` (step 3).

Commits made with this token run the Pages workflow just like a normal push, and show you as the
author.

### 3. Configure the app

On your computer, make the secrets. Use new ones rather than copying your local `.env`, so the
two editors don't share secrets:

```bash
python -m recipebox hash-password      # without --save: prints RECIPEBOX_ADMIN_PASSWORD_HASH
python -c "import secrets; print(secrets.token_urlsafe(32))"   # run twice: secret key, API token
```

Then set the app's environment variables, in the portal under **Settings → Environment
variables** or with the CLI:

```bash
az webapp config appsettings set --resource-group $RG --name $APP --settings \
  SCM_DO_BUILD_DURING_DEPLOYMENT=true \
  RECIPEBOX_RECIPES=/home/data/recipes \
  RECIPEBOX_BASE_URL=https://$APP.azurewebsites.net \
  RECIPEBOX_PROXY_HOPS=1 \
  RECIPEBOX_TITLE="Recipe Picker" \
  RECIPEBOX_GITHUB_REPO=<you>/recipepicker \
  RECIPEBOX_GITHUB_TOKEN=<token from step 2> \
  RECIPEBOX_SECRET_KEY=<first random value> \
  RECIPEBOX_API_TOKEN=<second random value> \
  RECIPEBOX_ADMIN_PASSWORD_HASH='<printed hash>'
```

| Setting | Why |
|---|---|
| `SCM_DO_BUILD_DURING_DEPLOYMENT` | Azure installs `requirements.txt` when you deploy. |
| `RECIPEBOX_RECIPES` | Keeps the working copy in `/home`, which survives restarts. |
| `RECIPEBOX_BASE_URL` | The editor's own address. Turns on HTTPS-only login cookies and sets the Entra ID callback URL. |
| `RECIPEBOX_PROXY_HOPS=1` | Azure's front end forwards each request. With this, the login lockout counts each visitor's real address instead of Azure's. |
| `RECIPEBOX_GITHUB_REPO`, `RECIPEBOX_GITHUB_TOKEN` | Makes Publish commit through the GitHub API. Optional: `RECIPEBOX_GITHUB_BRANCH` (default `main`) and `RECIPEBOX_GITHUB_PATH` (default `recipes`). |
| `RECIPEBOX_ADMIN_PASSWORD_HASH` or the Entra ID settings | At least one login method. The default `admin` / `admin` login is off on Azure. |

In the CLI, quote the hash with single quotes: it contains `$`. To keep secrets out of the
app's settings entirely, store them in Azure Key Vault and use
[Key Vault references](https://learn.microsoft.com/azure/app-service/app-service-key-vault-references).

To sign in with Microsoft Entra ID instead of a password, follow
[Signing in with Microsoft Entra ID](authentication.md#signing-in-with-microsoft-entra-id).
Register `https://<name>.azurewebsites.net/auth/entra/callback` as the redirect URI and add the
`RECIPEBOX_ENTRA_*` settings. `msal` is installed on Azure automatically.

### 4. Deploy from GitHub Actions

`.github/workflows/azure-editor.yml` tests the app and deploys it whenever the code changes. It
signs in to Azure with OpenID Connect, so no Azure password is stored in GitHub. Create the
sign-in identity once:

```bash
SUB=$(az account show --query id -o tsv)
TENANT=$(az account show --query tenantId -o tsv)
CLIENT=$(az ad app create --display-name recipebox-deploy --query appId -o tsv)
az ad sp create --id $CLIENT
az role assignment create --assignee $CLIENT --role Contributor \
  --scope /subscriptions/$SUB/resourceGroups/$RG/providers/Microsoft.Web/sites/$APP
az ad app federated-credential create --id $CLIENT --parameters '{
  "name": "github-azure-editor",
  "issuer": "https://token.actions.githubusercontent.com",
  "subject": "repo:<you>/recipepicker:environment:azure-editor",
  "audiences": ["api://AzureADTokenExchange"]}'
echo "AZURE_CLIENT_ID=$CLIENT AZURE_TENANT_ID=$TENANT AZURE_SUBSCRIPTION_ID=$SUB"
```

The role is limited to this one web app. The federated credential trusts only workflow runs in
your repository's `azure-editor` environment.

Then, in your GitHub repository, go to **Settings → Secrets and variables → Actions →
Variables** and add:
* `AZURE_WEBAPP_NAME`: the app name;
* `AZURE_CLIENT_ID`, `AZURE_TENANT_ID` and `AZURE_SUBSCRIPTION_ID`: the values printed above;
* `RECIPEBOX_EDITOR_URL`: `https://<name>.azurewebsites.net`.

Finally, run the **Deploy editor to Azure** workflow from the **Actions** tab, and run
**Publish recipes** once so the public site gets its **Admin login** link.

### 5. Use it

Open `https://<name>.azurewebsites.net/login/`, or click **Admin login** at the bottom of the
public site. The first start downloads all recipes from GitHub, which takes a few seconds.
Then add or edit recipes and click **Publish**. The public site updates about a minute later.

If you also edit recipes on your computer, push those changes as usual. The Azure editor picks
them up on its next start, or when you click **Publish → Sync from GitHub**.

### Troubleshooting

* Logs: `az webapp log tail --resource-group $RG --name $APP`, or **Log stream** in the
  portal. Turn logging on first with
  `az webapp log config --resource-group $RG --name $APP --docker-container-logging filesystem`.
* "No login method is set up": `RECIPEBOX_ADMIN_PASSWORD_HASH` or the Entra ID settings are
  missing or empty.
* "GitHub rejected the token" or "isn't allowed": the token expired, or it lacks *Contents: Read
  and write* on this repository.
* The app is slow to respond: it was asleep (see the limits above).

## Running the editor on another server

The editor is an ordinary FastAPI app, so other hosts work too. If you run it somewhere public:
* put it behind HTTPS and set `RECIPEBOX_BASE_URL` to its `https://` address;
* set a strong `RECIPEBOX_SECRET_KEY`, a login method, and `RECIPEBOX_API_TOKEN` to protect the
  write API;
* set `RECIPEBOX_PROXY_HOPS` to the number of reverse proxies in front of it;
* set `RECIPEBOX_GITHUB_REPO` and `RECIPEBOX_GITHUB_TOKEN` so Publish commits to GitHub, unless
  the server has a git clone it can push from.

To turn the editor off completely, for example on a read-only mirror, set
`RECIPEBOX_READONLY=1`.
