# Deploying the editor with Ansible

The `recipepicker_editor` role in the Ansible repository automates steps 3 to 5 of [Editor on Azure App Service](deploy.md#editor-on-azure-app-service). It deploys the same [`infra/main.bicep`](../infra/main.bicep) and creates the same resources. The difference is where the values come from: role variables and an Ansible Vault file replace `.env.azure` and the environment variables that [`infra/main.bicepparam`](../infra/main.bicepparam) reads.

| | Location in the Ansible repository |
| --- | --- |
| Playbook | `playbooks/azure/deploy_recipepicker_editor.yml` |
| Role | `roles/recipepicker_editor/` |
| Settings | `roles/recipepicker_editor/defaults/main/main.yml` |
| Secrets | `roles/recipepicker_editor/defaults/main/vault.yml` (Ansible Vault) |
| Derived values | `roles/recipepicker_editor/vars/main.yml` |

Like the manual steps, the role deploys only the Azure resources. The **Deploy editor to Azure** workflow in this repository still deploys the code.

## What the role does

The playbook runs on the control node (`hosts: localhost`) without root. Every step is an `az`, `git` or `gh` command. It runs the `global` role first, which supplies the Azure sign-in details.

| Step | What happens | Manual equivalent in deploy.md |
| --- | --- | --- |
| 1. Check settings | Stops if `recipepicker_editor_app_name` is empty, `recipepicker_editor_github_repo` isn't `owner/name`, or a secret it needs is empty or `CHANGE_ME`. Only the secret's name is reported. | — |
| 2. Check tools | Requires a Linux Azure CLI. The Windows `az` under `/mnt/` can't read Linux paths, so it's refused. Runs `az bicep install` if Bicep is missing. | Prerequisites |
| 3. Sign in | `az login --service-principal` as the Ansible management service principal, then `az account set` to the configured subscription. | `az login` |
| 4. Get the template | Shallow-clones this repository at `recipepicker_editor_infra_version` into a temporary folder, or uses a local folder you name. | Your checkout |
| 5. Resource group | Creates `rg-<app name>` if it doesn't exist. | Step 4, `az group create` |
| 6. Deploy identity | Finds or creates the `recipebox-deploy` app registration, its service principal and the `github-azure-editor` federated credential. Corrects the credential's subject if the repository or environment changed. | Step 3 |
| 7. Parameters | Writes every Bicep parameter, secrets included, to a `parameters.json` with mode `0600`, so no secret appears on a command line. | Step 4, `.env.azure` and `main.bicepparam` |
| 8. Deploy | `az deployment group create --name recipepicker-editor` with `main.bicep` and that file. In check mode it runs `what-if` instead. | Step 4, `what-if` and `create` |
| 9. Restart | `az webapp restart`, so the app reads any changed Key Vault secrets. | [Changing a secret](deploy.md#changing-a-secret) |
| 10. Clean up | Deletes the temporary folder, even when a step failed. | — |
| 11. Check | Polls `https://<app name>.azurewebsites.net/login/` until it answers 200. | Step 6 |
| 12. Actions variables | Sets `AZURE_WEBAPP_NAME`, `AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID` and `RECIPEBOX_EDITOR_URL` with `gh`, or prints them for you to add. | Step 5 |

Steps 1 and 2 of deploy.md stay manual: you create the GitHub token and the secrets, then put them in the vault file (see [Secrets](#secrets-vaultyml)).

## Running it

From the root of the Ansible repository:

```bash
ansible-playbook playbooks/azure/deploy_recipepicker_editor.yml --check   # preview with what-if
ansible-playbook -k playbooks/azure/deploy_recipepicker_editor.yml           # deploy
```

The preview only runs `what-if` when the resource group exists. On a first run it reports that the group would be created and skips the rest of the preview.

After the first deploy, run the **Deploy editor to Azure** workflow, then **Publish recipes**, as in [step 5](deploy.md#5-deploy-the-code-from-github-actions). Until the code has been deployed, the login check in step 11 fails. The role then reports this and doesn't treat it as an error.

## Prerequisites

* A Linux Azure CLI on the control node. If you don't have one, install it with `playbooks/azure/deploy_azure_cli.yml` (the `azure_cli_setup` role).
* The `global` role's Azure settings for the management service principal: `global_azure_sp_client_id`, `global_azure_sp_secret`, `global_azure_tenant` and `global_azure_subscription_id`.
* Permissions for that service principal. These replace the "Owner of the subscription or resource group" requirement in deploy.md:
  * **Owner** on the subscription, or on a resource group you created, because `main.bicep` creates role assignments. If the group can't be created, the role prints the `az group create` and `az role assignment create` commands for setting it up by hand.
  * Rights in Microsoft Entra ID to create app registrations, if `recipepicker_editor_manage_deploy_identity` is on.
* `gh` signed in with admin rights on the repository, only if `recipepicker_editor_set_github_variables` is on.

The role signs the control node's Azure CLI in as the service principal. Afterwards, `az` commands you run by hand on that machine act as the service principal until you run `az login` again.

## Variables

Set these in your inventory (`group_vars` or `host_vars` for `localhost`), or override the role defaults. The **Bicep parameter** and **deploy.md equivalent** columns show how each variable maps to the manual steps.

### Deployment

| Variable | Default | Purpose | Bicep parameter | deploy.md equivalent |
| --- | --- | --- | --- | --- |
| `recipepicker_editor_app_name` | `""` (required) | Web app name. Must be globally unique. The editor is served at `https://<name>.azurewebsites.net`. | `appName` | `AZURE_WEBAPP_NAME` |
| `recipepicker_editor_resource_group` | `rg-<app name>` | Resource group the role deploys into, and creates if it's missing. | — | `RG=rg-$APP` |
| `recipepicker_editor_location` | `eastus` | Azure region for the resource group and resources. | `location` | `--location eastus` |
| `recipepicker_editor_sku` | `F1` | App Service plan tier. `F1` is free. `B1` (about US$13 a month) adds Always On and custom domains. See [Free tier (F1) limits](deploy.md#free-tier-f1-limits). | `sku` | `AZURE_APP_SERVICE_SKU` |
| `recipepicker_editor_site_title` | `Recipe Picker` | Site name shown by the editor. | `siteTitle` | `RECIPEBOX_TITLE` |
| `recipepicker_editor_restart` | `true` | Restart the web app after the deploy, so it reads changed secrets. | — | `az webapp restart` |
| `recipepicker_editor_validate_retries` | `18` | How many times to poll the login page after the deploy. | — | — |
| `recipepicker_editor_validate_delay` | `10` | Seconds between polls. The default allows three minutes, because a cold start on F1 can take a minute. | — | — |

### Repository and template source

| Variable | Default | Purpose | Bicep parameter | deploy.md equivalent |
| --- | --- | --- | --- | --- |
| `recipepicker_editor_github_repo` | `t3knoid/recipepicker` | Repository (`owner/name`) that Publish commits to. Also used for the federated credential's subject and for the Actions variables. | `githubRepo` | `RECIPEBOX_GITHUB_REPO` |
| `recipepicker_editor_github_branch` | `main` | Branch that Publish commits to. | `githubBranch` | `RECIPEBOX_GITHUB_BRANCH` ([Settings reference](deploy.md#settings-reference)) |
| `recipepicker_editor_infra_repo_url` | `https://github.com/<github_repo>.git` | Where the role clones `infra/main.bicep` from. | — | Your checkout |
| `recipepicker_editor_infra_version` | `main` | Branch, tag or commit to clone. Pin a tag or commit to make deploys repeatable. | — | — |
| `recipepicker_editor_infra_path` | `""` | A local folder that contains `main.bicep`. When set, nothing is cloned. Use this to test template changes before you push them. | — | `infra/` |

### Sign-in

These match the Entra ID paragraph in [step 4](deploy.md#4-deploy-the-azure-resources) and [Signing in with Microsoft Entra ID](authentication.md#signing-in-with-microsoft-entra-id).

| Variable | Default | Purpose | Bicep parameter | deploy.md equivalent |
| --- | --- | --- | --- | --- |
| `recipepicker_editor_password_login` | `true` | Allow password login. When on, `recipepicker_editor_admin_password_hash` is required. | `passwordLogin` | `RECIPEBOX_PASSWORD_LOGIN` |
| `recipepicker_editor_entra_tenant_id` | `""` | Entra ID tenant for sign-in. | `entraTenantId` | `RECIPEBOX_ENTRA_TENANT_ID` |
| `recipepicker_editor_entra_client_id` | `""` | Client ID of the Entra ID sign-in app. Setting it turns Entra ID sign-in on, and makes `recipepicker_editor_entra_client_secret` required. | `entraClientId` | `RECIPEBOX_ENTRA_CLIENT_ID` |
| `recipepicker_editor_entra_admins` | `""` | Who may sign in with Entra ID. | `entraAdmins` | `RECIPEBOX_ENTRA_ADMINS` |

The role doesn't create the Entra ID sign-in app. Register it yourself, with `https://<name>.azurewebsites.net/auth/entra/callback` as the redirect URI.

### Access and deploy identity

| Variable | Default | Purpose | Bicep parameter | deploy.md equivalent |
| --- | --- | --- | --- | --- |
| `recipepicker_editor_admin_object_id` | `""` | Your own Entra object ID (`az ad signed-in-user show --query id -o tsv`). When set, you get **Key Vault Secrets Officer** on the vault, so you can read and change secrets by hand. Set it explicitly: the role signs in as a service principal, so it can't look you up. | `adminPrincipalId` | `AZURE_ADMIN_OBJECT_ID` |
| `recipepicker_editor_manage_deploy_identity` | `true` | Create and maintain the GitHub Actions deploy identity. When off, no identity is created, `deployPrincipalId` is empty and no Contributor role is granted. Grant it yourself as in [Without Bicep](deploy.md#without-bicep). | — | Step 3 |
| `recipepicker_editor_deploy_app_name` | `recipebox-deploy` | Display name of the deploy app registration. The role looks it up by this name before creating one. | — | `--display-name recipebox-deploy` |
| `recipepicker_editor_github_environment` | `azure-editor` | GitHub environment the federated credential trusts. Must match the environment in `.github/workflows/azure-editor.yml`. | — | `environment:azure-editor` |
| `recipepicker_editor_set_github_variables` | `false` | Set the repository's Actions variables with `gh variable set`. When off, the values are printed for you to add. | — | Step 5 |

### Secrets (vault.yml)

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
| `recipepicker_editor_entra_client_secret` | `recipepicker_editor_entra_client_id` is set | `entra-client-secret` | `RECIPEBOX_ENTRA_CLIENT_SECRET` | Client secret of the Entra ID sign-in app. |

`hash-password --save` writes the hash, the secret key and the API token together. Copy those three values from the file it writes into the vault.

**The vault file is the source of truth for secrets.** Step 4 of deploy.md notes that a deploy without the secret variables leaves Key Vault alone. The role is different: it requires the secrets on every run and writes them every time. A secret changed only in Key Vault is overwritten by the next playbook run. To change a secret, edit the vault file and rerun the playbook. The restart is included.

### Derived values (vars/main.yml)

These are computed from the variables above. Don't set them.

| Variable | Value |
| --- | --- |
| `recipepicker_editor_url` | `https://<app name>.azurewebsites.net`. Becomes `RECIPEBOX_EDITOR_URL` and is the address polled in step 11. |
| `recipepicker_editor_entra_enabled` | True when `recipepicker_editor_entra_client_id` is set. |
| `recipepicker_editor_required_secrets` | The secrets that step 1 checks, depending on which login methods are on. |
| `recipepicker_editor_bicep_parameters` | The parameter set written to `parameters.json`. It's the Ansible version of `main.bicepparam`. |
| `recipepicker_editor_github_variables` | The Actions variables from step 5 of deploy.md. The tenant and subscription come from `global_azure_tenant` and `global_azure_subscription_id`. |
| `recipepicker_editor_federated_credential` | Name `github-<environment>`, issuer `https://token.actions.githubusercontent.com`, subject `repo:<owner/name>:environment:<environment>`, audience `api://AzureADTokenExchange`. |
| `recipepicker_editor_deploy_client_id`, `recipepicker_editor_deploy_object_id` | Set at run time by the deploy identity tasks. They become `AZURE_CLIENT_ID` and the `deployPrincipalId` parameter (`AZURE_DEPLOY_OBJECT_ID` in deploy.md). |

### Template parameters the role doesn't set

`pythonVersion` (`3.12`), `githubPath` (`recipes`), `proxyHops` (`1`), `keyVaultName` (generated) and `extraAppSettings` (none) keep the defaults in `main.bicep`. To change one, add it to `recipepicker_editor_bicep_parameters` in the role. A Bicep deploy replaces the app's whole settings list, so settings added in the portal are lost on the next run. Use `extraAppSettings` instead.

## Differences from the manual steps

* **Deployment name.** The role names the deployment `recipepicker-editor`. The manual deploy is named `main`, after the template file. Use the role's name in the commands under [Changing a secret](deploy.md#changing-a-secret):

  ```bash
  az deployment group show --resource-group $RG --name recipepicker-editor \
    --query properties.outputs.keyVaultName.value -o tsv
  ```

* **Secrets are always written.** See [Secrets](#secrets-vaultyml).
* **No `main.bicepparam`.** The role passes a parameters file to `main.bicep` directly, so the environment variables in `main.bicepparam` aren't used. Defaults also differ: the role's site title is `Recipe Picker`, while `main.bicepparam` defaults to `Recipe Box`.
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
| `main.bicep not found` | Push `infra/` to the branch in `recipepicker_editor_infra_version`, or set `recipepicker_editor_infra_path`. |
| Login page didn't answer 200 | If the code was never deployed, run the **Deploy editor to Azure** workflow. Otherwise read the log with `az webapp log tail`. |
