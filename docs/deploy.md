# Deployment

Recipe Box is deployed in two parts. For the reasons behind the split, see [architecture.md](architecture.md).

| Part | What it is | Where | Required? |
| --- | --- | --- | --- |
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
| --- | --- | --- |
| `RECIPEBOX_TITLE` | Your site's name, e.g. `Mia's Kitchen` | No. Without it, the site is called "Recipe Picker". Use the same name as in your `.env`. |
| `RECIPEBOX_EDITOR_URL` | Address of your hosted editor, e.g. `https://my-recipes.azurewebsites.net` | Only with the [Azure editor](#editor-on-azure-app-service). Adds an **Admin login** link to the public site's footer. |
| `AZURE_WEBAPP_NAME`, `AZURE_RESOURCE_GROUP`, `AZURE_CLIENT_ID`, `AZURE_INFRA_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID`, `AZURE_DEPLOY_OBJECT_ID`, `AZURE_ADMIN_OBJECT_ID` | Set by [`infra/prime.sh`](#3-prime-azure-and-github) | Only with the Azure editor. Without `AZURE_WEBAPP_NAME`, the Azure workflows do nothing. |
| `AZURE_DEPLOY_INFRA` | `true` | Only with the Azure editor. Lets the [infrastructure workflow](#4-let-github-actions-deploy-changes) deploy changes to `infra/`. Priming sets it; set it to `false` to stop those deploys. |
| `AZURE_APP_SERVICE_SKU`, `RECIPEBOX_PASSWORD_LOGIN`, `RECIPEBOX_ENTRA_TENANT_ID`, `RECIPEBOX_ENTRA_CLIENT_ID`, `RECIPEBOX_ENTRA_ADMINS` | Copied from `.env.azure` by priming | No. The infrastructure workflow passes them to `main.bicep`, so it deploys the same settings as priming. |

**Secrets tab:** add nothing. The workflow publishes with the token GitHub gives every workflow run, and the site's address comes from your Pages settings, including a custom domain. The Azure workflows sign in to Azure with OpenID Connect, so they need no secret either. The Azure IDs above are identifiers, not passwords.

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
| --- | --- |
| App Service plan (Linux, F1) | The free compute the editor runs on. |
| Web app | Python 3.12, the startup command, HTTPS only, and a managed identity: an Azure identity for the app itself, with no password to store. |
| Key Vault | Holds the editor's secrets. The app settings only point to them, through [Key Vault references](https://learn.microsoft.com/azure/app-service/app-service-key-vault-references). |

**Key Vault is a service in Azure, not a file on your computer.** It's a resource in your resource group, like the web app. When you deploy, `az` sends the secrets over HTTPS to Azure, which stores them in the vault. Nothing is written to your folder. The only local copy is your `.env.azure` file, which you can delete once the vault holds the secrets (keep it if you'll change secrets with the priming script). The Azure CLI's own folder, `~/.azure` (`%USERPROFILE%\.azure` on Windows), holds your `az login` sign-in, not these secrets. You can see the vault in the portal under your resource group, with its secrets under **Objects → Secrets**.
| Role assignments | The app may read the secrets. You may manage them, and the GitHub code deploy identity may deploy to this one app. |
| App settings | Every setting the editor needs. A Bicep deploy replaces the whole list, so add any extra settings through the template's `extraAppSettings` parameter, not in the portal. |

The parameters come from environment variables (see [`infra/main.bicepparam`](../infra/main.bicepparam)), so no value is written into a file in the repository. Code isn't part of it: GitHub Actions deploys the code.

Setting it up takes one run of a script: [`infra/prime.sh`](../infra/prime.sh) for Bash, or [`infra/prime.ps1`](../infra/prime.ps1) for PowerShell. After that, GitHub Actions deploys every change:

| Who | When | What |
| --- | --- | --- |
| You, with the priming script | Once, and whenever you change a secret | The parts that need your own rights: the resource group, two deploy identities for GitHub Actions, the first deploy with the secrets, and the GitHub settings. |
| `.github/workflows/azure-infra.yml` | Each push to `main` that changes `infra/`, when `AZURE_DEPLOY_INFRA` is `true` | Deploys `main.bicep`, without secrets. |
| `.github/workflows/azure-editor.yml` | Each push to `main` that changes the code | Tests the app and deploys it. |

You'll need:
* the [Azure CLI](https://learn.microsoft.com/cli/azure/install-azure-cli), signed in with `az login` as **Owner** of the subscription or resource group, as an account that created the subscription is;
* Bash for `prime.sh` (on Windows, Git Bash or WSL), or PowerShell for `prime.ps1` (Windows PowerShell 5.1 or PowerShell 7);
* optionally the [GitHub CLI](https://cli.github.com/), signed in with `gh auth login` with admin rights on your repository. Without it, the script prints the GitHub settings for you to enter.

The Ansible role `recipepicker_editor` can prime instead of the scripts. See [ansible.md](ansible.md).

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

The app name must be globally unique. Optional values:

| Variable | Default | Purpose |
| --- | --- | --- |
| `AZURE_LOCATION` | `eastus` | Region for a new resource group. |
| `AZURE_RESOURCE_GROUP` | `rg-<app name>` | Resource group to deploy into. |
| `AZURE_SUBSCRIPTION_ID` | Your current `az` subscription | Subscription to use. |
| `AZURE_APP_SERVICE_SKU` | `F1` | `B1` adds Always On and custom domains. |
| `AZURE_DEPLOY_INFRA` | `true` | Set to `false` to keep deploying infrastructure changes yourself. |

To sign in with Microsoft Entra ID instead of, or as well as, a password, follow [Signing in with Microsoft Entra ID](authentication.md#signing-in-with-microsoft-entra-id). Register `https://<name>.azurewebsites.net/auth/entra/callback` as the redirect URI, and add `RECIPEBOX_ENTRA_TENANT_ID`, `RECIPEBOX_ENTRA_CLIENT_ID`, `RECIPEBOX_ENTRA_CLIENT_SECRET` and optionally `RECIPEBOX_ENTRA_ADMINS` to `.env.azure`. `msal` is installed on Azure automatically. To turn password login off, add `RECIPEBOX_PASSWORD_LOGIN='false'`.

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

The script finds what already exists and creates only what's missing, so you can run it again at any time. It stops before creating anything if a secret the first deploy needs is missing from `.env.azure`. Before deploying, it shows Azure's `what-if` list of changes and asks you to confirm. Pass `--yes` to skip the question, or `--no-github` to set up GitHub by hand.

When it's done, the code deploy starts in the **Actions** tab. Once it has finished, run **Publish recipes** once so the public site gets its **Admin login** link.

#### What priming creates

`prime.sh`, `prime.ps1`, the Ansible role and [Priming by hand](#priming-by-hand) all create these. If you change one of them, update the others to match this table.

| Item | Name | Details |
| --- | --- | --- |
| Resource group | `rg-<app name>` | In `AZURE_LOCATION`. |
| Code deploy identity | App registration `recipebox-deploy` | Federated credential `github-azure-editor`, subject `repo:<owner>/<repo>:environment:azure-editor`. `main.bicep` gives it **Contributor on the web app only**. |
| Infrastructure deploy identity | App registration `recipebox-infra` | Federated credential `github-azure-infra`, subject `repo:<owner>/<repo>:environment:azure-infra`. On the resource group: **Contributor**, and **Role Based Access Control Administrator** limited by a condition to the three roles `main.bicep` assigns (Key Vault Secrets User, Key Vault Secrets Officer, Contributor). It can't grant itself or anyone else Owner. |
| Azure resources | Deployment `main` | `main.bicep`, with the secrets from `.env.azure`. You get **Key Vault Secrets Officer** on the vault. |
| GitHub environments | `azure-editor`, `azure-infra` | Created only if missing, each limited to the `main` branch. Existing environments are left alone. |
| GitHub variables | See [GitHub secrets and variables](#github-secrets-and-variables) | No secrets. |

Both identities sign in with OpenID Connect, so neither has a password. Entra ID accepts a token from GitHub only for a workflow run in the matching environment of your repository. The infrastructure identity can change everything in the resource group, so consider adding **required reviewers** under **Settings → Environments → azure-infra**. Each infrastructure deploy then waits for your approval.

### 4. Let GitHub Actions deploy changes

From now on, push changes to `main`:
* **Changes to `infra/`** run **Deploy editor infrastructure to Azure** (`azure-infra.yml`). It previews the changes with `what-if`, then deploys. To preview without deploying, run it from the **Actions** tab with **Only preview the changes** checked.
* **Changes to the code** run **Deploy editor to Azure** (`azure-editor.yml`), as before.

The infrastructure workflow passes no secrets, so the ones in Key Vault stay as they are. It takes the settings from the repository variables, so to change, say, the plan, update `AZURE_APP_SERVICE_SKU` under **Settings → Secrets and variables → Actions → Variables**, then run the workflow. Updating `.env.azure` and running `infra/prime.sh` again works too.

To keep deploying infrastructure yourself, set `AZURE_DEPLOY_INFRA` to `false`. The workflow then does nothing.

### 5. Use it

Open `https://<name>.azurewebsites.net/login/`, or click **Admin login** at the bottom of the public site. The first start downloads all recipes from GitHub, which takes a few seconds. Then add or edit recipes and click **Publish**. The public site updates about a minute later.

If you also edit recipes on your computer, push those changes as usual. The Azure editor picks them up on its next start, or when you click **Publish → Sync from GitHub**.

### Priming by hand

This does what the priming scripts do, in the [Azure portal](https://portal.azure.com) and on the GitHub website. Use it to see what each step creates, or when you can't install the tools. Do steps 1 and 2 above first. Then work through the parts below in order. Each part ends with how to check it worked.

Each part also has a **Command line** block, with the `az` or `gh` commands for the same step. They're the commands the priming scripts run, so you can follow along, or run one step at a time. They use shell variables set in part A, so run them all in one Bash session, from the repository root.

Keep a note open as you go. You'll copy six IDs into it, all GUIDs like `00000000-0000-0000-0000-000000000000`, and paste them in parts E and G:

| ID | Copied in | Used in |
| --- | --- | --- |
| Tenant ID | A | G, as `AZURE_TENANT_ID` |
| Subscription ID | A | G, as `AZURE_SUBSCRIPTION_ID` |
| Your object ID | A | E, as **Admin Principal Id**; G, as `AZURE_ADMIN_OBJECT_ID` |
| `recipebox-deploy` Application (client) ID | C, step 3 | G, as `AZURE_CLIENT_ID` |
| `recipebox-deploy` object ID | C, step 4 | E, as **Deploy Principal Id**; G, as `AZURE_DEPLOY_OBJECT_ID` |
| `recipebox-infra` Application (client) ID | C, step 3 | G, as `AZURE_INFRA_CLIENT_ID` |

You don't need the object ID of `recipebox-infra`, because part D finds it by name. Label each ID, especially the two client IDs. Mixing them up gives each workflow the wrong identity, and `azure/login` then fails with AADSTS700213.

The two object IDs in C step 4 come from **Enterprise applications**, not from the app registration's **Overview**. The **Object ID** on the Overview page belongs to the app registration, and Azure rejects it in role assignments.

These IDs aren't secrets, so an ordinary note is fine. Don't paste the values from `.env.azure` into it.

> **Shortcut:** [Azure Cloud Shell](https://learn.microsoft.com/azure/cloud-shell/overview) (the `>_` button at the top of the portal) runs in your browser and has `az`, `gh` and `git` already installed. You can clone your repository there, upload `.env.azure`, and run `infra/prime.sh`.

The portal changes its labels from time to time. If a button has moved, look for the same words nearby.

#### A. Find your IDs

| Note it as | Where |
| --- | --- |
| Tenant ID | **Microsoft Entra ID → Overview → Tenant ID** |
| Subscription ID | **Subscriptions →** your subscription **→ Subscription ID** |
| Your object ID | **Microsoft Entra ID → Users →** your account **→ Object ID** |

**Command line:**

```bash
az login
set -a; . ./.env.azure; set +a                 # load .env.azure into this shell
APP=$AZURE_WEBAPP_NAME; REPO=$RECIPEBOX_GITHUB_REPO; RG=rg-$APP
TENANT_ID=$(az account show --query tenantId -o tsv)
SUBSCRIPTION_ID=$(az account show --query id -o tsv)
ADMIN_OBJECT_ID=$(az ad signed-in-user show --query id -o tsv)
echo "tenant $TENANT_ID, subscription $SUBSCRIPTION_ID, you $ADMIN_OBJECT_ID"
```

#### B. Create the resource group

1. Open **Resource groups → Create**.
2. Choose your subscription. Name the group `rg-<app name>`, for example `rg-my-recipes`, and choose a region such as **East US**.
3. Click **Review + create**, then **Create**.

You must be **Owner** of the subscription, or of this group, for part D. If someone else creates the group, ask them to make you Owner of it under **Access control (IAM)**.

**Command line:**

```bash
az group create --name $RG --location eastus
```

#### C. Create the two deploy identities

Do this twice: first for the code deploy, then for the infrastructure deploy.

| | Code deploy | Infrastructure deploy |
| --- | --- | --- |
| Name | `recipebox-deploy` | `recipebox-infra` |
| GitHub environment | `azure-editor` | `azure-infra` |
| Credential name | `github-azure-editor` | `github-azure-infra` |

1. Open **Microsoft Entra ID → App registrations → New registration**.
2. Enter the **Name**. Under **Supported account types**, choose **Accounts in this organizational directory only**. Leave **Redirect URI** empty, then click **Register**.
3. On the app's **Overview**, note the **Application (client) ID**.
4. Note the identity's **object ID**. Click the link next to **Managed application in local directory**, which opens the app under **Enterprise applications**, and copy the **Object ID** shown there.

   This is the service principal's object ID. It differs from the **Object ID** on the app registration's own Overview page, and only the service principal's works in parts D and E. The portal creates the service principal when you register the app.
5. Back in the app registration, open **Certificates & secrets → Federated credentials → Add credential**:
   * **Federated credential scenario:** **GitHub Actions deploying Azure resources**.
   * **Organization:** your GitHub user or organization. **Repository:** the repository's name.
   * **Entity type:** **Environment**. **GitHub environment name:** as in the table.
   * **Name:** as in the table. Leave the audience as `api://AzureADTokenExchange`.
   * Click **Add**.

**Check:** the credential's subject reads `repo:<owner>/<repo>:environment:azure-editor` (or `azure-infra`). It must match your repository exactly, including upper and lower case.

Don't create a client secret for either app. They sign in with the federated credential and have no password.

**Command line:** unlike the portal, `az ad app create` doesn't create the service principal, so `az ad sp create` does that. Its output is the object ID that parts D and E need.

```bash
# Code deploy identity
DEPLOY_CLIENT=$(az ad app create --display-name recipebox-deploy --sign-in-audience AzureADMyOrg --query appId -o tsv)
DEPLOY_OBJECT=$(az ad sp create --id $DEPLOY_CLIENT --query id -o tsv)
az ad app federated-credential create --id $DEPLOY_CLIENT --parameters '{
  "name": "github-azure-editor",
  "issuer": "https://token.actions.githubusercontent.com",
  "subject": "repo:'"$REPO"':environment:azure-editor",
  "audiences": ["api://AzureADTokenExchange"]}'

# Infrastructure deploy identity
INFRA_CLIENT=$(az ad app create --display-name recipebox-infra --sign-in-audience AzureADMyOrg --query appId -o tsv)
INFRA_OBJECT=$(az ad sp create --id $INFRA_CLIENT --query id -o tsv)
az ad app federated-credential create --id $INFRA_CLIENT --parameters '{
  "name": "github-azure-infra",
  "issuer": "https://token.actions.githubusercontent.com",
  "subject": "repo:'"$REPO"':environment:azure-infra",
  "audiences": ["api://AzureADTokenExchange"]}'

# Check: each prints its subject
az ad app federated-credential list --id $DEPLOY_CLIENT --query "[].subject" -o tsv
az ad app federated-credential list --id $INFRA_CLIENT --query "[].subject" -o tsv
```

If `az ad sp create` says the app doesn't exist, wait a few seconds and run it again: a new app registration takes a moment to reach every part of Entra ID.

#### D. Give the infrastructure identity its rights

Both roles go on the resource group, to `recipebox-infra` only. The code deploy identity gets its role from the template in part E.

**Contributor**, so it can create and change the resources:

1. Open the resource group, then **Access control (IAM) → Add → Add role assignment**.
2. On the **Privileged administrator roles** tab, choose **Contributor**, then click **Next**.
3. **Assign access to:** **User, group, or service principal**. Click **Select members**, search for `recipebox-infra`, and select it.
4. Click **Review + assign** twice.

**Role Based Access Control Administrator**, limited to the three roles the template assigns, so it can give the web app access to Key Vault without being able to grant anything else:

1. Start a new role assignment the same way, and choose **Role Based Access Control Administrator** on the **Privileged administrator roles** tab.
2. Under **Members**, select `recipebox-infra`.
3. On the **Conditions** tab, choose **Allow user to only assign selected roles to selected principals (fewer privileges)**. Then choose the option to constrain roles, and add exactly these three roles:
   * **Key Vault Secrets User**
   * **Key Vault Secrets Officer**
   * **Contributor**

   If the portal offers a code view (**Open advanced condition editor → Code**), you can paste the condition the scripts use instead:

   ```text
   ((!(ActionMatches{'Microsoft.Authorization/roleAssignments/write'})) OR (@Request[Microsoft.Authorization/roleAssignments:RoleDefinitionId] ForAnyOfAnyValues:GuidEquals {4633458b-17de-408a-b874-0445c86b69e6, b86a8fe4-44ce-4948-aee5-eccb2c155cd7, b24988ac-6180-42a0-ab88-20f7382dd24c})) AND ((!(ActionMatches{'Microsoft.Authorization/roleAssignments/delete'})) OR (@Resource[Microsoft.Authorization/roleAssignments:RoleDefinitionId] ForAnyOfAnyValues:GuidEquals {4633458b-17de-408a-b874-0445c86b69e6, b86a8fe4-44ce-4948-aee5-eccb2c155cd7, b24988ac-6180-42a0-ab88-20f7382dd24c}))
   ```

   It reads: "creating or deleting a role assignment is allowed only when the role is one of these three". The three IDs are Key Vault Secrets User, Key Vault Secrets Officer and Contributor. They're the same in every tenant.
4. Click **Review + assign**.

**Check:** under **Access control (IAM) → Role assignments**, `recipebox-infra` has **Contributor** and **Role Based Access Control Administrator**. The second shows a condition. Don't use **Owner** or **User Access Administrator** instead: either would let the identity grant itself any role.

**Command line:** `set +H` stops interactive Bash from treating the `!` in the condition as a history command.

```bash
set +H
RG_ID=$(az group show --name $RG --query id -o tsv)
ROLES="4633458b-17de-408a-b874-0445c86b69e6, b86a8fe4-44ce-4948-aee5-eccb2c155cd7, b24988ac-6180-42a0-ab88-20f7382dd24c"

az role assignment create --assignee-object-id $INFRA_OBJECT --assignee-principal-type ServicePrincipal \
  --role Contributor --scope $RG_ID

az role assignment create --assignee-object-id $INFRA_OBJECT --assignee-principal-type ServicePrincipal \
  --role "Role Based Access Control Administrator" --scope $RG_ID \
  --description "Recipe Box: may assign only the roles infra/main.bicep uses" \
  --condition-version 2.0 \
  --condition "((!(ActionMatches{'Microsoft.Authorization/roleAssignments/write'})) OR (@Request[Microsoft.Authorization/roleAssignments:RoleDefinitionId] ForAnyOfAnyValues:GuidEquals {$ROLES})) AND ((!(ActionMatches{'Microsoft.Authorization/roleAssignments/delete'})) OR (@Resource[Microsoft.Authorization/roleAssignments:RoleDefinitionId] ForAnyOfAnyValues:GuidEquals {$ROLES}))"

# Check: two roles, the second with its condition
az role assignment list --assignee $INFRA_OBJECT --scope $RG_ID \
  --query "[].{role: roleDefinitionName, condition: condition}" -o table
```

If Azure says the principal doesn't exist, wait a minute and run the command again: a new service principal takes a moment to become visible to role assignments.

#### E. Deploy the Azure resources, with the secrets

The portal deploys ARM templates in JSON, not Bicep, so compile `main.bicep` first:

1. Open the [Bicep Playground](https://aka.ms/bicepdemo). Replace its sample with the contents of [`infra/main.bicep`](../infra/main.bicep), and copy the compiled JSON from the right-hand side. (In VS Code with the Bicep extension, you can instead right-click `main.bicep` and choose **Build ARM Template**.)
2. In the portal, search for **Deploy a custom template**, then click **Build your own template in the editor**. Replace the editor's contents with the JSON, and click **Save**.
3. Choose your subscription and the resource group from part B. Fill in the parameters from `.env.azure` and your note:

   | Parameter | Value |
   | --- | --- |
   | **App Name** | `AZURE_WEBAPP_NAME` |
   | **Github Repo** | `RECIPEBOX_GITHUB_REPO` (`owner/name`) |
   | **Site Title** | `RECIPEBOX_TITLE` |
   | **Sku** | `F1`, or `B1` |
   | **Password Login** | `true`, unless `RECIPEBOX_PASSWORD_LOGIN` is `false` |
   | **Admin Principal Id** | Your object ID from part A |
   | **Deploy Principal Id** | The object ID of `recipebox-deploy` from part C, step 4 |
   | **Admin Password Hash** | `RECIPEBOX_ADMIN_PASSWORD_HASH`, without the surrounding single quotes |
   | **Secret Key** | `RECIPEBOX_SECRET_KEY` |
   | **Api Token** | `RECIPEBOX_API_TOKEN` |
   | **Github Token** | `RECIPEBOX_GITHUB_TOKEN` |
   | **Entra Tenant Id**, **Entra Client Id**, **Entra Admins**, **Entra Client Secret** | Only with Entra ID sign-in; otherwise leave them empty |

   Leave the other parameters at their defaults. The secret fields are hidden as you type, and Azure doesn't show them again.
4. Click **Review + create**, then **Create**. It takes a minute or two.
5. Open the web app (**App Services →** your app) and click **Restart**, so it reads the secrets.

**Check:** the resource group now holds an App Service plan, the web app and a Key Vault. In the Key Vault, **Objects → Secrets** lists `admin-password-hash`, `secret-key`, `api-token` and `github-token`. You can see the list because part E made you Key Vault Secrets Officer.

The portal names this deployment `Microsoft.Template-<date>`, not `main`. The `az deployment group show --name main` command under [Changing a secret](#changing-a-secret) won't find it. Look up the Key Vault's name in the resource group instead.

**Command line:** `az` compiles the Bicep file itself, so there's no JSON step. The parameters come from `.env.azure` through [`infra/main.bicepparam`](../infra/main.bicepparam). Only the two object IDs need exporting. The deployment is named `main`.

```bash
export AZURE_DEPLOY_OBJECT_ID=$DEPLOY_OBJECT AZURE_ADMIN_OBJECT_ID=$ADMIN_OBJECT_ID
az deployment group what-if --resource-group $RG --name main --parameters infra/main.bicepparam
az deployment group create --resource-group $RG --name main --parameters infra/main.bicepparam
az webapp restart --resource-group $RG --name $APP

# Check: lists the four secret names (never their values)
KV=$(az keyvault list --resource-group $RG --query "[0].name" -o tsv)
az keyvault secret list --vault-name $KV --query "[].name" -o tsv
```

The secret check can fail with "Forbidden" for a few minutes after the first deploy, while your new Key Vault Secrets Officer role takes effect.

#### F. Create the GitHub environments

In your repository, open **Settings → Environments → New environment**. Do this for `azure-editor`, then for `azure-infra`:

1. Enter the name and click **Configure environment**.
2. Under **Deployment branches and tags**, choose **Selected branches and tags**. Click **Add deployment branch or tag rule**, enter `main`, and click **Add rule**.
3. Optional, recommended for `azure-infra`: tick **Required reviewers** and add yourself. Each infrastructure deploy then waits for your approval.
4. Click **Save protection rules**.

The names must match exactly: the federated credentials from part C trust only these environments.

**Command line:** the GitHub CLI has no command for environments, so these call the GitHub REST API through `gh api`. Run them only for environments that don't exist yet: the `PUT` replaces an existing environment's protection rules.

```bash
gh auth login                                  # once, if gh isn't signed in

echo '{"deployment_branch_policy": {"protected_branches": false, "custom_branch_policies": true}}' |
  gh api --method PUT repos/$REPO/environments/azure-editor --input -
gh api --method POST repos/$REPO/environments/azure-editor/deployment-branch-policies -f name=main -f type=branch

# azure-infra, with you as required reviewer (leave out "reviewers" to skip that)
echo '{"reviewers": [{"type": "User", "id": '"$(gh api user --jq .id)"'}],
       "deployment_branch_policy": {"protected_branches": false, "custom_branch_policies": true}}' |
  gh api --method PUT repos/$REPO/environments/azure-infra --input -
gh api --method POST repos/$REPO/environments/azure-infra/deployment-branch-policies -f name=main -f type=branch

# Check: lists azure-editor and azure-infra
gh api repos/$REPO/environments --jq '.environments[].name'
```

#### G. Set the repository variables

Open **Settings → Secrets and variables → Actions → Variables** and click **New repository variable** for each of these. Add no secrets.

| Name | Value |
| --- | --- |
| `AZURE_WEBAPP_NAME` | The app name |
| `AZURE_RESOURCE_GROUP` | `rg-<app name>` |
| `AZURE_TENANT_ID` | Tenant ID from part A |
| `AZURE_SUBSCRIPTION_ID` | Subscription ID from part A |
| `AZURE_CLIENT_ID` | Application (client) ID of `recipebox-deploy` |
| `AZURE_INFRA_CLIENT_ID` | Application (client) ID of `recipebox-infra` |
| `AZURE_DEPLOY_OBJECT_ID` | Object ID of `recipebox-deploy` from part C, step 4 |
| `AZURE_ADMIN_OBJECT_ID` | Your object ID from part A |
| `AZURE_DEPLOY_INFRA` | `true` |
| `RECIPEBOX_EDITOR_URL` | `https://<app name>.azurewebsites.net` |
| `RECIPEBOX_TITLE`, `AZURE_APP_SERVICE_SKU`, `RECIPEBOX_PASSWORD_LOGIN`, `RECIPEBOX_ENTRA_TENANT_ID`, `RECIPEBOX_ENTRA_CLIENT_ID`, `RECIPEBOX_ENTRA_ADMINS` | Only the ones you set in part E, with the same values |

**Command line:**

```bash
gh variable set AZURE_WEBAPP_NAME      --repo $REPO --body "$APP"
gh variable set AZURE_RESOURCE_GROUP   --repo $REPO --body "$RG"
gh variable set AZURE_TENANT_ID        --repo $REPO --body "$TENANT_ID"
gh variable set AZURE_SUBSCRIPTION_ID  --repo $REPO --body "$SUBSCRIPTION_ID"
gh variable set AZURE_CLIENT_ID        --repo $REPO --body "$DEPLOY_CLIENT"
gh variable set AZURE_INFRA_CLIENT_ID  --repo $REPO --body "$INFRA_CLIENT"
gh variable set AZURE_DEPLOY_OBJECT_ID --repo $REPO --body "$DEPLOY_OBJECT"
gh variable set AZURE_ADMIN_OBJECT_ID  --repo $REPO --body "$ADMIN_OBJECT_ID"
gh variable set AZURE_DEPLOY_INFRA     --repo $REPO --body true
gh variable set RECIPEBOX_EDITOR_URL   --repo $REPO --body "https://$APP.azurewebsites.net"
# Only those set in .env.azure:
for name in RECIPEBOX_TITLE AZURE_APP_SERVICE_SKU RECIPEBOX_PASSWORD_LOGIN \
            RECIPEBOX_ENTRA_TENANT_ID RECIPEBOX_ENTRA_CLIENT_ID RECIPEBOX_ENTRA_ADMINS; do
  if [ -n "${!name}" ]; then gh variable set $name --repo $REPO --body "${!name}"; fi
done

# Check
gh variable list --repo $REPO
```

#### H. Deploy the code

Open the **Actions** tab, choose **Deploy editor to Azure**, click **Run workflow**, keep **main**, and click **Run workflow**. When it has finished, continue with step 5, and run **Publish recipes** once so the public site gets its **Admin login** link.

**Check the infrastructure workflow too:** run **Deploy editor infrastructure to Azure** with **Only preview the changes** ticked. It should sign in and list the resources from part E with no changes, or only small ones. If it fails to sign in, compare the subject from part C with the environment name from part F.

**Command line:**

```bash
gh workflow run azure-editor.yml --repo $REPO --ref main
gh run watch --repo $REPO                      # pick the run to follow it

gh workflow run azure-infra.yml --repo $REPO --ref main -f preview_only=true
```

When you're done, close the shell, or run `unset` on the secret variables: part A loaded every value from `.env.azure` into it.

### Changing a secret

Set the new value in Key Vault, then restart the app so it reads it:

```bash
APP=my-recipes; RG=rg-$APP
KV=$(az deployment group show --resource-group $RG --name main --query properties.outputs.keyVaultName.value -o tsv)
read -rs NEW                                   # paste the new value; it isn't shown or kept in history
az keyvault secret set --vault-name $KV --name github-token --value="$NEW" -o none
az webapp restart --resource-group $RG --name $APP
```

| Key Vault secret | App setting |
| --- | --- |
| `admin-password-hash` | `RECIPEBOX_ADMIN_PASSWORD_HASH` |
| `secret-key` | `RECIPEBOX_SECRET_KEY` (changing it logs everyone out) |
| `api-token` | `RECIPEBOX_API_TOKEN` |
| `github-token` | `RECIPEBOX_GITHUB_TOKEN` |
| `entra-client-secret` | `RECIPEBOX_ENTRA_CLIENT_SECRET` |

Or put the new value in `.env.azure` and run `infra/prime.sh` again. It deploys the new value and restarts the app.

### Without Bicep

The same setup by hand, with secrets stored directly in the app settings instead of Key Vault. The infrastructure workflow and `infra/prime.sh` aren't used: you deploy only the code from GitHub Actions.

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

Quote the hash with single quotes: it contains `$`. Make the random values with `python -c "import secrets; print(secrets.token_urlsafe(32))"`. Then create the identity the code deploy signs in as, and give it access to this one app:

```bash
CLIENT=$(az ad app create --display-name recipebox-deploy --query appId -o tsv)
az ad sp create --id $CLIENT
az ad app federated-credential create --id $CLIENT --parameters '{
  "name": "github-azure-editor",
  "issuer": "https://token.actions.githubusercontent.com",
  "subject": "repo:<you>/recipepicker:environment:azure-editor",
  "audiences": ["api://AzureADTokenExchange"]}'
az role assignment create --assignee $CLIENT --role Contributor \
  --scope $(az webapp show --resource-group $RG --name $APP --query id -o tsv)
echo "AZURE_CLIENT_ID=$CLIENT"
```

In your repository, under **Settings → Secrets and variables → Actions → Variables**, add `AZURE_WEBAPP_NAME`, `AZURE_CLIENT_ID` (printed above), `AZURE_TENANT_ID` and `AZURE_SUBSCRIPTION_ID` (from `az account show --query "{tenant:tenantId, subscription:id}"`) and `RECIPEBOX_EDITOR_URL`. Leave `AZURE_DEPLOY_INFRA` unset. Then run **Deploy editor to Azure** from the **Actions** tab.

### Settings reference

| Setting | Why |
| --- | --- |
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
* **Deploy editor infrastructure to Azure** doesn't run: `AZURE_DEPLOY_INFRA` isn't `true`, or `AZURE_INFRA_CLIENT_ID` is missing. Run `infra/prime.sh` again.
* `AADSTS700213: No matching federated identity record found` in a workflow: the repository or environment name doesn't match the identity's federated credential, for example after renaming the repository. Update `RECIPEBOX_GITHUB_REPO` in `.env.azure` and run `infra/prime.sh` again. It corrects the credential.
* `AuthorizationFailed` on `roleAssignments/write` in the infrastructure workflow: `main.bicep` assigns a role the infrastructure identity isn't allowed to grant. Its condition allows only the three roles in [What priming creates](#what-priming-creates). Add the new role's ID to the condition in `infra/prime.sh`, `infra/prime.ps1` and the Ansible role, delete the identity's Role Based Access Control Administrator assignment, and run the script again.
* `RoleAssignmentExists` during a Bicep deploy: the same role was already granted by hand, for example with the commands under [Without Bicep](#without-bicep). Remove the manual assignment with `az role assignment delete`, then deploy again.

## Running the editor on another server

The editor is an ordinary FastAPI app, so other hosts work too. If you run it somewhere public:
* put it behind HTTPS and set `RECIPEBOX_BASE_URL` to its `https://` address;
* set a strong `RECIPEBOX_SECRET_KEY`, a login method, and `RECIPEBOX_API_TOKEN` to protect the write API;
* set `RECIPEBOX_PROXY_HOPS` to the number of reverse proxies in front of it;
* set `RECIPEBOX_GITHUB_REPO` and `RECIPEBOX_GITHUB_TOKEN` so Publish commits to GitHub, unless the server has a git clone it can push from.

To turn the editor off completely, for example on a read-only mirror, set `RECIPEBOX_READONLY=1`.
