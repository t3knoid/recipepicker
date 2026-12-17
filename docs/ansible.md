# Deploying the editor with Ansible

The `recipepicker_editor` role in the Ansible repository is the Ansible version of [priming](deploy.md#3-prime-azure-and-github) (`infra/prime.sh`) in [Editor on Azure App Service](deploy.md#editor-on-azure-app-service). It creates everything listed in [What priming creates](deploy.md#what-priming-creates), and deploys [`infra/main.bicep`](../infra/main.bicep) through [`infra/main.bicepparam`](../infra/main.bicepparam), as the script and the **Deploy editor infrastructure to Azure** workflow do. The difference is where the values come from: role variables and an Ansible Vault file replace `.env.azure`. The role sets the environment variables that `main.bicepparam` reads from them.

| | Location in the Ansible repository |
| --- | --- |
| Playbook | `playbooks/azure/deploy_recipepicker_editor.yml` |
| Role | `roles/recipepicker_editor/` |
| Settings | `roles/recipepicker_editor/defaults/main/main.yml` |
| Secrets | `roles/recipepicker_editor/defaults/main/vault.yml` (Ansible Vault) |
| Derived values | `roles/recipepicker_editor/vars/main.yml` |

Like the script, the role deploys only the Azure resources. The **Deploy editor to Azure** workflow in this repository still deploys the code. With `recipepicker_editor_set_github_variables` on, the role starts that workflow for you.

After the role has run once, either it or the infrastructure workflow can deploy changes to `infra/`: both deploy the same parameters under the same deployment name, `main`. The workflow can't create a new client secret for the managed sign-in app, though. If you use one, keep running the playbook to renew it (see [Managed sign-in app](#managed-sign-in-app)).

> **Keep it in step.** `infra/prime.sh`, `infra/prime.ps1`, this role and [Priming by hand](deploy.md#priming-by-hand) must create the same things. When you change one, change the others.

> **Two kinds of app registration.**
>
> * **`recipebox-deploy` and `recipebox-infra`, the deploy identities:** the GitHub Actions workflows use them to sign in to Azure, one to deploy the code and one to deploy the infrastructure. The role creates both for you (`recipepicker_editor_manage_deploy_identity`, on by default).
> * **The Entra ID sign-in app:** people use it to log in to the editor with a Microsoft account. Turn on `recipepicker_editor_manage_entra_app` and the role creates it, with its redirect URI, the `Recipes.Admin` app role and a client secret. The secret is kept only in Key Vault and renewed before it expires (see [Managed sign-in app](#managed-sign-in-app)). Or register the app yourself as in [Signing in with Microsoft Entra ID](authentication.md#signing-in-with-microsoft-entra-id), give the role its client ID, and put its secret in `vault.yml`.
>
> Entra ID sign-in is optional. Password login alone needs no app registration of its own.

## What the role does

The playbook runs on the control node (`hosts: localhost`) without root. Every step is an `az`, `git` or `gh` command. It runs the `global` role first, which supplies the Azure sign-in details.

| Step | What happens | Manual equivalent in deploy.md |
| --- | --- | --- |
| 1. Check settings | Stops if `recipepicker_editor_app_name` is empty, `recipepicker_editor_github_repo` isn't `owner/name`, or a secret it needs is empty or `CHANGE_ME`. Only the secret's name is reported. | — |
| 2. Check tools | Requires a Linux Azure CLI. The Windows `az` under `/mnt/` can't read Linux paths, so it's refused. Runs `az bicep install` if Bicep is missing. | Prerequisites |
| 3. Sign in | `az login --service-principal` as the Ansible management service principal, then `az account set` to the configured subscription. | `az login` |
| 4. Get the template | Shallow-clones this repository at `recipepicker_editor_infra_version` into a temporary folder, or uses a local folder you name. | Your checkout |
| 5. Resource group | Creates `rg-<app name>` if it doesn't exist. | Priming: resource group |
| 6. Deploy identities | For `recipebox-deploy` (environment `azure-editor`) and `recipebox-infra` (environment `azure-infra`): finds or creates the app registration, its service principal and the `github-<environment>` federated credential. Corrects the credential's subject if the repository or environment changed. | [Priming by hand](deploy.md#priming-by-hand), part C |
| 6a. Infrastructure rights | Grants `recipebox-infra` **Contributor** on the resource group, and **Role Based Access Control Administrator** limited by a condition to the three roles `main.bicep` assigns. The condition is the same as in `prime.sh`. Skips a role it already holds. | Part D |
| 6b. Sign-in app | Only with `recipepicker_editor_manage_entra_app`. Finds or creates the sign-in app registration, adds the editor's redirect URI and the `Recipes.Admin` app role, and creates its service principal. Creates a client secret when one is needed (see [Managed sign-in app](#managed-sign-in-app)). | [Signing in with Microsoft Entra ID](authentication.md#signing-in-with-microsoft-entra-id) |
| 7. Parameters | Builds the environment variables that `main.bicepparam` reads (see [Derived values](#derived-values-varsmainyml)), secrets included. They're passed to `az` in its environment, never on a command line, and the task output is hidden. Empty values are left out. | `.env.azure` |
| 8. Deploy | `az deployment group create --name main --parameters main.bicepparam`. In check mode it runs `what-if` instead. | Part E |
| 9. Restart | `az webapp restart`, so the app reads any changed Key Vault secrets. Always runs after a new sign-in secret. | [Changing a secret](deploy.md#changing-a-secret) |
| 9a. Old sign-in secrets | Only with `recipepicker_editor_manage_entra_app`. After a new secret, deletes the sign-in app's older credentials. Otherwise it deletes only expired ones. | — |
| 10. Clean up | Deletes the temporary folder, even when a step failed. | — |
| 11. GitHub | With `gh`: creates the `azure-editor` and `azure-infra` environments if they're missing, each limited to `main`, then sets the Actions variables (see `recipepicker_editor_github_variables`) and starts **Deploy editor to Azure**. An existing environment is left alone, so required reviewers you added stay. Without `gh`, or in check mode, it prints what to set. | Parts F, G and H |
| 12. Check | Polls `https://<app name>.azurewebsites.net/login/` until it answers 200. | [Step 5](deploy.md#5-use-it) |

Steps 1 and 2 of deploy.md stay manual: you create the GitHub token and the secrets, then put them in the vault file (see [Secrets](#secrets-vaultyml)).

## Running it

From the root of the Ansible repository:

```bash
ansible-playbook playbooks/azure/deploy_recipepicker_editor.yml --check   # preview with what-if
ansible-playbook -k playbooks/azure/deploy_recipepicker_editor.yml           # deploy
```

The preview only runs `what-if` when the resource group exists. On a first run it reports that the group would be created and skips the rest of the preview.

After the first deploy, run the **Deploy editor to Azure** workflow if the role didn't start it, then **Publish recipes**, as at the end of [priming](deploy.md#3-prime-azure-and-github). Until the code has been deployed, the login check in step 12 fails. The role then reports this and doesn't treat it as an error.

## Prerequisites

* A Linux Azure CLI on the control node. If you don't have one, install it with `playbooks/azure/deploy_azure_cli.yml` (the `azure_cli_setup` role).
* The `global` role's Azure settings for the management service principal: `global_azure_sp_client_id`, `global_azure_sp_secret`, `global_azure_tenant` and `global_azure_subscription_id`.
* Permissions for that service principal. These replace the "Owner of the subscription or resource group" requirement in deploy.md:
  * **Owner** on the subscription, or on a resource group you created, because `main.bicep` and step 6a create role assignments. Owner is also what lets it grant `recipebox-infra` Role Based Access Control Administrator. If the group can't be created, the role prints the `az group create` and `az role assignment create` commands for setting it up by hand.
  * Rights in Microsoft Entra ID to create app registrations, if `recipepicker_editor_manage_deploy_identity` or `recipepicker_editor_manage_entra_app` is on. The service principal becomes the owner of each app it creates, so it can change them later. An app registered by hand under the same name can only be changed by the role if you add the service principal as an owner.
* `gh` signed in with admin rights on the repository, only if `recipepicker_editor_set_github_variables` is on.

The role signs the control node's Azure CLI in as the service principal. Afterwards, `az` commands you run by hand on that machine act as the service principal until you run `az login` again.

## Variables

Set these in your inventory (`group_vars` or `host_vars` for `localhost`), or override the role defaults. The **Bicep parameter** and **deploy.md equivalent** columns show how each variable maps to the manual steps.

### Deployment

| Variable | Default | Purpose | Bicep parameter | deploy.md equivalent |
| --- | --- | --- | --- | --- |
| `recipepicker_editor_app_name` | `""` (required) | Web app name. Must be globally unique. The editor is served at `https://<name>.azurewebsites.net`. | `appName` | `AZURE_WEBAPP_NAME` |
| `recipepicker_editor_resource_group` | `rg-<app name>` | Resource group the role deploys into, and creates if it's missing. | — | `RG=rg-$APP` |
| `recipepicker_editor_location` | `eastus` | Azure region for a new resource group. The resources go in the group's region. | — | `AZURE_LOCATION` |
| `recipepicker_editor_sku` | `F1` | App Service plan tier. `F1` is free. `B1` (about US$13 a month) adds Always On and custom domains. See [Free tier (F1) limits](deploy.md#free-tier-f1-limits). | `sku` | `AZURE_APP_SERVICE_SKU` |
| `recipepicker_editor_site_title` | `Recipe Picker` | Site name shown by the editor. | `siteTitle` | `RECIPEBOX_TITLE` |
| `recipepicker_editor_restart` | `true` | Restart the web app after the deploy, so it reads changed secrets. | — | `az webapp restart` |
| `recipepicker_editor_validate_retries` | `18` | How many times to poll the login page after the deploy. | — | — |
| `recipepicker_editor_validate_delay` | `10` | Seconds between polls. The default allows three minutes, because a cold start on F1 can take a minute. | — | — |

### Repository and template source

| Variable | Default | Purpose | Bicep parameter | deploy.md equivalent |
| --- | --- | --- | --- | --- |
| `recipepicker_editor_github_repo` | `t3knoid/recipepicker` | Repository (`owner/name`) that Publish commits to. Also used for the federated credential's subject and for the Actions variables. | `githubRepo` | `RECIPEBOX_GITHUB_REPO` |
| `recipepicker_editor_infra_repo_url` | `https://github.com/<github_repo>.git` | Where the role clones `infra/main.bicep` from. | — | Your checkout |
| `recipepicker_editor_infra_version` | `main` | Branch, tag or commit to clone. Pin a tag or commit to make deploys repeatable. | — | — |
| `recipepicker_editor_infra_path` | `""` | A local folder that contains `main.bicep` and `main.bicepparam`. When set, nothing is cloned. Use this to test template changes before you push them. | — | `infra/` |

### Sign-in

These match the Entra ID paragraph in [step 2](deploy.md#2-make-the-editors-secrets) and [Signing in with Microsoft Entra ID](authentication.md#signing-in-with-microsoft-entra-id).

| Variable | Default | Purpose | Bicep parameter | deploy.md equivalent |
| --- | --- | --- | --- | --- |
| `recipepicker_editor_password_login` | `true` | Allow password login. When on, `recipepicker_editor_admin_password_hash` is required. | `passwordLogin` | `RECIPEBOX_PASSWORD_LOGIN` |
| `recipepicker_editor_manage_entra_app` | `false` | Create and maintain the sign-in app and its client secret. Turns Entra ID sign-in on. Leave `recipepicker_editor_entra_client_id` empty when this is on. | — | — |
| `recipepicker_editor_entra_app_name` | `<app name>-signin` | Display name of the managed sign-in app. The role looks it up by this name before creating one. | — | — |
| `recipepicker_editor_entra_secret_days` | `90` | How long each new client secret is valid. | — | — |
| `recipepicker_editor_entra_secret_renew_days` | `14` | Create a new secret when the newest one expires within this many days. Run the playbook at least this often, or sign-in stops working when the secret expires. | — | — |
| `recipepicker_editor_entra_rotate_secret` | `false` | Replace the secret on this run, whatever its expiry. Pass it with `-e recipepicker_editor_entra_rotate_secret=true`. | — | — |
| `recipepicker_editor_entra_tenant_id` | `""` | Entra ID tenant for sign-in. With a managed app, an empty value means `global_azure_tenant`. | `entraTenantId` | `RECIPEBOX_ENTRA_TENANT_ID` |
| `recipepicker_editor_entra_client_id` | `""` | Client ID of a sign-in app you registered yourself. Setting it turns Entra ID sign-in on, and makes `recipepicker_editor_entra_client_secret` required. Ignored with a managed app. | `entraClientId` | `RECIPEBOX_ENTRA_CLIENT_ID` |
| `recipepicker_editor_entra_admins` | `""` | Comma-separated emails, UPNs or object IDs allowed to sign in with Entra ID, in addition to accounts with the `Recipes.Admin` app role. If it's empty, the role warns that only role holders can sign in. | `entraAdmins` | `RECIPEBOX_ENTRA_ADMINS` |

#### Managed sign-in app

With `recipepicker_editor_manage_entra_app`, the role follows the same pattern as the `entra_id_oauth2` role, with one difference: where the secret goes. Azure never returns a client secret after creating it, and the role doesn't write it back to `vault.yml`. Instead, the secret goes to Key Vault, on the run that creates it only. On later runs the role passes an empty `entraClientSecret`, and `main.bicep` leaves the stored secret alone. There's nothing to commit.

A new secret is created when any of these is true:

* the app has no unexpired secret;
* the newest secret expires within `recipepicker_editor_entra_secret_renew_days`;
* Key Vault doesn't hold `entra-client-secret` yet, for example on the first deploy. The role checks this through Azure Resource Manager, which returns a secret's metadata without its value, so the service principal needs no access to the vault's contents;
* `recipepicker_editor_entra_rotate_secret` is on.

The new secret is deployed to Key Vault and the app is restarted. Only then are the older credentials deleted, so a failed run leaves the old secret working. In check mode the role says whether a new secret would be created, but creates nothing.

The role defines the `Recipes.Admin` app role but doesn't assign it to anyone. That would need the `AppRoleAssignment.ReadWrite.All` Graph permission, which is broad. Either list accounts in `recipepicker_editor_entra_admins`, or assign the role in **Enterprise applications → \<app name\>-signin → Users and groups**.

### Access, deploy identities and GitHub

| Variable | Default | Purpose | Bicep parameter | deploy.md equivalent |
| --- | --- | --- | --- | --- |
| `recipepicker_editor_admin_object_id` | `""` | Your own Entra object ID (`az ad signed-in-user show --query id -o tsv`). When set, you get **Key Vault Secrets Officer** on the vault, so you can read and change secrets by hand. Set it explicitly: the role signs in as a service principal, so it can't look you up. | `adminPrincipalId` | `AZURE_ADMIN_OBJECT_ID` |
| `recipepicker_editor_manage_deploy_identity` | `true` | Create and maintain both GitHub Actions deploy identities, and the infrastructure identity's rights. When off, none are created, `deployPrincipalId` is empty and the client ID variables aren't set. Set them up yourself as in [Priming by hand](deploy.md#priming-by-hand). | — | Parts C and D |
| `recipepicker_editor_deploy_app_name` | `recipebox-deploy` | Display name of the code deploy app registration. The role looks it up by this exact name before creating one. | — | `AZURE_DEPLOY_APP_NAME` |
| `recipepicker_editor_github_environment` | `azure-editor` | GitHub environment the code deploy identity trusts. Must match `.github/workflows/azure-editor.yml`. | — | `azure-editor` |
| `recipepicker_editor_infra_app_name` | `recipebox-infra` | Display name of the infrastructure deploy app registration. | — | `AZURE_INFRA_APP_NAME` |
| `recipepicker_editor_infra_github_environment` | `azure-infra` | GitHub environment the infrastructure identity trusts. Must match `.github/workflows/azure-infra.yml`. | — | `azure-infra` |
| `recipepicker_editor_deploy_infra` | `true` | Becomes the `AZURE_DEPLOY_INFRA` variable: whether the infrastructure workflow deploys changes to `infra/` on each push to `main`. When off, run the playbook after changing `infra/`. | — | `AZURE_DEPLOY_INFRA` |
| `recipepicker_editor_set_github_variables` | `false` | Set up the repository with `gh`: environments, Actions variables and a first code deploy (step 11). When off, what to set is printed. | — | Parts F and G |
| `recipepicker_editor_run_code_deploy` | `true` | With the above on, start **Deploy editor to Azure** after the deploy. | — | Part H |

### Secrets (vault.yml)

> **Ansible Vault and Azure Key Vault are different things.** **Ansible Vault** is a feature of Ansible: `vault.yml` is a local file in the Ansible repository, encrypted with a password, and `ansible-vault edit` decrypts it for editing. **Azure Key Vault** is a service in Azure, a resource in the editor's resource group. The role decrypts `vault.yml` on the control node, passes the values to `main.bicep`, and Azure stores them in Key Vault, where the editor reads them. Nothing from Azure Key Vault is ever written back to `vault.yml` or to the control node.

Each secret is written to Key Vault, with the same names as in [Changing a secret](deploy.md#changing-a-secret). Edit them with:

```bash
ansible-vault edit roles/recipepicker_editor/defaults/main/vault.yml
```

| Variable | Required when | Key Vault secret | deploy.md equivalent | How to make it |
| --- | --- | --- | --- | --- |
| `recipepicker_editor_admin_password_hash` | `recipepicker_editor_password_login` is on | `admin-password-hash` | `RECIPEBOX_ADMIN_PASSWORD_HASH` | `python -m recipebox hash-password` in a recipepicker checkout. Keep the single quotes: the hash contains `$`. |
| `recipepicker_editor_secret_key` | Always | `secret-key` | `RECIPEBOX_SECRET_KEY` | `python -c "import secrets; print(secrets.token_urlsafe(32))"`. Changing it logs everyone out. |
| `recipepicker_editor_api_token` | Always | `api-token` | `RECIPEBOX_API_TOKEN` | Same as the secret key, with a different value. |
| `recipepicker_editor_github_token` | Always | `github-token` | `RECIPEBOX_GITHUB_TOKEN` | Fine-grained token with *Contents: Read and write* on the repository only. See [step 1](deploy.md#1-create-a-github-token-for-publish). |
| `recipepicker_editor_entra_client_secret` | `recipepicker_editor_entra_client_id` is set, without a managed app | `entra-client-secret` | `RECIPEBOX_ENTRA_CLIENT_SECRET` | Client secret of the sign-in app you registered. With `recipepicker_editor_manage_entra_app`, leave it out: the role creates the secret. |

`hash-password --save` writes the hash, the secret key and the API token together. Copy those three values from the file it writes into the vault.

**The vault file is the source of truth for secrets.** In deploy.md, a deploy without the secret variables leaves Key Vault alone. The role is different: it requires the secrets on every run and writes them every time. A secret changed only in Key Vault is overwritten by the next playbook run. To change a secret, edit the vault file and rerun the playbook. The restart is included. The managed sign-in app's secret is the exception: Key Vault is its only copy (see [Managed sign-in app](#managed-sign-in-app)).

### Derived values (vars/main.yml)

These are computed from the variables above. Don't set them.

| Variable | Value |
| --- | --- |
| `recipepicker_editor_url` | `https://<app name>.azurewebsites.net`. Becomes `RECIPEBOX_EDITOR_URL` and is the address polled in step 12. |
| `recipepicker_editor_entra_enabled` | True when `recipepicker_editor_manage_entra_app` is on or `recipepicker_editor_entra_client_id` is set. |
| `recipepicker_editor_entra_effective_client_id`, `_tenant_id`, `_secret` | What's passed to `entraClientId`, `entraTenantId` and `entraClientSecret`. They come from the managed app, or from your own variables and `vault.yml`. |
| `recipepicker_editor_entra_redirect_uri` | `https://<app name>.azurewebsites.net/auth/entra/callback`. |
| `recipepicker_editor_entra_app_role` | The `Recipes.Admin` app role. Its ID is derived from the app name, so it's the same on every run. |
| `recipepicker_editor_entra_app_client_id`, `recipepicker_editor_entra_new_secret` | Set at run time by the sign-in app tasks. The new secret is defined only on a run that creates one. |
| `recipepicker_editor_required_secrets` | The secrets that step 1 checks, depending on which login methods are on. |
| `recipepicker_editor_bicep_environment` | The environment variables `main.bicepparam` reads, with the same names as in `.env.azure`: `AZURE_WEBAPP_NAME`, `RECIPEBOX_GITHUB_REPO`, `RECIPEBOX_TITLE`, `AZURE_APP_SERVICE_SKU`, `RECIPEBOX_PASSWORD_LOGIN`, `AZURE_ADMIN_OBJECT_ID`, `AZURE_DEPLOY_OBJECT_ID`, the `RECIPEBOX_ENTRA_*` settings and the secrets. Empty values are left out. |
| `recipepicker_editor_github_variables` | The same Actions variables that priming sets: `AZURE_WEBAPP_NAME`, `AZURE_RESOURCE_GROUP`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID`, `AZURE_CLIENT_ID`, `AZURE_INFRA_CLIENT_ID`, `AZURE_DEPLOY_OBJECT_ID`, `AZURE_ADMIN_OBJECT_ID`, `AZURE_DEPLOY_INFRA`, `RECIPEBOX_EDITOR_URL`, `RECIPEBOX_TITLE`, `AZURE_APP_SERVICE_SKU`, `RECIPEBOX_PASSWORD_LOGIN` and the `RECIPEBOX_ENTRA_*` settings. Empty values aren't set. The Entra ID settings are included so the infrastructure workflow keeps sign-in configured. The tenant and subscription come from `global_azure_tenant` and `global_azure_subscription_id`. |
| `recipepicker_editor_identities` | The two deploy identities: display name and GitHub environment of each. Each gets a federated credential named `github-<environment>`, with issuer `https://token.actions.githubusercontent.com`, subject `repo:<owner/name>:environment:<environment>` and audience `api://AzureADTokenExchange`. |
| `recipepicker_editor_deploy_client_id`, `_deploy_object_id`, `_infra_client_id`, `_infra_object_id` | Read from `recipepicker_editor_identity_ids`, which the deploy identity tasks set at run time. Empty in check mode for an identity that doesn't exist yet. |
| `recipepicker_editor_infra_roles`, `recipepicker_editor_rbac_condition` | The two roles step 6a grants, and the condition that limits the second, character for character as in `prime.sh`. |

### Template parameters the role doesn't set

`location` (the resource group's region), `githubBranch` (`main`), `pythonVersion` (`3.12`), `githubPath` (`recipes`), `proxyHops` (`1`), `keyVaultName` (generated) and `extraAppSettings` (none) keep the defaults in `main.bicep`, because `main.bicepparam` doesn't set them. To change one, add it to `main.bicepparam` so that every deploy path uses it, not only the role. A Bicep deploy replaces the app's whole settings list, so settings added in the portal are lost on the next run. Use `extraAppSettings` instead.

## Differences from the manual steps

* **Secrets are always written.** See [Secrets](#secrets-vaultyml).
* **Defaults differ.** The role's site title is `Recipe Picker`, while `main.bicepparam` defaults to `Recipe Box`. The role always sets `RECIPEBOX_TITLE`, so the infrastructure workflow keeps its title.
* **Your object ID isn't looked up.** `prime.sh` uses the signed-in user's object ID when `AZURE_ADMIN_OBJECT_ID` is empty. The role signs in as a service principal, so set `recipepicker_editor_admin_object_id` yourself.
* **The managed sign-in app.** Only the role can create and renew its client secret. The scripts take an app you registered yourself.
* **Who signs in.** The management service principal deploys, not your user account. Role assignments made by earlier manual deploys stay in place. If the same role was also granted by hand, the deploy fails with `RoleAssignmentExists`. The role then explains how to remove the manual assignment, as in [Troubleshooting](deploy.md#troubleshooting).

## Troubleshooting

The role's messages say what to fix. The common ones:

| Message | Fix |
| --- | --- |
| `Set recipepicker_editor_app_name ...` | Set the app name and an `owner/name` repository. |
| `Set <names> with ansible-vault edit ...` | The named secrets are empty or `CHANGE_ME` in `vault.yml`. |
| `az is the Windows Azure CLI` | Install the Linux CLI with `playbooks/azure/deploy_azure_cli.yml`. |
| `az login failed` | Check the `global_azure_sp_*` settings. The client secret may have expired. |
| `Creating resource group ... failed` | Give the service principal Owner on the subscription, or create the group and grant Owner on it, using the printed commands. |
| `The service principal can't grant roles` | Give it Owner, or Role Based Access Control Administrator, on the resource group. |
| `AuthorizationFailed` while granting `recipebox-infra` its roles | The management service principal needs Owner (or User Access Administrator) on the resource group to grant a role with a condition. |
| `gh: ... HTTP 403` or `404` while creating an environment | `gh` isn't signed in with admin rights on the repository. Run `gh auth login`, or turn off `recipepicker_editor_set_github_variables` and set it up by hand. |
| `Insufficient privileges` while updating the sign-in app | The app was registered by hand, so the service principal doesn't own it. Add the service principal as an owner of the app, or remove the app and let the role create it. |
| `main.bicepparam not found` | Push `infra/` to the branch in `recipepicker_editor_infra_version`, or set `recipepicker_editor_infra_path`. |
| Login page didn't answer 200 | If the code was never deployed, run the **Deploy editor to Azure** workflow. Otherwise read the log with `az webapp log tail`. |
