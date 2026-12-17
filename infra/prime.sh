#!/usr/bin/env bash
# Primes Azure and GitHub for the Recipe Box editor: the one-time setup that needs your own
# rights (Owner of the subscription, or of the resource group). Afterwards GitHub Actions
# takes over, signing in with OpenID Connect and no stored password:
#   .github/workflows/azure-infra.yml   deploys changes to infra/ (when AZURE_DEPLOY_INFRA=true)
#   .github/workflows/azure-editor.yml  deploys the editor's code
#
# Usage: infra/prime.sh [--env-file FILE] [--dry-run] [--yes] [--no-github]
#   --env-file FILE  settings and secrets to use (default: .env.azure)
#   --dry-run        report what would change; create nothing
#   --yes            deploy without asking after the preview
#   --no-github      don't use the gh CLI; print the repository variables to set instead
#
# Safe to run again: it finds what exists and creates only what is missing. Each run also
# deploys main.bicep with the secrets in the env file, which is how you change them.
# What it creates is listed in docs/deploy.md ("What priming creates"). infra/prime.ps1 (the
# PowerShell version) and the Ansible role recipepicker_editor prime the same way: keep all
# three in step.
set -euo pipefail

ENV_FILE=.env.azure
DRY_RUN=false
ASSUME_YES=false
USE_GH=true

usage() { sed -n '2,17p' "$0" | sed 's/^# \{0,1\}//'; }

while [ $# -gt 0 ]; do
  case $1 in
    --env-file) ENV_FILE=${2:?--env-file needs a path}; shift 2 ;;
    --dry-run) DRY_RUN=true; shift ;;
    --yes | -y) ASSUME_YES=true; shift ;;
    --no-github) USE_GH=false; shift ;;
    -h | --help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
done

say() { printf '\n==> %s\n' "$*"; }
info() { printf '    %s\n' "$*"; }
warn() { printf '    WARNING: %s\n' "$*" >&2; }
die() { printf '\nError: %s\n' "$*" >&2; exit 1; }
would() { info "[dry run] would $*"; }

# Entra ID objects take a few seconds to replicate, so a call right after creating one can fail.
retry() {
  local i
  for i in 1 2 3 4 5 6 7 8; do
    if "$@"; then return 0; fi
    if [ "$i" -lt 8 ]; then sleep 5; fi
  done
  return 1
}

confirm() {
  $ASSUME_YES && return 0
  [ -t 0 ] || die "Not running in a terminal: pass --yes to deploy without asking."
  local answer
  read -r -p "$1 [y/N] " answer
  case $answer in [yY]*) return 0 ;; *) return 1 ;; esac
}

# ── Settings ─────────────────────────────────────────────────────────────────────────────

[ -f "$ENV_FILE" ] || die "$ENV_FILE not found. Make it as in docs/deploy.md, step 2."
ENV_FILE=$(cd "$(dirname "$ENV_FILE")" && pwd)/$(basename "$ENV_FILE")
cd "$(dirname "$0")/.."   # the repository root, for infra/main.bicepparam

set -a
# shellcheck disable=SC1090
. "$ENV_FILE"
set +a

[ -n "${AZURE_WEBAPP_NAME:-}" ] || die "Set AZURE_WEBAPP_NAME in $ENV_FILE."
[[ ${RECIPEBOX_GITHUB_REPO:-} =~ ^[^/[:space:]]+/[^/[:space:]]+$ ]] ||
  die "Set RECIPEBOX_GITHUB_REPO in $ENV_FILE to owner/name."

APP=$AZURE_WEBAPP_NAME
REPO=$RECIPEBOX_GITHUB_REPO
RG=${AZURE_RESOURCE_GROUP:-rg-$APP}
LOCATION=${AZURE_LOCATION:-eastus}
DEPLOY_APP=${AZURE_DEPLOY_APP_NAME:-recipebox-deploy}
INFRA_APP=${AZURE_INFRA_APP_NAME:-recipebox-infra}
CODE_ENV=azure-editor     # must match .github/workflows/azure-editor.yml
INFRA_ENV=azure-infra     # must match .github/workflows/azure-infra.yml
EDITOR_URL=https://$APP.azurewebsites.net

# Built-in role definition IDs (the same in every tenant). main.bicep assigns the first three;
# the infrastructure identity may assign those and no others.
KV_SECRETS_USER=4633458b-17de-408a-b874-0445c86b69e6
KV_SECRETS_OFFICER=b86a8fe4-44ce-4948-aee5-eccb2c155cd7
CONTRIBUTOR=b24988ac-6180-42a0-ab88-20f7382dd24c
RBAC_ADMIN=f58310d9-a9f6-439a-9e8d-f62e7b41a168
ASSIGNABLE="$KV_SECRETS_USER, $KV_SECRETS_OFFICER, $CONTRIBUTOR"
RBAC_CONDITION="((!(ActionMatches{'Microsoft.Authorization/roleAssignments/write'})) OR \
(@Request[Microsoft.Authorization/roleAssignments:RoleDefinitionId] ForAnyOfAnyValues:GuidEquals {$ASSIGNABLE})) AND \
((!(ActionMatches{'Microsoft.Authorization/roleAssignments/delete'})) OR \
(@Resource[Microsoft.Authorization/roleAssignments:RoleDefinitionId] ForAnyOfAnyValues:GuidEquals {$ASSIGNABLE}))"

$DRY_RUN && say "Dry run: nothing will be created or changed."

# ── Azure sign-in ────────────────────────────────────────────────────────────────────────

say "Azure account"
command -v az >/dev/null || die "Install the Azure CLI: https://learn.microsoft.com/cli/azure/install-azure-cli"
az account show -o none 2>/dev/null || die "Sign in first with az login."
if [ -n "${AZURE_SUBSCRIPTION_ID:-}" ]; then
  az account set --subscription "$AZURE_SUBSCRIPTION_ID"
fi
TENANT_ID=$(az account show --query tenantId -o tsv)
SUBSCRIPTION_ID=$(az account show --query id -o tsv)
info "Subscription $(az account show --query name -o tsv) ($SUBSCRIPTION_ID)"

if [ -z "${AZURE_ADMIN_OBJECT_ID:-}" ]; then
  AZURE_ADMIN_OBJECT_ID=$(az ad signed-in-user show --query id -o tsv 2>/dev/null) ||
    die "Couldn't look up your Entra object ID. Sign in as a user with az login, or set AZURE_ADMIN_OBJECT_ID."
fi
info "You ($AZURE_ADMIN_OBJECT_ID) get Key Vault Secrets Officer on the vault."

# ── Secrets ──────────────────────────────────────────────────────────────────────────────
# Checked before anything is created. The first deploy needs every secret; later ones leave a
# secret missing from the env file unchanged in Key Vault.

say "Secrets in $(basename "$ENV_FILE")"
VAULT=
if az group show --name "$RG" -o none 2>/dev/null; then VAULT=$(az keyvault list --resource-group "$RG" --query "[0].name" -o tsv 2>/dev/null || true); fi

missing=()
for name in RECIPEBOX_SECRET_KEY RECIPEBOX_API_TOKEN RECIPEBOX_GITHUB_TOKEN; do
  [ -n "${!name:-}" ] || missing+=("$name")
done
if [ "$(printf %s "${RECIPEBOX_PASSWORD_LOGIN:-true}" | tr '[:upper:]' '[:lower:]')" != false ] &&
  [ -z "${RECIPEBOX_ADMIN_PASSWORD_HASH:-}" ]; then
  missing+=(RECIPEBOX_ADMIN_PASSWORD_HASH)
fi
if [ -n "${RECIPEBOX_ENTRA_CLIENT_ID:-}" ] && [ -z "${RECIPEBOX_ENTRA_CLIENT_SECRET:-}" ]; then
  missing+=(RECIPEBOX_ENTRA_CLIENT_SECRET)
fi
if [ ${#missing[@]} -gt 0 ]; then
  if [ -z "$VAULT" ]; then
    die "Set ${missing[*]} in $ENV_FILE: the first deploy needs them (docs/deploy.md, steps 1 and 2)."
  fi
  info "Not in $ENV_FILE, so left unchanged in Key Vault $VAULT: ${missing[*]}"
fi

[ ${#missing[@]} -gt 0 ] || info "All set"

# ── Resource group ───────────────────────────────────────────────────────────────────────

say "Resource group $RG"
if az group show --name "$RG" -o none 2>/dev/null; then
  info "Exists"
  RG_EXISTS=true
elif $DRY_RUN; then
  would "create it in $LOCATION"
  RG_EXISTS=false
else
  az group create --name "$RG" --location "$LOCATION" -o none
  info "Created in $LOCATION"
  RG_EXISTS=true
fi
RG_ID=/subscriptions/$SUBSCRIPTION_ID/resourceGroups/$RG

# ── Deploy identities ────────────────────────────────────────────────────────────────────
# An app registration whose federated credential trusts GitHub's tokens for workflow runs in
# one environment of the repository. No secret: see docs/deploy.md.

# ensure_identity NAME ENVIRONMENT: sets ID_CLIENT and ID_OBJECT (empty in a dry run when new).
ensure_identity() {
  local name=$1 env=$2 subject current params
  subject="repo:$REPO:environment:$env"
  params=$(printf '{"name": "github-%s", "issuer": "https://token.actions.githubusercontent.com", "subject": "%s", "audiences": ["api://AzureADTokenExchange"]}' \
    "$env" "$subject")
  ID_CLIENT=$(az ad app list --filter "displayName eq '$name'" --query "[0].appId" -o tsv)
  ID_OBJECT=
  if [ -z "$ID_CLIENT" ]; then
    if $DRY_RUN; then
      would "create app registration $name, its service principal and a federated credential for $subject"
      return
    fi
    ID_CLIENT=$(az ad app create --display-name "$name" --sign-in-audience AzureADMyOrg --query appId -o tsv)
    info "Created app registration $name ($ID_CLIENT)"
  else
    info "App registration $name exists ($ID_CLIENT)"
  fi

  ID_OBJECT=$(az ad sp show --id "$ID_CLIENT" --query id -o tsv 2>/dev/null || true)
  if [ -z "$ID_OBJECT" ]; then
    if $DRY_RUN; then
      would "create its service principal"
    else
      ID_OBJECT=$(retry az ad sp create --id "$ID_CLIENT" --query id -o tsv)
      info "Created its service principal"
    fi
  fi

  current=$(az ad app federated-credential list --id "$ID_CLIENT" \
    --query "[?name=='github-$env'] | [0].subject" -o tsv)
  if [ -z "$current" ]; then
    if $DRY_RUN; then
      would "add a federated credential for $subject"
    else
      retry az ad app federated-credential create --id "$ID_CLIENT" --parameters "$params" -o none
      info "Added a federated credential for $subject"
    fi
  elif [ "$current" != "$subject" ]; then
    if $DRY_RUN; then
      would "change its federated credential from $current to $subject"
    else
      az ad app federated-credential update --id "$ID_CLIENT" \
        --federated-credential-id "github-$env" --parameters "$params" -o none
      info "Changed its federated credential to $subject"
    fi
  else
    info "Federated credential trusts $subject"
  fi
}

say "Code deploy identity (environment $CODE_ENV)"
ensure_identity "$DEPLOY_APP" "$CODE_ENV"
DEPLOY_CLIENT_ID=$ID_CLIENT
DEPLOY_OBJECT_ID=$ID_OBJECT
info "main.bicep gives it Contributor on the web app only."

say "Infrastructure deploy identity (environment $INFRA_ENV)"
ensure_identity "$INFRA_APP" "$INFRA_ENV"
INFRA_CLIENT_ID=$ID_CLIENT
INFRA_OBJECT_ID=$ID_OBJECT

# has_role ROLE_ID: whether the infrastructure identity holds the role on the resource group.
has_role() {
  [ -n "$INFRA_OBJECT_ID" ] && $RG_EXISTS || return 1
  [ "$(az role assignment list --assignee "$INFRA_OBJECT_ID" --role "$1" --scope "$RG_ID" \
    --query "length(@)" -o tsv)" != 0 ]
}

# Contributor deploys the resources; Role Based Access Control Administrator, limited by a
# condition to the roles main.bicep assigns, lets it make those role assignments.
if has_role "$CONTRIBUTOR"; then
  info "Has Contributor on $RG"
elif $DRY_RUN; then
  would "grant it Contributor on $RG"
else
  retry az role assignment create --assignee-object-id "$INFRA_OBJECT_ID" \
    --assignee-principal-type ServicePrincipal --role "$CONTRIBUTOR" --scope "$RG_ID" -o none
  info "Granted Contributor on $RG"
fi

if has_role "$RBAC_ADMIN"; then
  info "Has Role Based Access Control Administrator on $RG"
elif $DRY_RUN; then
  would "grant it Role Based Access Control Administrator on $RG, limited to the roles main.bicep assigns"
else
  retry az role assignment create --assignee-object-id "$INFRA_OBJECT_ID" \
    --assignee-principal-type ServicePrincipal --role "$RBAC_ADMIN" --scope "$RG_ID" \
    --condition "$RBAC_CONDITION" --condition-version 2.0 \
    --description "Recipe Box: may assign only the roles infra/main.bicep uses" -o none
  info "Granted Role Based Access Control Administrator on $RG, limited to the roles main.bicep assigns"
fi

# ── First deploy, with the secrets ───────────────────────────────────────────────────────
# Key Vault doesn't exist until main.bicep runs, and the app won't start without its secrets,
# so priming deploys once with them. They go from this machine to Key Vault, never to GitHub.

say "Azure resources (infra/main.bicep)"
export AZURE_DEPLOY_OBJECT_ID=$DEPLOY_OBJECT_ID AZURE_ADMIN_OBJECT_ID
DEPLOYED=false
if ! $RG_EXISTS; then
  would "deploy infra/main.bicep to the new resource group (no preview: it doesn't exist yet)"
else
  az deployment group what-if --resource-group "$RG" --name main --parameters infra/main.bicepparam
  if $DRY_RUN; then
    would "deploy the changes above"
  elif confirm "Deploy these changes?"; then
    az deployment group create --resource-group "$RG" --name main \
      --parameters infra/main.bicepparam -o none
    # The app caches Key Vault values: a restart makes it read changed secrets.
    az webapp restart --resource-group "$RG" --name "$APP" -o none
    info "Deployed and restarted. The editor will be at $EDITOR_URL"
    DEPLOYED=true
  else
    info "Skipped the deploy."
  fi
fi

# ── GitHub ───────────────────────────────────────────────────────────────────────────────

say "GitHub repository $REPO"
VARIABLES=(
  "AZURE_WEBAPP_NAME=$APP"
  "AZURE_RESOURCE_GROUP=$RG"
  "AZURE_TENANT_ID=$TENANT_ID"
  "AZURE_SUBSCRIPTION_ID=$SUBSCRIPTION_ID"
  "AZURE_CLIENT_ID=$DEPLOY_CLIENT_ID"
  "AZURE_INFRA_CLIENT_ID=$INFRA_CLIENT_ID"
  "AZURE_DEPLOY_OBJECT_ID=$DEPLOY_OBJECT_ID"
  "AZURE_ADMIN_OBJECT_ID=$AZURE_ADMIN_OBJECT_ID"
  "AZURE_DEPLOY_INFRA=${AZURE_DEPLOY_INFRA:-true}"
  "RECIPEBOX_EDITOR_URL=$EDITOR_URL"
)
# Settings main.bicepparam reads, so the workflow deploys what this script deployed.
for name in RECIPEBOX_TITLE AZURE_APP_SERVICE_SKU RECIPEBOX_PASSWORD_LOGIN \
  RECIPEBOX_ENTRA_TENANT_ID RECIPEBOX_ENTRA_CLIENT_ID RECIPEBOX_ENTRA_ADMINS; do
  if [ -n "${!name:-}" ]; then VARIABLES+=("$name=${!name}"); fi
done

if $USE_GH && ! { command -v gh >/dev/null && gh auth status >/dev/null 2>&1; }; then
  warn "The gh CLI isn't installed or signed in, so the variables are printed instead."
  USE_GH=false
fi

if ! $USE_GH || $DRY_RUN; then
  info "Under Settings → Secrets and variables → Actions → Variables, set:"
  for pair in "${VARIABLES[@]}"; do
    if [ -n "${pair#*=}" ]; then info "  $pair"; fi
  done
  info "Under Settings → Environments, create $CODE_ENV and $INFRA_ENV, each limited to the main branch."
  if ! $DRY_RUN; then
    info "Then run \"Deploy editor to Azure\" from the Actions tab to deploy the code."
    exit 0
  fi
fi

if $DRY_RUN; then
  say "Dry run finished. Run again without --dry-run to make these changes."
  exit 0
fi

# Environments are created once, limited to main. An existing one is left alone, so protection
# rules you added, such as required reviewers, stay.
for env in "$CODE_ENV" "$INFRA_ENV"; do
  if gh api "repos/$REPO/environments/$env" --silent 2>/dev/null; then
    info "Environment $env exists"
  else
    gh api --method PUT "repos/$REPO/environments/$env" --silent --input - <<'JSON'
{"deployment_branch_policy": {"protected_branches": false, "custom_branch_policies": true}}
JSON
    gh api --method POST "repos/$REPO/environments/$env/deployment-branch-policies" \
      -f name=main -f type=branch --silent
    info "Created environment $env, limited to the main branch"
  fi
done

for pair in "${VARIABLES[@]}"; do
  [ -n "${pair#*=}" ] || continue
  gh variable set "${pair%%=*}" --repo "$REPO" --body "${pair#*=}"
done
info "Set the repository variables."

if $DEPLOYED; then
  if gh workflow run azure-editor.yml --repo "$REPO" --ref main 2>/dev/null; then
    info "Started the \"Deploy editor to Azure\" workflow to deploy the code."
  else
    warn "Couldn't start \"Deploy editor to Azure\". Push .github/workflows/ to main, then run it from the Actions tab."
  fi
fi

say "Primed. Open $EDITOR_URL/login/ once the code deploy finishes (Actions tab)."
