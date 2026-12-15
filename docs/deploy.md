# Deployment

Recipe Box is deployed in two parts. For the reasons behind the split, see [architecture.md](architecture.md).

| Part | What it is | Where | Required? |
|---|---|---|---|
| **Public site** | Static pages + read-only JSON API | [GitHub Pages](#public-site-on-github-pages) or [Cloudflare Pages](#public-site-on-cloudflare-pages) | Yes |
| **Editor** | Admin login, editor, Publish | Your computer ([getting-started.md](getting-started.md)), or [Azure App Service](#editor-on-azure-app-service) to edit from anywhere | Yes, either one |

## Public site on GitHub Pages

1. In your fork on GitHub, open the **Actions** tab. If you see a message about workflows, click **I understand my workflows, go ahead and enable them**. GitHub turns Actions off in new forks.
2. Go to **Settings → Pages** and set **Source** to **GitHub Actions**.
3. Optional: set your site's name as a GitHub variable. See [GitHub secrets and variables](#github-secrets-and-variables) below.
4. In the editor, click **Publish** in the top bar, check the recipes you want to publish, and click **Publish selected**. This commits the recipe files and pushes them to GitHub for you. It uses your normal git sign-in, so run `git push` once in a terminal first if you've never pushed from this computer.

`.github/workflows/pages.yml` does the rest. Each push to `main` runs the tests, builds the site and publishes it, which takes about a minute. Your site will be at `https://<you>.github.io/recipepicker/`. Project sites (`<you>.github.io/<repo>/`) get the right base path automatically. Progress shows in the **Actions** tab.

To use your own domain, add it under **Settings → Pages → Custom domain**, and turn on **Enforce HTTPS** once the certificate is ready. The next build picks the domain up.

From then on, adding a recipe works like this: run `serve`, add or edit recipes, then click **Publish**. Running `git commit` and `git push` yourself works too. See [editing.md](editing.md).

### GitHub secrets and variables

These are under **Settings → Secrets and variables → Actions**. The publish workflow only builds the public, read-only site, so it needs very little.

**Variables tab:** click **New repository variable**.

| Name | Value | Required? |
|---|---|---|
| `RECIPEBOX_TITLE` | Your site's name, e.g. `Mia's Kitchen` | No. Without it, the site is called "Recipe Picker". Use the same name as in your `.env`. |
| `RECIPEBOX_EDITOR_URL` | Address of your hosted editor, e.g. `https://my-recipes.azurewebsites.net` | Only with the [Azure editor](#editor-on-azure-app-service). Adds an **Admin login** link to the public site's footer. |
| `AZURE_WEBAPP_NAME`, `AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID` | See [the Azure steps](#3-create-the-deploy-identity-for-github-actions) | Only with the Azure editor. Without `AZURE_WEBAPP_NAME`, the Azure workflow does nothing. |

**Secrets tab:** add nothing. The workflow publishes with the token GitHub gives every workflow run, and the site's address comes from your Pages settings, including a custom domain. The Azure workflow signs in to Azure with OpenID Connect, so it needs no secret either. The Azure IDs above are identifiers, not passwords.

Don't copy your `.env` values to GitHub:
* `RECIPEBOX_ADMIN_PASSWORD_HASH`, `RECIPEBOX_SECRET_KEY`, `RECIPEBOX_API_TOKEN` and the Entra ID settings are only used by the editor. The published site has no login, so they'd do nothing there. Fewer copies of a secret means fewer places it can leak. A hosted editor keeps its own copies with its host (for Azure, in Key Vault).
* `RECIPEBOX_BASE_URL` and `RECIPEBOX_BASE_PATH` are set for you from your Pages settings.

The only other place to check is **Settings → Environments → github-pages**, which GitHub creates on the first deploy. Leave its deployment rule on the default branch (`main`). If you add other rules there, `main` must still be allowed to deploy.

## Public site on Cloudflare Pages

Instead of GitHub Pages, connect the repository to a Cloudflare Pages project with these settings:
* Build command: `pip install -r requirements.txt && python -m recipebox build --out site --base-url https://<project>.pages.dev`
* Output directory: `site`
* Environment variables: `PYTHON_VERSION=3.12`, and optionally `RECIPEBOX_TITLE` for the site name and `RECIPEBOX_EDITOR_URL` for the Admin login link
* Secrets: none. As with GitHub, don't add your `.env` secrets: the published site has no login.

Cloudflare rebuilds within a minute or two of each push. The build writes a `_headers` file so the JSON API allows cross-site requests (CORS).

## Editor on Azure App Service

This is optional. With it, you can log in and edit recipes from any browser, not just your own computer:

```
visitors ──► recipepicker.example.com   GitHub Pages: static, fast, free, your domain
                     │ footer: "Admin login"
admin ─────► my-recipes.azurewebsites.net   Azure App Service (F1, free): login + editor
                     │ Publish = one commit through the GitHub API
                     ▼
             GitHub repository ──► Pages workflow rebuilds the public site (~1 minute)
```

* The public site stays on GitHub Pages, so it never sleeps, uses no Azure quota, and keeps your custom domain.
* The editor runs on Azure's free tier at its `*.azurewebsites.net` address. That address has HTTPS built in, which the free tier doesn't offer for a custom domain.
* The editor has no git clone. It keeps a working copy of the recipes in `/home/data/recipes`, which survives restarts. On every start, and when you click **Sync from GitHub**, it downloads recipes that changed on GitHub, such as ones you pushed from your computer.
* **Publish** commits the selected recipes to GitHub with a token you create. It refuses to overwrite a recipe that changed on GitHub since the last sync. A recipe edited in both places is reported as a conflict, and the editor's copy is kept.

### Free tier (F1) limits

| Limit | What it means for Recipe Box |
| --- | --- |
| 60 CPU minutes per day | Plenty for one admin editing recipes. Page views cost milliseconds. If the quota runs out, Azure stops the app until the daily reset. The public site isn't affected. |
| No "Always On": the app unloads after about 20 idle minutes | The first visit after a break takes 10–30 seconds while the app starts. |
| No custom domain or TLS certificate | Use `https://<name>.azurewebsites.net`. A custom domain such as `edit.example.com` needs at least the Basic (B1) tier, about US$13 a month. |
| 1 GB memory, 1 GB disk, a shared CPU | Far more than Recipe Box needs. |
| Only `/home` survives restarts and redeploys | Keep `RECIPEBOX_RECIPES=/home/data/recipes`. |
| One instance; no deployment slots, autoscale or backups | Fine for one editor. A deploy briefly restarts the app. |

Microsoft changes these terms from time to time. Check the [App Service pricing page](https://azure.microsoft.com/pricing/details/app-service/linux/) for the current limits.

### What gets created

[`infra/main.bicep`](../infra/main.bicep) declares everything the editor needs in Azure:

| Resource | Purpose |
|---|---|
| App Service plan (Linux, F1) | The free compute the editor runs on. |
| Web app | Python 3.12, the startup command, HTTPS only, and a managed identity: an Azure identity for the app itself, with no password to store. |
| Key Vault | Holds the editor's secrets. The app settings only point to them, through [Key Vault references](https://learn.microsoft.com/azure/app-service/app-service-key-vault-references). |
| Role assignments | The app may read the secrets. Optionally you may manage them, and the GitHub deploy identity may deploy to this one app. |
| App settings | Every setting the editor needs. A Bicep deploy replaces the whole list, so add any extra settings through the template's `extraAppSettings` parameter, not in the portal. |

The parameters come from environment variables (see [`infra/main.bicepparam`](../infra/main.bicepparam)), so no value is written into a file in the repository. Code isn't part of it: GitHub Actions deploys the code (step 5).

You'll need the [Azure CLI](https://learn.microsoft.com/cli/azure/install-azure-cli), signed in with `az login`, with the right to create role assignments: **Owner** of the subscription or resource group, as an account that created the subscription is. The commands below are for Bash; on Windows, use Git Bash or WSL.

### 1. Create a GitHub token for Publish

On GitHub, go to **Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token**:

* **Repository access:** *Only select repositories*: your recipe repository.
* **Permissions:** *Contents: Read and write*. Nothing else.
* **Expiration:** your choice. When the token expires, Publish shows "GitHub rejected the token". See [Changing a secret](#changing-a-secret).

Commits made with this token run the Pages workflow just like a normal push, and show you as the author.

### 2. Make the editor's secrets

Use new secrets rather than copying your local `.env`, so the two editors don't share them. Keep them in a separate file, `.env.azure`, which git ignores like `.env`:

```bash
RECIPEBOX_ENV_FILE=.env.azure python -m recipebox hash-password --save
```

This asks for the admin password and saves its hash, a session key and an API token to `.env.azure`. Then add the rest of the deployment's values to that file:

```bash
AZURE_WEBAPP_NAME='my-recipes'                 # becomes https://my-recipes.azurewebsites.net
RECIPEBOX_GITHUB_REPO='<you>/recipepicker'
RECIPEBOX_TITLE='Recipe Picker'
RECIPEBOX_GITHUB_TOKEN='<token from step 1>'
```

The app name must be globally unique.

### 3. Create the deploy identity for GitHub Actions

`.github/workflows/azure-editor.yml` tests the app and deploys it whenever the code changes. It signs in to Azure with OpenID Connect, so no Azure password is stored in GitHub. Create the identity it signs in as:

```bash
CLIENT=$(az ad app create --display-name recipebox-deploy --query appId -o tsv)
az ad sp create --id $CLIENT
az ad app federated-credential create --id $CLIENT --parameters '{
  "name": "github-azure-editor",
  "issuer": "https://token.actions.githubusercontent.com",
  "subject": "repo:<you>/recipepicker:environment:azure-editor",
  "audiences": ["api://AzureADTokenExchange"]}'
echo "AZURE_DEPLOY_OBJECT_ID='$(az ad sp show --id $CLIENT --query id -o tsv)'" >> .env.azure
echo "AZURE_CLIENT_ID=$CLIENT"
```

The federated credential trusts only workflow runs in your repository's `azure-editor` environment. Step 4 limits the identity to deploying this one web app.

### 4. Deploy the Azure resources

```bash
set -a; . ./.env.azure; set +a                 # load the values into this shell
export AZURE_ADMIN_OBJECT_ID=$(az ad signed-in-user show --query id -o tsv)
APP=$AZURE_WEBAPP_NAME; RG=rg-$APP

az group create --name $RG --location eastus
az deployment group what-if --resource-group $RG --parameters infra/main.bicepparam
az deployment group create --resource-group $RG --parameters infra/main.bicepparam
```

`what-if` lists what would change without changing anything. Run it before every deploy. `AZURE_ADMIN_OBJECT_ID` gives you the **Key Vault Secrets Officer** role on the vault, so you can change secrets later.

Each secret is written to Key Vault only when its variable is set. Later deploys, for example to change the plan or a setting, can run without the secrets and leave the stored ones alone.

To sign in with Microsoft Entra ID instead of, or as well as, a password, follow [Signing in with Microsoft Entra ID](authentication.md#signing-in-with-microsoft-entra-id). Register `https://<name>.azurewebsites.net/auth/entra/callback` as the redirect URI, and add `RECIPEBOX_ENTRA_TENANT_ID`, `RECIPEBOX_ENTRA_CLIENT_ID`, `RECIPEBOX_ENTRA_CLIENT_SECRET` and optionally `RECIPEBOX_ENTRA_ADMINS` to `.env.azure` before deploying. `msal` is installed on Azure automatically. To turn password login off, add `RECIPEBOX_PASSWORD_LOGIN='false'` to `.env.azure`.

### 5. Deploy the code from GitHub Actions

In your GitHub repository, go to **Settings → Secrets and variables → Actions → Variables** and add:
* `AZURE_WEBAPP_NAME`: the app name;
* `AZURE_CLIENT_ID`: printed in step 3;
* `AZURE_TENANT_ID` and `AZURE_SUBSCRIPTION_ID`: from `az account show --query "{tenant:tenantId, subscription:id}"`;
* `RECIPEBOX_EDITOR_URL`: `https://<name>.azurewebsites.net`.

Then run the **Deploy editor to Azure** workflow from the **Actions** tab, and run **Publish recipes** once so the public site gets its **Admin login** link.

### 6. Use it

Open `https://<name>.azurewebsites.net/login/`, or click **Admin login** at the bottom of the public site. The first start downloads all recipes from GitHub, which takes a few seconds. Then add or edit recipes and click **Publish**. The public site updates about a minute later.

If you also edit recipes on your computer, push those changes as usual. The Azure editor picks them up on its next start, or when you click **Publish → Sync from GitHub**.

### Changing a secret

Set the new value in Key Vault, then restart the app so it reads it:

```bash
KV=$(az deployment group show --resource-group $RG --name main --query properties.outputs.keyVaultName.value -o tsv)
read -rs NEW                                   # paste the new value; it isn't shown or kept in history
az keyvault secret set --vault-name $KV --name github-token --value="$NEW" -o none
az webapp restart --resource-group $RG --name $APP
```

| Key Vault secret | App setting |
|---|---|
| `admin-password-hash` | `RECIPEBOX_ADMIN_PASSWORD_HASH` |
| `secret-key` | `RECIPEBOX_SECRET_KEY` (changing it logs everyone out) |
| `api-token` | `RECIPEBOX_API_TOKEN` |
| `github-token` | `RECIPEBOX_GITHUB_TOKEN` |
| `entra-client-secret` | `RECIPEBOX_ENTRA_CLIENT_SECRET` |

Or put the new value in `.env.azure` and repeat the deploy in step 4.

### Without Bicep

The same setup by hand, with secrets stored directly in the app settings instead of Key Vault:

```bash
APP=my-recipes
RG=rg-$APP
az group create --name $RG --location eastus
az appservice plan create --resource-group $RG --name plan-$APP --is-linux --sku F1
az webapp create --resource-group $RG --plan plan-$APP --name $APP --runtime "PYTHON:3.12"
az webapp update --resource-group $RG --name $APP --https-only true
az webapp config set --resource-group $RG --name $APP \
  --startup-file "python -m recipebox serve --host 0.0.0.0 --port 8000"
az webapp config appsettings set --resource-group $RG --name $APP --settings \
  SCM_DO_BUILD_DURING_DEPLOYMENT=true \
  RECIPEBOX_RECIPES=/home/data/recipes \
  RECIPEBOX_BASE_URL=https://$APP.azurewebsites.net \
  RECIPEBOX_PROXY_HOPS=1 \
  RECIPEBOX_TITLE="Recipe Picker" \
  RECIPEBOX_GITHUB_REPO=<you>/recipepicker \
  RECIPEBOX_GITHUB_TOKEN=<token from step 1> \
  RECIPEBOX_SECRET_KEY=<random value> \
  RECIPEBOX_API_TOKEN=<another random value> \
  RECIPEBOX_ADMIN_PASSWORD_HASH='<hash from hash-password>'
```

Quote the hash with single quotes: it contains `$`. Make the random values with `python -c "import secrets; print(secrets.token_urlsafe(32))"`. Then give the deploy identity from step 3 access to the app, and continue with step 5:

```bash
az role assignment create --assignee $CLIENT --role Contributor \
  --scope $(az webapp show --resource-group $RG --name $APP --query id -o tsv)
```

### Settings reference

| Setting | Why |
|---|---|
| `SCM_DO_BUILD_DURING_DEPLOYMENT` | Azure installs `requirements.txt` when you deploy. |
| `RECIPEBOX_RECIPES` | Keeps the working copy in `/home`, which survives restarts. |
| `RECIPEBOX_BASE_URL` | The editor's own address. Turns on HTTPS-only login cookies and sets the Entra ID callback URL. |
| `RECIPEBOX_PROXY_HOPS=1` | Azure's front end forwards each request. With this, the login lockout counts each visitor's real address instead of Azure's. |
| `RECIPEBOX_GITHUB_REPO`, `RECIPEBOX_GITHUB_TOKEN` | Makes Publish commit through the GitHub API. Optional: `RECIPEBOX_GITHUB_BRANCH` (default `main`) and `RECIPEBOX_GITHUB_PATH` (default `recipes`). |
| `RECIPEBOX_ADMIN_PASSWORD_HASH` or the Entra ID settings | At least one login method. The default `admin` / `admin` login is off on Azure. |
| `RECIPEBOX_SECRET_KEY`, `RECIPEBOX_API_TOKEN` | Sign login cookies, and protect the write API. |

### Troubleshooting

* Logs: `az webapp log tail --resource-group $RG --name $APP`, or **Log stream** in the portal. Turn logging on first with `az webapp log config --resource-group $RG --name $APP --docker-container-logging filesystem`.
* "No login method is set up": `RECIPEBOX_ADMIN_PASSWORD_HASH` or the Entra ID settings are missing or empty.
* "GitHub rejected the token" or "isn't allowed": the token expired, or it lacks *Contents: Read and write* on this repository.
* The app is slow to respond: it was asleep (see the limits above).
* The app won't start, and the log says "Azure couldn't read RECIPEBOX_... from Key Vault": the secret isn't in the vault yet, or the app's read access hasn't taken effect. Access can take a few minutes after the first deploy. Check the secret with `az keyvault secret list --vault-name $KV -o table`, then `az webapp restart`. The app refuses to run without its real secrets.
* `RoleAssignmentExists` during a Bicep deploy: the same role was already granted by hand, for example with the commands under [Without Bicep](#without-bicep). Remove the manual assignment with `az role assignment delete`, then deploy again.

## Running the editor on another server

The editor is an ordinary FastAPI app, so other hosts work too. If you run it somewhere public:
* put it behind HTTPS and set `RECIPEBOX_BASE_URL` to its `https://` address;
* set a strong `RECIPEBOX_SECRET_KEY`, a login method, and `RECIPEBOX_API_TOKEN` to protect the write API;
* set `RECIPEBOX_PROXY_HOPS` to the number of reverse proxies in front of it;
* set `RECIPEBOX_GITHUB_REPO` and `RECIPEBOX_GITHUB_TOKEN` so Publish commits to GitHub, unless the server has a git clone it can push from.

To turn the editor off completely, for example on a read-only mirror, set `RECIPEBOX_READONLY=1`.
