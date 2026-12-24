# Deployment

Recipe Box is deployed in two parts. For the reasons behind the split, see [architecture.md](architecture.md).

| Part | What it is | Where | Required? |
| --- | --- | --- | --- |
| **Public site** | Static pages + read-only JSON API | [GitHub Pages](#public-site-on-github-pages) or [Cloudflare Pages](#public-site-on-cloudflare-pages) | Yes |
| **Editor** | Admin sign-in, editor, Publish | Your computer ([getting-started.md](getting-started.md)), or [Azure Static Web Apps](#editor-on-azure-static-web-apps) to edit from anywhere | Yes, either one |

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
| --- | --- | --- |
| `RECIPEBOX_TITLE` | Your site's name, e.g. `Mia's Kitchen` | No. Without it, the site is called "Recipe Picker". Use the same name as in your `.env`. |
| `RECIPEBOX_EDITOR_URL` | Address of your hosted editor, e.g. `https://my-recipes.azurestaticapps.net` | Only with the [Azure editor](#editor-on-azure-static-web-apps). Adds an **Admin login** link to the public site's footer. Priming sets it. |
| `AZURE_STATIC_WEB_APP`, `AZURE_RESOURCE_GROUP`, `AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID` | Set by [priming](#3-prime-azure-and-github) | Only with the Azure editor. Without `AZURE_STATIC_WEB_APP`, the editor deploy workflow does nothing. |
| `RECIPEBOX_AUTH_PROVIDERS` | Copied from `.env.azure` by priming | No. The editor deploy builds the sign-in settings from it (default: GitHub only). |

**Secrets tab:** add nothing. The workflows sign in with the token GitHub gives every workflow run, and to Azure with OpenID Connect. The editor deploy reads the Static Web App's deployment token from Azure at run time, so that isn't stored in GitHub either. The Azure IDs above are identifiers, not passwords.

Don't copy your `.env` values to GitHub:
* `RECIPEBOX_ADMIN_PASSWORD_HASH`, `RECIPEBOX_SECRET_KEY`, `RECIPEBOX_API_TOKEN` and the Entra ID settings are only used by the editor. The published site has no login, so they'd do nothing there. Fewer copies of a secret means fewer places it can leak. The Azure editor keeps its own settings in Azure.
* `RECIPEBOX_BASE_URL` and `RECIPEBOX_BASE_PATH` are set for you from your Pages settings.

The only other place to check is **Settings → Environments → github-pages**, which GitHub creates on the first deploy. Leave its deployment rule on the default branch (`main`). If you add other rules there, `main` must still be allowed to deploy.

## Public site on Cloudflare Pages

Instead of GitHub Pages, connect the repository to a Cloudflare Pages project with these settings:
* Build command: `pip install -r requirements.txt && python -m recipebox build --out site --base-url https://<project>.pages.dev`
* Output directory: `site`
* Environment variables: `PYTHON_VERSION=3.12`, and optionally `RECIPEBOX_TITLE` for the site name and `RECIPEBOX_EDITOR_URL` for the Admin login link
* Secrets: none. As with GitHub, don't add your `.env` secrets: the published site has no login.

Cloudflare rebuilds within a minute or two of each push. The build writes a `_headers` file so the JSON API allows cross-site requests (CORS).

## Editor on Azure Static Web Apps

This is optional. With it, you can sign in and edit recipes from any browser, not just your own computer:

```
visitors ──► recipepicker.example.com           GitHub Pages: static, fast, free, your domain
                     │ footer: "Admin login"
admin ─────► edit.recipepicker.example.com      Azure Static Web Apps (Free): sign-in + editor
                     │ Save = a draft on the drafts branch (no rebuild)
                     │ Publish = one commit on main through the GitHub API
                     ▼
             GitHub repository ──► Pages workflow rebuilds the public site (~1 minute)
```

* The public site stays on GitHub Pages, so it never sleeps, uses no Azure quota, and keeps your custom domain.
* The editor runs as a Python Azure Function managed by the Static Web App, with HTTPS built in. It's at the app's `*.azurestaticapps.net` address, or [at your own domain](#using-your-own-domain-for-the-editor), such as `edit.recipepicker.example.com`.
* **Sign-in is Static Web Apps' own**, with a GitHub account (and, if you choose, a Microsoft account). Only people you invite to the `admin` role can edit. The editor's password and Entra ID login aren't used there. See [Signing in to the hosted editor](authentication.md#signing-in-to-the-hosted-editor).
* **The editor's address is only for editing.** Visitors who aren't signed in as admin, including you after **Log out**, are sent to the same page on the public site (`RECIPEBOX_PUBLIC_URL`). The editor renders the whole site, so without this they'd browse a copy of it at the editor's address. The read-only API at `/api/v1/` stays available.
* The editor has no git clone and no lasting disk. At every start it downloads the recipes from GitHub (`main`, with your drafts on top) into a temporary folder.
* **Save** keeps your edit on the editor at once, and a few seconds later commits it to the `drafts` branch on GitHub. No workflow builds that branch, so the public site doesn't change. Drafts survive the editor being stopped.
* **Publish** commits the selected recipes to `main` in one commit, then squashes the `drafts` branch down to what's still unpublished. It refuses to overwrite a recipe that changed on GitHub since you started editing it, unless you choose to.

### Why Static Web Apps, not App Service

The editor used to run on Azure App Service's free tier (F1). Some subscriptions, including the one this project was built on, have an App Service quota of 0 for both F1 and B1, and Azure turns down requests to raise it. Static Web Apps uses no App Service quota. Its Free plan runs the editor at no cost.

### Free plan limits

| Limit | What it means for Recipe Box |
| --- | --- |
| Python 3.11 at most, in a managed Function | The bundle is built for 3.11. The code avoids newer Python features: CI tests it on 3.11. |
| A request can take 45 seconds at most | Plenty for Save and Publish, which take a second or two. A request that runs longer fails with `500 Backend call failure`. |
| Idle instances stop, within 15 minutes | The first request after a break starts a new instance: about 2–3 seconds, plus a moment to download the recipes. Nothing is lost, because drafts are on GitHub. |
| No disk that lasts | The working copy is in a temporary folder and is rebuilt from GitHub at every start. |
| 25 invited users per app | Far more than one admin needs. |
| 250 MB per app, 100 GB bandwidth a month | The editor's bundle is about 25 MB, and only the admin uses it. |
| Up to 2 custom domains, with free certificates | Optional: see [Using your own domain for the editor](#using-your-own-domain-for-the-editor). |
| No SLA | Fine for a tool one person uses. The public site doesn't depend on it. |
| Regions: Central US, East US 2, West US 2, West Europe, East Asia | Set `AZURE_LOCATION` to one of `centralus`, `eastus2` (default), `westus2`, `westeurope` or `eastasia`. |

Microsoft changes these terms from time to time. Check [Static Web Apps quotas](https://learn.microsoft.com/azure/static-web-apps/quotas) for the current limits.

### What gets created

[`infra/main.bicep`](../infra/main.bicep) declares what the editor needs in Azure:

| Resource | Purpose |
| --- | --- |
| Static Web App (Free) | Serves the editor's static files and runs it as a managed Python Function. No staging environments. |
| Role assignment | Gives the code deploy identity **Contributor on this Static Web App only**, so the deploy workflow can read the deployment token. |

The parameters come from environment variables (see [`infra/main.bicepparam`](../infra/main.bicepparam)), so no value is written into a file in the repository. The app settings and the code aren't part of the template: the priming script sets the settings, and GitHub Actions deploys the code.

Setting it up takes one run of a script: [`infra/prime.sh`](../infra/prime.sh) for Bash, or [`infra/prime.ps1`](../infra/prime.ps1) for PowerShell. After that, GitHub Actions deploys every change:

| Who | When | What |
| --- | --- | --- |
| You, with the priming script | Once, then whenever you change a setting or the GitHub token, or change `infra/` | The parts that need your own rights: the resource group, the deploy identity for GitHub Actions, the Static Web App, its settings, your custom domain if you set one, your admin invitation and the GitHub settings. |
| `.github/workflows/azure-editor.yml` | Each push to `main` that changes the code | Tests the app on Python 3.11, builds the bundle (`python -m recipebox swa-bundle`) and deploys it. |

You'll need:
* the [Azure CLI](https://learn.microsoft.com/cli/azure/install-azure-cli), signed in with `az login` as **Owner** of the subscription or resource group, as an account that created the subscription is;
* Bash for `prime.sh` (on Windows, Git Bash or WSL), or PowerShell for `prime.ps1` (Windows PowerShell 5.1 or PowerShell 7);
* optionally the [GitHub CLI](https://cli.github.com/), signed in with `gh auth login` with admin rights on your repository. Without it, the script prints the GitHub settings for you to enter, and can't look up your GitHub user name for the invitation.

### 1. Create a GitHub token for the editor

On GitHub, go to **Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token**:

* **Repository access:** *Only select repositories*: your recipe repository.
* **Permissions:** *Contents: Read and write*. Nothing else.
* **Expiration:** your choice. When the token expires, Save and Publish show "GitHub rejected the token". See [Changing a setting or the token](#changing-a-setting-or-the-token).

The editor uses it to read the recipes, keep drafts on the `drafts` branch, and publish to `main`. Commits on `main` made with this token run the Pages workflow just like a normal push, and show you as the author.

### 2. Write `.env.azure`

Keep the editor's settings in a separate file, `.env.azure`, which git ignores like `.env`:

```bash
AZURE_STATIC_WEB_APP='my-recipes'
RECIPEBOX_GITHUB_REPO='<you>/recipepicker'
RECIPEBOX_GITHUB_TOKEN='<token from step 1>'
RECIPEBOX_TITLE='Recipe Picker'
```

The Static Web App's name only has to be unique in your resource group: Azure adds a random part to its address, such as `https://gentle-river-0a1b2c3d4.6.azurestaticapps.net`. Optional values:

| Variable | Default | Purpose |
| --- | --- | --- |
| `AZURE_LOCATION` | `eastus2` | Region, one of those in [Free plan limits](#free-plan-limits). |
| `AZURE_RESOURCE_GROUP` | `rg-<app name>` | Resource group to deploy into. |
| `AZURE_SUBSCRIPTION_ID` | Your current `az` subscription | Subscription to use. |
| `AZURE_DEPLOY_APP_NAME` | `recipebox-deploy` | Name of the deploy identity's app registration. |
| `RECIPEBOX_PUBLIC_URL` | Your GitHub Pages address, as `https://` | The public site, where visitors who aren't signed in as admin are sent. Set it if the script can't look it up (no `gh`), or the site is elsewhere, such as Cloudflare Pages. |
| `AZURE_CUSTOM_DOMAIN` | none | Your own domain for the editor, such as `edit.recipepicker.example.com`. See [Using your own domain for the editor](#using-your-own-domain-for-the-editor). |
| `AZURE_ADMIN_INVITE` | Your `gh` user name | Who to invite to the `admin` role: a GitHub user name, or for `aad`, an email address. |
| `RECIPEBOX_AUTH_PROVIDERS` | `github` | Sign-in providers offered: `github`, `aad`, or both, comma-separated. The first is used for the invitation. |
| `RECIPEBOX_ADMIN_ROLE` | `admin` | Role that may edit. |
| `RECIPEBOX_API_TOKEN` | none | Turns on the REST API's write endpoints, for scripts. Without it, the hosted API is read-only. Make one with `python -c "import secrets; print(secrets.token_urlsafe(32))"`. |
| `RECIPEBOX_GITHUB_BRANCH`, `RECIPEBOX_GITHUB_DRAFTS_BRANCH`, `RECIPEBOX_GITHUB_PATH` | `main`, `drafts`, `recipes` | Where recipes and drafts live in the repository. |

No password hash, session key or Entra ID secret is needed: Static Web Apps signs people in. If `AZURE_STATIC_WEB_APP` is missing but the old name `AZURE_WEBAPP_NAME` is set, the script stops so you can rename it.

### 3. Prime Azure and GitHub

Run these from the repository root, in Bash:

```bash
infra/prime.sh --dry-run                       # lists what it would create; changes nothing
infra/prime.sh                                 # does it; asks before deploying
```

Or in PowerShell:

```powershell
.\infra\prime.ps1 -DryRun
.\infra\prime.ps1
```

To do the same in the Azure portal and on the GitHub website, without the command-line tools, see [Priming by hand](#priming-by-hand).

If PowerShell refuses to run scripts, use `powershell -ExecutionPolicy Bypass -File infra\prime.ps1`. Both scripts read the same `.env.azure` and do the same things. The PowerShell options are `-EnvFile`, `-Yes` and `-NoGitHub`.

The script finds what already exists and creates only what's missing, so you can run it again at any time. Before deploying, it shows Azure's `what-if` list of changes and asks you to confirm. Pass `--yes` to skip the question, or `--no-github` to set up GitHub by hand.

Near the end it prints an **invitation link**. Open it within 7 days, signed in to GitHub as the invited user, and accept: that gives you the `admin` role. When the script finishes, the code deploy starts in the **Actions** tab. Whenever the editor's address changes, including on the first run, the script also starts **Publish recipes**, so the public site gets its **Admin login** link. Without `gh`, run both workflows from the **Actions** tab yourself.

#### What priming creates

`prime.sh`, `prime.ps1`, the Ansible role and [Priming by hand](#priming-by-hand) all create these. If you change one of them, update the others to match this table.

| Item | Name | Details |
| --- | --- | --- |
| Resource group | `rg-<app name>` | In `AZURE_LOCATION`. |
| Code deploy identity | App registration `recipebox-deploy` | Federated credential `github-azure-editor`, subject `<prefix>:environment:azure-editor`, where `<prefix>` is the one GitHub reports for your repository (see [part C](#c-create-the-deploy-identity)). `main.bicep` gives it **Contributor on the Static Web App only**. |
| Azure resources | Deployment `main` | `main.bicep`: the Static Web App and that role assignment. |
| App settings | On the Static Web App | `RECIPEBOX_AUTH=swa`, `RECIPEBOX_GITHUB_REPO`, `RECIPEBOX_GITHUB_TOKEN`, `RECIPEBOX_BASE_URL`, `RECIPEBOX_PUBLIC_URL` (from `.env.azure`, or else the repository's GitHub Pages address as `https://`), and those of `RECIPEBOX_TITLE`, `RECIPEBOX_AUTH_PROVIDERS`, `RECIPEBOX_ADMIN_ROLE`, `RECIPEBOX_GITHUB_BRANCH`, `RECIPEBOX_GITHUB_DRAFTS_BRANCH`, `RECIPEBOX_GITHUB_PATH` and `RECIPEBOX_API_TOKEN` that are set. The whole list is replaced on every run. |
| Custom domain | `AZURE_CUSTOM_DOMAIN` | Only when set. Attached with CNAME validation after its DNS record is found, and used for `RECIPEBOX_BASE_URL`, `RECIPEBOX_EDITOR_URL` and the invitation once Azure reports it **Ready**. Never detached: the script warns about domains that are attached but not set. |
| Admin invitation | `AZURE_ADMIN_INVITE` | Role `admin` (or `RECIPEBOX_ADMIN_ROLE`), for the editor's address, valid for 7 days. Skipped if that user already has the role. |
| GitHub environment | `azure-editor` | Created only if missing, limited to the `main` branch. An existing environment is left alone. |
| GitHub variables | See [GitHub secrets and variables](#github-secrets-and-variables) | No secrets. When `RECIPEBOX_EDITOR_URL` changes, the script also starts the Pages workflow, so the **Admin login** link follows. |

The deploy identity signs in with OpenID Connect, so it has no password. Entra ID accepts a token from GitHub only for a workflow run in the `azure-editor` environment of your repository.

### 4. Use it

Open the editor's address (the script prints it, and it's the `RECIPEBOX_EDITOR_URL` variable), or click **Admin login** at the bottom of the public site, and sign in. The first request after a break takes a few seconds while the editor starts and downloads the recipes. Then add or edit recipes: each save becomes a draft on GitHub within seconds. Click **Publish** when they're ready. The public site updates about a minute later. See [editing.md](editing.md#on-the-hosted-editor).

If you also edit recipes on your computer, push those changes as usual. The hosted editor picks them up on its next start, or when you click **Publish → Sync from GitHub**.

Code changes deploy themselves: each push to `main` that changes `recipebox/` runs **Deploy editor to Azure**. Changes to `infra/` don't: run the priming script again to deploy them.

### Using your own domain for the editor

The editor can have its own address, such as `edit.recipepicker.example.com`, instead of `*.azurestaticapps.net`. That address then shows in the browser throughout, sign-in included. The Free plan includes up to 2 custom domains, each with a free certificate that Azure renews.

Use a subdomain: Static Web Apps checks it with a CNAME record, and a CNAME can't sit at the root of a domain.

1. **Add a DNS record** where your domain's DNS is hosted:

   | Type | Name | Target |
   | --- | --- | --- |
   | CNAME | `edit.recipepicker` (the name without your zone; some providers want it in full) | The editor's `*.azurestaticapps.net` host name, without `https://` |

   If your DNS provider can proxy traffic, as Cloudflare does with its orange cloud, set this record to **DNS only**: Azure must see the CNAME to validate it and issue the certificate. To check the record: `nslookup -type=CNAME edit.recipepicker.example.com.` (Windows: `Resolve-DnsName edit.recipepicker.example.com -Type CNAME`) shows the `azurestaticapps.net` name.

2. **Add the domain to `.env.azure`:**

   ```bash
   AZURE_CUSTOM_DOMAIN='edit.recipepicker.example.com'
   ```

3. **Run the priming script again.** It:
   * checks the CNAME record first. If it's missing or wrong, the script prints the record to add and stops, having changed nothing. `--dry-run` shows the same check;
   * attaches the domain to the Static Web App, and waits up to 15 minutes while Azure validates it and issues the certificate. If it isn't ready by then, the script keeps the `azurestaticapps.net` address for this run: run it again later;
   * once the domain is ready, makes it the editor's address: the `RECIPEBOX_BASE_URL` app setting, the `RECIPEBOX_EDITOR_URL` variable and admin invitations;
   * starts the **Publish recipes** workflow, so the public site's **Admin login** link points to the new address.

4. **Sign in at the new address:** sign out of the editor, then click **Admin login** on the public site. If the editor says your account isn't allowed, see [Troubleshooting](#troubleshooting).

The `azurestaticapps.net` address keeps working. To send it to your domain too, open the Static Web App's **Settings → Custom domains**, select your domain, and choose **Set default**, if your plan offers it.

**By hand**, without the scripts, after step 1:

1. In the Static Web App, open **Settings → Custom domains → Add → Custom domain on other DNS**. Enter the domain, keep **CNAME** validation, and click **Add**. Wait until its status is **Ready**.
2. Under **Settings → Environment variables**, set `RECIPEBOX_BASE_URL` to `https://` and your domain, then click **Apply**.
3. In the repository, set the variable `RECIPEBOX_EDITOR_URL` to the same address (see [part H](#h-set-the-repository-variables)), then run **Publish recipes** from the **Actions** tab.
4. Add `AZURE_CUSTOM_DOMAIN` to `.env.azure` too, or the next priming run puts the old address back.

**Command line**, the same steps:

```bash
DOMAIN=edit.recipepicker.example.com
az staticwebapp hostname set --name $APP --resource-group $RG --hostname $DOMAIN --no-wait
az staticwebapp hostname show --name $APP --resource-group $RG --hostname $DOMAIN \
  --query status -o tsv                        # repeat until it says Ready
gh variable set RECIPEBOX_EDITOR_URL --repo $REPO --body "https://$DOMAIN"
gh workflow run pages.yml --repo $REPO --ref main
```

Set `RECIPEBOX_BASE_URL` in the portal: `az staticwebapp appsettings set` prints every setting's value, the GitHub token included.

To stop using the domain, remove `AZURE_CUSTOM_DOMAIN` from `.env.azure` and run the priming script: the editor goes back to its `azurestaticapps.net` address. The script doesn't detach the domain. It warns and prints the command to do so: `az staticwebapp hostname delete --name $APP --resource-group $RG --hostname $DOMAIN --yes`. Then delete the DNS record.

### Priming by hand

This does what the priming scripts do, in the [Azure portal](https://portal.azure.com) and on the GitHub website. Use it to see what each step creates, or when you can't install the tools. Do steps 1 and 2 above first. Then work through the parts below in order. Each part ends with how to check it worked.

Each part also has a **Command line** block, with the `az` or `gh` commands for the same step. They're the commands the priming scripts run, so you can follow along, or run one step at a time. They use shell variables set in part A, so run them all in one Bash session, from the repository root.

Keep a note open as you go. You'll copy four IDs into it, all GUIDs like `00000000-0000-0000-0000-000000000000`:

| ID | Copied in | Used in |
| --- | --- | --- |
| Tenant ID | A | H, as `AZURE_TENANT_ID` |
| Subscription ID | A | H, as `AZURE_SUBSCRIPTION_ID` |
| `recipebox-deploy` Application (client) ID | C, step 3 | H, as `AZURE_CLIENT_ID` |
| `recipebox-deploy` object ID | C, step 4 | D, for the role assignment |

The object ID in C step 4 comes from **Enterprise applications**, not from the app registration's **Overview**. The **Object ID** on the Overview page belongs to the app registration, and Azure rejects it in role assignments. These IDs aren't secrets, so an ordinary note is fine. Don't paste the GitHub token into it.

> **Shortcut:** [Azure Cloud Shell](https://learn.microsoft.com/azure/cloud-shell/overview) (the `>_` button at the top of the portal) runs in your browser and has `az`, `gh` and `git` already installed. You can clone your repository there, upload `.env.azure`, and run `infra/prime.sh`.

The portal changes its labels from time to time. If a button has moved, look for the same words nearby.

#### A. Find your IDs

| Note it as | Where |
| --- | --- |
| Tenant ID | **Microsoft Entra ID → Overview → Tenant ID** |
| Subscription ID | **Subscriptions →** your subscription **→ Subscription ID** |

**Command line:**

```bash
az login
set -a; . ./.env.azure; set +a                 # load .env.azure into this shell
APP=$AZURE_STATIC_WEB_APP; REPO=$RECIPEBOX_GITHUB_REPO; RG=${AZURE_RESOURCE_GROUP:-rg-$APP}
TENANT_ID=$(az account show --query tenantId -o tsv)
SUBSCRIPTION_ID=$(az account show --query id -o tsv)
echo "tenant $TENANT_ID, subscription $SUBSCRIPTION_ID"
```

#### B. Create the resource group

1. Open **Resource groups → Create**.
2. Choose your subscription. Name the group `rg-<app name>`, for example `rg-my-recipes`, and choose a region such as **East US 2**.
3. Click **Review + create**, then **Create**.

You must be **Owner** of the subscription, or of this group, for part D. If someone else creates the group, ask them to make you Owner of it under **Access control (IAM)**.

**Command line:**

```bash
az group create --name $RG --location eastus2
```

#### C. Create the deploy identity

1. Open **Microsoft Entra ID → App registrations → New registration**.
2. Name it `recipebox-deploy`. Under **Supported account types**, choose **Accounts in this organizational directory only**. Leave **Redirect URI** empty, then click **Register**.
3. On the app's **Overview**, note the **Application (client) ID**.
4. Note the identity's **object ID**. Click the link next to **Managed application in local directory**, which opens the app under **Enterprise applications**, and copy the **Object ID** shown there. This is the service principal's object ID. The portal creates the service principal when you register the app.
5. Find the subject your repository's tokens carry. Open `https://api.github.com/repos/<owner>/<repo>/actions/oidc/customization/sub` in a browser (for a private repository, use the command below) and copy `sub_claim_prefix`. Repositories created since July 2026, and older ones that opted in, use GitHub's immutable form with the account and repository IDs, such as `repo:octo-org@123456/recipepicker@456789`. Others use `repo:<owner>/<repo>`. Add `:environment:azure-editor` to get the subject.
6. Back in the app registration, open **Certificates & secrets → Federated credentials → Add credential**:
   * **Federated credential scenario:** **Other issuer**. (The **GitHub Actions deploying Azure resources** scenario builds the subject from names, which is wrong for a repository with immutable subjects.)
   * **Issuer:** `https://token.actions.githubusercontent.com`.
   * **Type:** **Explicit subject identifier**. **Value:** the subject from step 5.
   * **Name:** `github-azure-editor`. Leave the audience as `api://AzureADTokenExchange`.
   * Click **Add**.

**Check:** the credential's subject matches step 5 exactly, including upper and lower case.

Don't create a client secret. The identity signs in with the federated credential and has no password.

**Command line:** unlike the portal, `az ad app create` doesn't create the service principal, so `az ad sp create` does that. Its output is the object ID that part D needs.

```bash
PREFIX=$(gh api repos/$REPO/actions/oidc/customization/sub --jq .sub_claim_prefix)
echo "$PREFIX"                                 # e.g. repo:octo-org@123456/recipepicker@456789
DEPLOY_CLIENT=$(az ad app create --display-name recipebox-deploy --sign-in-audience AzureADMyOrg --query appId -o tsv)
DEPLOY_OBJECT=$(az ad sp create --id $DEPLOY_CLIENT --query id -o tsv)
az ad app federated-credential create --id $DEPLOY_CLIENT --parameters '{
  "name": "github-azure-editor",
  "issuer": "https://token.actions.githubusercontent.com",
  "subject": "'"$PREFIX"':environment:azure-editor",
  "audiences": ["api://AzureADTokenExchange"]}'

# Check: prints the subject
az ad app federated-credential list --id $DEPLOY_CLIENT --query "[].subject" -o tsv
```

If `az ad sp create` says the app doesn't exist, wait a few seconds and run it again: a new app registration takes a moment to reach every part of Entra ID.

#### D. Create the Static Web App

1. Open **Static Web Apps → Create**.
2. Choose your subscription and the resource group from part B. Enter the name (`AZURE_STATIC_WEB_APP`).
3. **Plan type:** **Free**. **Source:** **Other**, because GitHub Actions deploys with the Static Web Apps CLI, not through a portal connection. Choose a region from [Free plan limits](#free-plan-limits) if asked.
4. Click **Review + create**, then **Create**.
5. Open the new Static Web App and note its **URL** on the **Overview**.
6. Give the deploy identity access: in the Static Web App, open **Access control (IAM) → Add → Add role assignment**. On the **Privileged administrator roles** tab, choose **Contributor**, then **Next**. Click **Select members**, search for `recipebox-deploy`, select it, and click **Review + assign** twice.

**Check:** under the Static Web App's **Access control (IAM) → Role assignments**, `recipebox-deploy` has **Contributor**. It must be on the Static Web App, not on the resource group.

**Command line:** `az` deploys `main.bicep`, which does both steps. The parameters come from `.env.azure` through [`infra/main.bicepparam`](../infra/main.bicepparam). Only the object ID needs exporting. The deployment is named `main`.

```bash
export AZURE_DEPLOY_OBJECT_ID=$DEPLOY_OBJECT
az deployment group what-if --resource-group $RG --name main --parameters infra/main.bicepparam
az deployment group create --resource-group $RG --name main --parameters infra/main.bicepparam
HOST=$(az staticwebapp show --name $APP --resource-group $RG --query defaultHostname -o tsv)
echo "https://$HOST"
```

#### E. Set the app settings

1. In the Static Web App, open **Settings → Environment variables**, with **Production** selected.
2. Add each setting, then click **Apply**:

   | Name | Value |
   | --- | --- |
   | `RECIPEBOX_AUTH` | `swa` |
   | `RECIPEBOX_GITHUB_REPO` | `RECIPEBOX_GITHUB_REPO` from `.env.azure` |
   | `RECIPEBOX_GITHUB_TOKEN` | The token from step 1 |
   | `RECIPEBOX_BASE_URL` | The URL from part D |
   | `RECIPEBOX_PUBLIC_URL` | The public site's address, such as `https://recipes.example.com` (your repository's **Settings → Pages** shows it), without a final `/` |
   | `RECIPEBOX_TITLE`, `RECIPEBOX_AUTH_PROVIDERS`, `RECIPEBOX_ADMIN_ROLE`, `RECIPEBOX_API_TOKEN`, … | Only those you set in `.env.azure` |

**Check:** the list shows the settings. Values are hidden until you click **Show values**.

**Command line:** the scripts send the whole list as a file, so the token never appears on a command line. `az rest` replaces every setting.

```bash
SITE_ID=$(az staticwebapp show --name $APP --resource-group $RG --query id -o tsv)
export HOST                                    # the snippet below reads it from the environment
# The public site: from .env.azure, or else your GitHub Pages address, as https
export RECIPEBOX_PUBLIC_URL=${RECIPEBOX_PUBLIC_URL:-$(gh api repos/$REPO/pages --jq .html_url | sed 's#^http://#https://#; s#/$##')}
BODY=$(umask 077 && mktemp)
python - "$BODY" <<'PY'
import json, os, sys
names = ["RECIPEBOX_GITHUB_REPO", "RECIPEBOX_GITHUB_TOKEN", "RECIPEBOX_TITLE", "RECIPEBOX_AUTH_PROVIDERS",
         "RECIPEBOX_ADMIN_ROLE", "RECIPEBOX_GITHUB_BRANCH", "RECIPEBOX_GITHUB_DRAFTS_BRANCH",
         "RECIPEBOX_GITHUB_PATH", "RECIPEBOX_API_TOKEN", "RECIPEBOX_PUBLIC_URL"]
props = {"RECIPEBOX_AUTH": "swa", "RECIPEBOX_BASE_URL": "https://" + os.environ["HOST"]}
props.update({n: os.environ[n] for n in names if os.environ.get(n)})
json.dump({"properties": props}, open(sys.argv[1], "w"))
PY
az rest --method put --url "https://management.azure.com$SITE_ID/config/appsettings?api-version=2024-04-01" \
  --body "@$BODY" -o none
rm -f "$BODY"

# Check: lists the names (not the values)
az staticwebapp appsettings list --name $APP --resource-group $RG --query "keys(properties)" -o tsv
```

#### F. Invite yourself as admin

1. In the Static Web App, open **Settings → Role management → Invite**.
2. **Authorization provider:** **GitHub** (or **Microsoft Entra ID** for `aad`). **Invitee details:** your GitHub user name (or email address). **Domain:** the address from part D. **Role:** `admin`. **Invitation expiration:** up to 168 hours.
3. Click **Generate**, then open the link, signed in as that user, and accept.

**Check:** **Role management** lists you with the roles `admin`, `anonymous` and `authenticated`.

**Command line:**

```bash
az staticwebapp users invite --name $APP --resource-group $RG --authentication-provider GitHub \
  --user-details "$(gh api user --jq .login)" --roles admin --domain $HOST \
  --invitation-expiration-in-hours 168 --query invitationUrl -o tsv
```

#### G. Create the GitHub environment

In your repository, open **Settings → Environments → New environment**:

1. Enter `azure-editor` and click **Configure environment**.
2. Under **Deployment branches and tags**, choose **Selected branches and tags**. Click **Add deployment branch or tag rule**, enter `main`, and click **Add rule**.
3. Optional: tick **Required reviewers** and add yourself. Each code deploy then waits for your approval.
4. Click **Save protection rules**.

The name must match exactly: the federated credential from part C trusts only this environment.

**Command line:** the GitHub CLI has no command for environments, so these call the GitHub REST API through `gh api`. Run them only if the environment doesn't exist yet: the `PUT` replaces an existing environment's protection rules.

```bash
gh auth login                                  # once, if gh isn't signed in
echo '{"deployment_branch_policy": {"protected_branches": false, "custom_branch_policies": true}}' |
  gh api --method PUT repos/$REPO/environments/azure-editor --input -
gh api --method POST repos/$REPO/environments/azure-editor/deployment-branch-policies -f name=main -f type=branch

# Check
gh api repos/$REPO/environments --jq '.environments[].name'
```

#### H. Set the repository variables

Open **Settings → Secrets and variables → Actions → Variables** and click **New repository variable** for each of these. Add no secrets.

| Name | Value |
| --- | --- |
| `AZURE_STATIC_WEB_APP` | The app name |
| `AZURE_RESOURCE_GROUP` | `rg-<app name>` |
| `AZURE_TENANT_ID` | Tenant ID from part A |
| `AZURE_SUBSCRIPTION_ID` | Subscription ID from part A |
| `AZURE_CLIENT_ID` | Application (client) ID of `recipebox-deploy` |
| `RECIPEBOX_EDITOR_URL` | The URL from part D |
| `RECIPEBOX_AUTH_PROVIDERS` | Only if you set it in `.env.azure`, with the same value |

**Command line:**

```bash
gh variable set AZURE_STATIC_WEB_APP  --repo $REPO --body "$APP"
gh variable set AZURE_RESOURCE_GROUP  --repo $REPO --body "$RG"
gh variable set AZURE_TENANT_ID       --repo $REPO --body "$TENANT_ID"
gh variable set AZURE_SUBSCRIPTION_ID --repo $REPO --body "$SUBSCRIPTION_ID"
gh variable set AZURE_CLIENT_ID       --repo $REPO --body "$DEPLOY_CLIENT"
gh variable set RECIPEBOX_EDITOR_URL  --repo $REPO --body "https://$HOST"
if [ -n "$RECIPEBOX_AUTH_PROVIDERS" ]; then
  gh variable set RECIPEBOX_AUTH_PROVIDERS --repo $REPO --body "$RECIPEBOX_AUTH_PROVIDERS"
fi

# Check
gh variable list --repo $REPO
```

#### I. Deploy the code

Open the **Actions** tab, choose **Deploy editor to Azure**, click **Run workflow**, keep **main**, and click **Run workflow**. When it has finished, continue with [step 4](#4-use-it), and run **Publish recipes** once so the public site gets its **Admin login** link. For your own domain, see [Using your own domain for the editor](#using-your-own-domain-for-the-editor).

**Command line:**

```bash
gh workflow run azure-editor.yml --repo $REPO --ref main
gh run watch --repo $REPO                      # pick the run to follow it
```

When you're done, close the shell, or run `unset RECIPEBOX_GITHUB_TOKEN RECIPEBOX_API_TOKEN`: part A loaded every value from `.env.azure` into it.

### Changing a setting or the token

Put the new value in `.env.azure` and run the priming script again. It replaces the editor's whole settings list with what's in the file, so the file must hold the GitHub token every time.

For a one-off change, edit it in the portal under the Static Web App's **Settings → Environment variables**, then click **Apply**. Make the same change in `.env.azure` too, or the next priming run puts the old value back. Avoid `az staticwebapp appsettings set` for the token: it puts the secret on the command line and in your shell history.

### Who may edit

Static Web Apps signs people in, and the editor lets in only those with the `admin` role. To add or remove an admin, see [Signing in to the hosted editor](authentication.md#signing-in-to-the-hosted-editor).

### Troubleshooting

* **Logs:** the Function's logs go to Application Insights, if you turn it on for the Static Web App under **Settings → Application Insights**. Deploy logs are in the **Deploy editor to Azure** run in the **Actions** tab.
* **"You're signed in as … which isn't allowed to edit recipes":** that account doesn't have the `admin` role. Invite it (see [Who may edit](#who-may-edit)), or sign out and sign in with the invited account. An invitation only counts once its link has been opened and accepted.
* **The invitation link expired:** run the priming script again. It invites again when the user doesn't have the role yet.
* **"GitHub rejected the token" or "isn't allowed":** the token expired, or it lacks *Contents: Read and write* on this repository. See [Changing a setting or the token](#changing-a-setting-or-the-token).
* **The status in the top bar says "Draft not saved":** the editor couldn't commit to the `drafts` branch. Hover over it for the reason, then click **Retry**. Your edit is still on the editor until it stops, so don't close the tab until the draft is saved.
* **`Cross-site request refused`:** the request came from another site. If you see it in the editor itself, check that the page's address is the editor's own (the `azurestaticapps.net` address or your custom domain), and that a browser extension isn't removing the `Origin` header.
* **`The write API is off: set RECIPEBOX_API_TOKEN to use it`:** the hosted REST API is read-only until you add `RECIPEBOX_API_TOKEN` to `.env.azure` and run the priming script again.
* **`500 Backend call failure`:** a request ran into the 45-second limit, or the Function failed to start. Try again. If it keeps happening, check the logs.
* **The first request is slow:** the editor was stopped while idle (see the limits above).
* **`AADSTS700213: No matching federated identity record found`** in the deploy workflow: the subject in GitHub's token doesn't match the identity's federated credential. The log shows the subject GitHub sent (`subject claim - repo:...`). Common causes: the repository was renamed or transferred, or it switched to GitHub's immutable subjects (`repo:owner@123/name@456`). Check `RECIPEBOX_GITHUB_REPO` in `.env.azure`, then run the priming script again: it reads the subject format from GitHub and corrects the credential. Without `gh` signed in, it can read the format only for a public repository.
* **The deploy workflow fails at "Deploy" with an authorization error:** the deploy identity lacks Contributor on the Static Web App, so it can't read the deployment token. Run the priming script again.
* **`Add the DNS record above … Nothing was changed`:** `AZURE_CUSTOM_DOMAIN` is set, but the domain isn't a CNAME for the editor's `azurestaticapps.net` host name yet. Add the record the script printed, wait until `nslookup` shows it (new records can take a few minutes, sometimes longer), and run the script again. A record proxied by Cloudflare doesn't show as a CNAME: set it to **DNS only**.
* **The custom domain stays "Validating", or fails:** Azure can't see the CNAME record. Check it as above, then run the priming script again: it retries a failed domain. Until the domain is ready, the editor stays at its `azurestaticapps.net` address.
* **"Isn't allowed to edit recipes" after moving to your own domain:** sign out (`/.auth/logout`) and sign in again at the new address. If that doesn't help, invite the account again for the new domain (see [Adding an admin](authentication.md#adding-an-admin), with your domain as **Domain**), and accept the invitation.
* **The editor's address sends you to the public site:** you aren't signed in as admin there. Use **Admin login** on the public site, or open `/login/` at the editor's address. Pages for editing, such as `/new/` and `/publish/`, send you to sign in instead.
* **`AZURE_LOCATION is … but Static Web Apps is only offered in …`:** pick a region from [Free plan limits](#free-plan-limits). An existing resource group can be in any region; only the Static Web App's region is limited.

## Running the editor on another server

The editor is an ordinary FastAPI app, so other hosts work too. If you run it somewhere public:
* put it behind HTTPS and set `RECIPEBOX_BASE_URL` to its `https://` address;
* set a strong `RECIPEBOX_SECRET_KEY`, a login method, and `RECIPEBOX_API_TOKEN` to protect the write API;
* set `RECIPEBOX_PROXY_HOPS` to the number of reverse proxies in front of it. Until a password or Entra ID is set, the default `admin` / `admin` login works from localhost, and a proxy on the same machine makes every visitor look like localhost: set a password first, or `RECIPEBOX_ALLOW_DEFAULT_LOGIN=false`;
* set `RECIPEBOX_GITHUB_REPO` and `RECIPEBOX_GITHUB_TOKEN` so Save and Publish go to GitHub, unless the server has a git clone it can push from. Its working copy then defaults to a temporary folder, rebuilt from GitHub at every start.

To turn the editor off completely, for example on a read-only mirror, set `RECIPEBOX_READONLY=1`.
