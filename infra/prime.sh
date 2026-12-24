#!/usr/bin/env bash
# Primes Azure and GitHub for the Recipe Box editor on Azure Static Web Apps: the setup that needs
# your own rights (Owner of the subscription, or of the resource group). Afterwards
# .github/workflows/azure-editor.yml deploys the editor's code on every push, signing in with
# OpenID Connect and no stored password.
#
# With AZURE_CUSTOM_DOMAIN set, it also attaches that domain (after checking its CNAME record)
# and makes it the editor's address.
#
# Usage: infra/prime.sh [--env-file FILE] [--dry-run] [--yes] [--no-github]
#   --env-file FILE  settings and secrets to use (default: .env.azure)
#   --dry-run        report what would change; create nothing
#   --yes            deploy without asking after the preview
#   --no-github      don't use the gh CLI; print the repository variables to set instead
#
# Safe to run again: it finds what exists and creates only what is missing. Each run also sets
# the editor's app settings from the env file, which is how you change a setting or a secret:
# the env file must hold the GitHub token every time.
# What it creates is listed in docs/deploy.md ("What priming creates"). infra/prime.ps1 (the
# PowerShell version) and the Ansible role recipepicker_editor prime the same way: keep all
# three in step.
set -euo pipefail

ENV_FILE=.env.azure
DRY_RUN=false
ASSUME_YES=false
USE_GH=true

usage() { sed -n '2,21p' "$0" | sed 's/^# \{0,1\}//'; }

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

# A JSON string, for the app settings body.
json_str() {
  local s=$1
  s=${s//\\/\\\\}
  s=${s//\"/\\\"}
  s=${s//$'\t'/\\t}
  s=${s//$'\n'/\\n}
  s=${s//$'\r'/\\r}
  printf '"%s"' "$s"
}

# The CNAME target of a DNS name, lower case without the final dot; empty if it has none.
# Returns 2 when there's no lookup tool. The name is passed with a final dot so the resolver
# doesn't append a search domain (Windows nslookup does).
cname_of() {
  local out
  if command -v dig >/dev/null; then
    out=$(dig +short CNAME "$1." 2>/dev/null | head -n 1)
  elif command -v nslookup >/dev/null; then
    out=$(nslookup -type=CNAME "$1." 2>/dev/null | sed -n 's/.*canonical name *= *//p' | head -n 1)
  else
    return 2
  fi
  out=${out%$'\r'}
  out=${out%.}
  printf '%s' "$out" | tr '[:upper:]' '[:lower:]'
}

TMP_FILES=()
cleanup() { if [ ${#TMP_FILES[@]} -gt 0 ]; then rm -f "${TMP_FILES[@]}"; fi; }
trap cleanup EXIT

# ── Settings ─────────────────────────────────────────────────────────────────────────────

[ -f "$ENV_FILE" ] || die "$ENV_FILE not found. Make it as in docs/deploy.md, step 2."
ENV_FILE=$(cd "$(dirname "$ENV_FILE")" && pwd)/$(basename "$ENV_FILE")
cd "$(dirname "$0")/.."   # the repository root, for infra/main.bicepparam

set -a
# shellcheck disable=SC1090
. "$ENV_FILE"
set +a

if [ -z "${AZURE_STATIC_WEB_APP:-}" ]; then
  [ -z "${AZURE_WEBAPP_NAME:-}" ] ||
    die "$ENV_FILE is from the App Service setup. Rename AZURE_WEBAPP_NAME to AZURE_STATIC_WEB_APP (docs/deploy.md, step 2)."
  die "Set AZURE_STATIC_WEB_APP in $ENV_FILE."
fi
[[ ${RECIPEBOX_GITHUB_REPO:-} =~ ^[^/[:space:]]+/[^/[:space:]]+$ ]] ||
  die "Set RECIPEBOX_GITHUB_REPO in $ENV_FILE to owner/name."
[ -n "${RECIPEBOX_GITHUB_TOKEN:-}" ] ||
  die "Set RECIPEBOX_GITHUB_TOKEN in $ENV_FILE: every run sets the editor's settings from this file (docs/deploy.md, step 1)."

REGIONS="centralus eastus2 westus2 westeurope eastasia"   # must match main.bicep
export AZURE_LOCATION=${AZURE_LOCATION:-eastus2}
[[ " $REGIONS " == *" $AZURE_LOCATION "* ]] ||
  die "AZURE_LOCATION is $AZURE_LOCATION, but Static Web Apps is only offered in ${REGIONS// /, }."

PROVIDERS=()
IFS=',' read -r -a _providers <<< "$(printf %s "${RECIPEBOX_AUTH_PROVIDERS:-github}" | tr '[:upper:]' '[:lower:]')"
for p in "${_providers[@]}"; do
  p=${p//[[:space:]]/}
  [ -n "$p" ] || continue
  case $p in github | aad) PROVIDERS+=("$p") ;; *) die "RECIPEBOX_AUTH_PROVIDERS can list github and aad, not $p." ;; esac
done
[ ${#PROVIDERS[@]} -gt 0 ] || PROVIDERS=(github)
case ${PROVIDERS[0]} in github) PROVIDER=GitHub ;; aad) PROVIDER=AAD ;; esac   # az staticwebapp users names
ROLE=${RECIPEBOX_ADMIN_ROLE:-admin}

# Optional custom domain for the editor, such as edit.recipes.example.com (a subdomain: Static Web
# Apps validates it with a CNAME record). Accepted with or without https:// and a final slash.
DOMAIN=$(printf %s "${AZURE_CUSTOM_DOMAIN:-}" | tr '[:upper:]' '[:lower:]' | sed -e 's#^https\{0,1\}://##' -e 's#/.*$##' -e 's/\.$//')
if [ -n "$DOMAIN" ]; then
  [[ $DOMAIN =~ ^([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z]([a-z0-9-]*[a-z0-9])?$ ]] ||
    die "AZURE_CUSTOM_DOMAIN must be a host name such as edit.recipes.example.com, not ${AZURE_CUSTOM_DOMAIN}."
  [[ $DOMAIN == *.*.* ]] ||
    die "AZURE_CUSTOM_DOMAIN must be a subdomain such as edit.$DOMAIN: a CNAME record can't sit at the root of a domain."
fi

APP=$AZURE_STATIC_WEB_APP
REPO=$RECIPEBOX_GITHUB_REPO
RG=${AZURE_RESOURCE_GROUP:-rg-$APP}
DEPLOY_APP=${AZURE_DEPLOY_APP_NAME:-recipebox-deploy}
CODE_ENV=azure-editor     # must match .github/workflows/azure-editor.yml

# Settings from the App Service setup, which the Static Web Apps editor doesn't use.
obsolete=()
for name in AZURE_WEBAPP_NAME AZURE_APP_SERVICE_SKU AZURE_ADMIN_OBJECT_ID AZURE_DEPLOY_INFRA AZURE_INFRA_APP_NAME \
  RECIPEBOX_SECRET_KEY RECIPEBOX_ADMIN_PASSWORD_HASH RECIPEBOX_PASSWORD_LOGIN RECIPEBOX_ENTRA_TENANT_ID \
  RECIPEBOX_ENTRA_CLIENT_ID RECIPEBOX_ENTRA_CLIENT_SECRET RECIPEBOX_ENTRA_ADMINS; do
  [ -z "${!name:-}" ] || obsolete+=("$name")
done
[ ${#obsolete[@]} -eq 0 ] ||
  warn "Not used by the Static Web Apps editor, so ignored; remove them from $ENV_FILE: ${obsolete[*]}"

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

# ── Custom domain: the DNS check, before anything changes ────────────────────────────────

domain_status() {
  az staticwebapp hostname show --name "$APP" --resource-group "$RG" --hostname "$DOMAIN" \
    --query status -o tsv 2>/dev/null | tr -d '\r' || true
}

# 0: the domain is a CNAME for $1. 1: it isn't, and the record to add is printed. 3: no lookup tool.
check_cname() {
  local target rc=0
  target=$(cname_of "$DOMAIN") || rc=$?
  if [ "$rc" -eq 2 ]; then
    warn "No dig or nslookup to check the DNS record, so Azure checks it instead."
    return 3
  fi
  if [ "$target" = "$1" ]; then
    info "DNS: $DOMAIN is a CNAME for $1"
    return 0
  fi
  if [ -z "$target" ]; then info "DNS: $DOMAIN has no CNAME record."; else info "DNS: $DOMAIN is a CNAME for $target, not $1."; fi
  info "Add this record where the domain's DNS is hosted. Most providers want the name without the"
  info "zone (edit.recipes for edit.recipes.example.com). If the provider can proxy traffic"
  info "(Cloudflare's orange cloud), set the record to DNS only."
  info "  Type CNAME   Name $DOMAIN   Target $1"
  return 1
}

DOMAIN_STATUS= DNS_RC=
if [ -n "$DOMAIN" ]; then
  say "Custom domain $DOMAIN"
  current_host=$(az staticwebapp show --name "$APP" --resource-group "$RG" --query defaultHostname -o tsv 2>/dev/null | tr -d '\r' || true)
  if [ -z "$current_host" ]; then
    info "The Static Web App doesn't exist yet. The address the CNAME record must point to is shown once it's deployed."
  else
    DOMAIN_STATUS=$(domain_status)
    if [ "$DOMAIN_STATUS" = Ready ]; then
      info "Attached to $APP and ready"
    else
      DNS_RC=0
      check_cname "$current_host" || DNS_RC=$?
      if [ "$DNS_RC" -eq 1 ]; then
        $DRY_RUN || die "Add the DNS record above, wait until nslookup -type=CNAME $DOMAIN shows it, then run this again. Nothing was changed."
        warn "A real run stops here until the record exists."
      fi
    fi
  fi
fi

# ── Resource group ───────────────────────────────────────────────────────────────────────

say "Resource group $RG"
if az group show --name "$RG" -o none 2>/dev/null; then
  info "Exists"
  RG_EXISTS=true
elif $DRY_RUN; then
  would "create it in $AZURE_LOCATION"
  RG_EXISTS=false
else
  az group create --name "$RG" --location "$AZURE_LOCATION" -o none
  info "Created in $AZURE_LOCATION"
  RG_EXISTS=true
fi

# ── Code deploy identity ─────────────────────────────────────────────────────────────────
# An app registration whose federated credential trusts GitHub's tokens for workflow runs in
# the azure-editor environment. No secret: see docs/deploy.md.

say "Code deploy identity (environment $CODE_ENV)"
# The subject GitHub puts in the repository's tokens. Repositories created since July 2026, and
# older ones that opted in, use the immutable form with the owner and repository IDs
# (repo:owner@123/name@456); others use repo:owner/name. GitHub reports the prefix it uses.
oidc_json=
if $USE_GH && command -v gh >/dev/null; then
  oidc_json=$(gh api "repos/$REPO/actions/oidc/customization/sub" 2>/dev/null || true)
fi
if [ -z "$oidc_json" ] && command -v curl >/dev/null; then   # works without signing in for a public repository
  oidc_json=$(curl -fsS -H "Accept: application/vnd.github+json" \
    "https://api.github.com/repos/$REPO/actions/oidc/customization/sub" 2>/dev/null || true)
fi
SUBJECT_PREFIX=$(printf '%s' "$oidc_json" | tr -d '\n' | sed -n 's/.*"sub_claim_prefix" *: *"\([^"]*\)".*/\1/p')
if [ -z "$SUBJECT_PREFIX" ]; then
  SUBJECT_PREFIX="repo:$REPO"
  warn "Couldn't read the repository's OpenID Connect subject format from GitHub, so assuming $SUBJECT_PREFIX. If the deploy fails with AADSTS700213, sign in with gh auth login and run this again."
elif printf '%s' "$oidc_json" | grep -q '"use_default" *: *false'; then
  warn "The repository customizes its OpenID Connect subject claim. This script expects the default claims, ending in :environment:$CODE_ENV."
fi
SUBJECT="$SUBJECT_PREFIX:environment:$CODE_ENV"
PARAMS=$(printf '{"name": "github-%s", "issuer": "https://token.actions.githubusercontent.com", "subject": "%s", "audiences": ["api://AzureADTokenExchange"]}' \
  "$CODE_ENV" "$SUBJECT")
DEPLOY_CLIENT_ID=$(az ad app list --filter "displayName eq '$DEPLOY_APP'" --query "[0].appId" -o tsv)
DEPLOY_OBJECT_ID=
if [ -z "$DEPLOY_CLIENT_ID" ]; then
  if $DRY_RUN; then
    would "create app registration $DEPLOY_APP, its service principal and a federated credential for $SUBJECT"
  else
    DEPLOY_CLIENT_ID=$(az ad app create --display-name "$DEPLOY_APP" --sign-in-audience AzureADMyOrg --query appId -o tsv)
    info "Created app registration $DEPLOY_APP ($DEPLOY_CLIENT_ID)"
  fi
else
  info "App registration $DEPLOY_APP exists ($DEPLOY_CLIENT_ID)"
fi
if [ -n "$DEPLOY_CLIENT_ID" ]; then
  DEPLOY_OBJECT_ID=$(az ad sp show --id "$DEPLOY_CLIENT_ID" --query id -o tsv 2>/dev/null || true)
  if [ -z "$DEPLOY_OBJECT_ID" ]; then
    if $DRY_RUN; then
      would "create its service principal"
    else
      DEPLOY_OBJECT_ID=$(retry az ad sp create --id "$DEPLOY_CLIENT_ID" --query id -o tsv)
      info "Created its service principal"
    fi
  fi
  current=$(az ad app federated-credential list --id "$DEPLOY_CLIENT_ID" \
    --query "[?name=='github-$CODE_ENV'] | [0].subject" -o tsv)
  if [ -z "$current" ]; then
    if $DRY_RUN; then
      would "add a federated credential for $SUBJECT"
    else
      retry az ad app federated-credential create --id "$DEPLOY_CLIENT_ID" --parameters "$PARAMS" -o none
      info "Added a federated credential for $SUBJECT"
    fi
  elif [ "$current" != "$SUBJECT" ]; then
    if $DRY_RUN; then
      would "change its federated credential from $current to $SUBJECT"
    else
      az ad app federated-credential update --id "$DEPLOY_CLIENT_ID" \
        --federated-credential-id "github-$CODE_ENV" --parameters "$PARAMS" -o none
      info "Changed its federated credential to $SUBJECT"
    fi
  else
    info "Federated credential trusts $SUBJECT"
  fi
fi
info "main.bicep gives it Contributor on the Static Web App only."

# ── The Static Web App ───────────────────────────────────────────────────────────────────

say "Static Web App $APP (infra/main.bicep)"
export AZURE_STATIC_WEB_APP AZURE_DEPLOY_OBJECT_ID=$DEPLOY_OBJECT_ID
SITE_EXISTS=false
if $RG_EXISTS && az staticwebapp show --name "$APP" --resource-group "$RG" -o none 2>/dev/null; then SITE_EXISTS=true; fi
if ! $RG_EXISTS; then
  would "deploy infra/main.bicep to the new resource group (no preview: it doesn't exist yet)"
else
  az deployment group what-if --resource-group "$RG" --name main --parameters infra/main.bicepparam
  if $DRY_RUN; then
    would "deploy the changes above"
  elif confirm "Deploy these changes?"; then
    az deployment group create --resource-group "$RG" --name main --parameters infra/main.bicepparam -o none
    info "Deployed"
    SITE_EXISTS=true
  else
    info "Skipped the deploy."
  fi
fi
HOST_NAME= SITE_ID= EDITOR_URL=
if $SITE_EXISTS; then
  HOST_NAME=$(az staticwebapp show --name "$APP" --resource-group "$RG" --query defaultHostname -o tsv)
  SITE_ID=$(az staticwebapp show --name "$APP" --resource-group "$RG" --query id -o tsv)
  EDITOR_URL=https://$HOST_NAME
  info "The editor is at $EDITOR_URL"
fi

# ── Custom domain: attach it, and use it as the editor's address once it's ready ─────────

INVITE_HOST=$HOST_NAME
if [ -n "$DOMAIN" ] && $SITE_EXISTS; then
  if [ "$DOMAIN_STATUS" != Ready ]; then
    say "Custom domain $DOMAIN"
    rc=${DNS_RC:-}   # checked above, unless the app was only created by this run
    if [ -z "$rc" ]; then rc=0; check_cname "$HOST_NAME" || rc=$?; fi
    if [ "$rc" -eq 1 ]; then
      info "Using $EDITOR_URL until then: add the record and run this again."
    elif $DRY_RUN; then
      would "attach $DOMAIN to $APP, wait until it's ready, and use https://$DOMAIN as the editor's address"
    else
      if [ -z "$DOMAIN_STATUS" ] || [ "$DOMAIN_STATUS" = Failed ]; then
        az staticwebapp hostname set --name "$APP" --resource-group "$RG" --hostname "$DOMAIN" --no-wait -o none
        info "Attaching it. Azure validates the record and issues a certificate: a few minutes, up to an hour."
      else
        info "Attached, status $DOMAIN_STATUS"
      fi
      deadline=$((SECONDS + 900)) last=
      while :; do
        DOMAIN_STATUS=$(domain_status)
        case $DOMAIN_STATUS in Ready | Failed) break ;; esac
        [ "$SECONDS" -lt "$deadline" ] || break
        [ "$DOMAIN_STATUS" = "$last" ] || info "Waiting: ${DOMAIN_STATUS:-pending}"
        last=$DOMAIN_STATUS
        sleep 20
      done
      case $DOMAIN_STATUS in
        Ready) info "Ready" ;;
        Failed) warn "Azure couldn't validate $DOMAIN. Check the DNS record, then run this again. Using $EDITOR_URL for now." ;;
        *) warn "$DOMAIN is still ${DOMAIN_STATUS:-pending} after 15 minutes. Using $EDITOR_URL for now: run this again later to switch." ;;
      esac
    fi
  fi
  if [ "$DOMAIN_STATUS" = Ready ]; then
    EDITOR_URL=https://$DOMAIN
    INVITE_HOST=$DOMAIN
    info "The editor is at $EDITOR_URL"
  fi
fi

# Custom domains attached to the app but no longer in the env file. Detaching is left to you.
if $SITE_EXISTS; then
  for d in $(az staticwebapp hostname list --name "$APP" --resource-group "$RG" --query "[].name" -o tsv 2>/dev/null | tr -d '\r'); do
    [ "$d" != "$DOMAIN" ] || continue
    warn "$d is attached to $APP but isn't AZURE_CUSTOM_DOMAIN. To detach it:"
    warn "  az staticwebapp hostname delete --name $APP --resource-group $RG --hostname $d --yes"
  done
fi

# ── App settings ─────────────────────────────────────────────────────────────────────────
# The whole list, replaced. Sent from a file, so no secret is on a command line.

say "App settings"
SETTINGS=("RECIPEBOX_AUTH=swa" "RECIPEBOX_GITHUB_REPO=$REPO" "RECIPEBOX_GITHUB_TOKEN=$RECIPEBOX_GITHUB_TOKEN")
[ -z "$EDITOR_URL" ] || SETTINGS+=("RECIPEBOX_BASE_URL=$EDITOR_URL")
# The public site, where visitors who aren't signed in as admin are sent (and where Log out ends
# up). From the env file, or else GitHub Pages' address for the repository, as https.
PUBLIC_URL=${RECIPEBOX_PUBLIC_URL:-}
if [ -z "$PUBLIC_URL" ] && $USE_GH && command -v gh >/dev/null; then
  PUBLIC_URL=$(gh api "repos/$REPO/pages" --jq .html_url 2>/dev/null | tr -d '\r' || true)
  PUBLIC_URL=${PUBLIC_URL/#http:\/\//https://}
fi
PUBLIC_URL=${PUBLIC_URL%/}
if [ -n "$PUBLIC_URL" ]; then
  SETTINGS+=("RECIPEBOX_PUBLIC_URL=$PUBLIC_URL")
  info "Visitors who aren't signed in as admin go to the public site, $PUBLIC_URL"
else
  warn "No public site found: set RECIPEBOX_PUBLIC_URL in $ENV_FILE, or signed-out visitors browse a copy of the site at the editor's address."
fi
for name in RECIPEBOX_TITLE RECIPEBOX_AUTH_PROVIDERS RECIPEBOX_ADMIN_ROLE RECIPEBOX_GITHUB_BRANCH \
  RECIPEBOX_GITHUB_DRAFTS_BRANCH RECIPEBOX_GITHUB_PATH RECIPEBOX_API_TOKEN; do
  [ -z "${!name:-}" ] || SETTINGS+=("$name=${!name}")
done
[ -n "${RECIPEBOX_API_TOKEN:-}" ] || info "No RECIPEBOX_API_TOKEN: the REST API stays read-only."
NAMES=$(for pair in "${SETTINGS[@]}"; do printf '%s\n' "${pair%%=*}"; done | sort | tr '\n' ' ')
if ! $SITE_EXISTS; then
  would "set $NAMES"
elif $DRY_RUN; then
  would "replace the app settings with $NAMES"
else
  BODY=$(umask 077 && mktemp)
  TMP_FILES+=("$BODY")
  {
    printf '{"properties": {'
    sep=
    for pair in "${SETTINGS[@]}"; do
      printf '%s%s: %s' "$sep" "$(json_str "${pair%%=*}")" "$(json_str "${pair#*=}")"
      sep=', '
    done
    printf '}}\n'
  } > "$BODY"
  az rest --method put --url "https://management.azure.com$SITE_ID/config/appsettings?api-version=2024-04-01" \
    --body "@$BODY" -o none
  info "Set $NAMES"
fi

# ── Who may edit ─────────────────────────────────────────────────────────────────────────
# The admin role, by invitation. Nobody has it until they accept.

say "Editor admin (role $ROLE)"
INVITEE=${AZURE_ADMIN_INVITE:-}
if [ -z "$INVITEE" ] && [ "${PROVIDERS[0]}" = github ] && command -v gh >/dev/null; then
  INVITEE=$(gh api user --jq .login 2>/dev/null || true)
fi
if [ -z "$INVITEE" ]; then
  warn "Set AZURE_ADMIN_INVITE to your $PROVIDER user name (an email address for aad) to be invited as the editor's admin."
elif ! $SITE_EXISTS; then
  would "invite $INVITEE ($PROVIDER) to the $ROLE role"
else
  roles=$(az staticwebapp users list --name "$APP" --resource-group "$RG" \
    --query "[?userDetails=='$INVITEE' || displayName=='$INVITEE'].roles" -o tsv | tr -d '\r')
  if [[ ",${roles//[[:space:]]/}," == *",$ROLE,"* ]]; then
    info "$INVITEE already has the $ROLE role"
  elif $DRY_RUN; then
    would "invite $INVITEE ($PROVIDER) to the $ROLE role"
  else
    link=$(az staticwebapp users invite --name "$APP" --resource-group "$RG" \
      --authentication-provider "$PROVIDER" --user-details "$INVITEE" --roles "$ROLE" --domain "$INVITE_HOST" \
      --invitation-expiration-in-hours 168 --query invitationUrl -o tsv)
    info "Invited $INVITEE ($PROVIDER) to the $ROLE role. Open this link, signed in as $INVITEE, within 7 days:"
    info "  $link"
  fi
fi

# ── GitHub ───────────────────────────────────────────────────────────────────────────────

say "GitHub repository $REPO"
VARIABLES=(
  "AZURE_STATIC_WEB_APP=$APP"
  "AZURE_RESOURCE_GROUP=$RG"
  "AZURE_TENANT_ID=$TENANT_ID"
  "AZURE_SUBSCRIPTION_ID=$SUBSCRIPTION_ID"
  "AZURE_CLIENT_ID=$DEPLOY_CLIENT_ID"
  "RECIPEBOX_EDITOR_URL=$EDITOR_URL"
  "RECIPEBOX_AUTH_PROVIDERS=${RECIPEBOX_AUTH_PROVIDERS:-}"   # the workflow builds the sign-in config
)

if $USE_GH && ! { command -v gh >/dev/null && gh auth status >/dev/null 2>&1; }; then
  warn "The gh CLI isn't installed or signed in, so the variables are printed instead."
  USE_GH=false
fi

if ! $USE_GH || $DRY_RUN; then
  info "Under Settings → Secrets and variables → Actions → Variables, set:"
  for pair in "${VARIABLES[@]}"; do
    if [ -n "${pair#*=}" ]; then info "  $pair"; fi
  done
  info "Under Settings → Environments, create $CODE_ENV, limited to the main branch."
  if ! $DRY_RUN; then
    info "Then run \"Deploy editor to Azure\" from the Actions tab to deploy the code."
    [ -z "$DOMAIN" ] || info "If RECIPEBOX_EDITOR_URL changed, also run the Pages workflow, so the site's Admin login link follows."
    exit 0
  fi
fi

if $DRY_RUN; then
  say "Dry run finished. Run again without --dry-run to make these changes."
  exit 0
fi

# The environment is created once, limited to main. An existing one is left alone, so
# protection rules you added, such as required reviewers, stay.
if gh api "repos/$REPO/environments/$CODE_ENV" --silent 2>/dev/null; then
  info "Environment $CODE_ENV exists"
else
  gh api --method PUT "repos/$REPO/environments/$CODE_ENV" --silent --input - <<'JSON'
{"deployment_branch_policy": {"protected_branches": false, "custom_branch_policies": true}}
JSON
  gh api --method POST "repos/$REPO/environments/$CODE_ENV/deployment-branch-policies" \
    -f name=main -f type=branch --silent
  info "Created environment $CODE_ENV, limited to the main branch"
fi

OLD_EDITOR_URL=$(gh variable get RECIPEBOX_EDITOR_URL --repo "$REPO" 2>/dev/null || true)
for pair in "${VARIABLES[@]}"; do
  [ -n "${pair#*=}" ] || continue
  gh variable set "${pair%%=*}" --repo "$REPO" --body "${pair#*=}"
done
info "Set the repository variables."

# The public site's Admin login link is built from RECIPEBOX_EDITOR_URL, so rebuild it on a change.
if [ -n "$EDITOR_URL" ] && [ "$EDITOR_URL" != "$OLD_EDITOR_URL" ]; then
  if gh workflow run pages.yml --repo "$REPO" --ref main 2>/dev/null; then
    info "The editor's address changed: started the Pages build, so the site's Admin login link follows."
  else
    warn "The editor's address changed. Run the Pages workflow from the Actions tab, so the site's Admin login link follows."
  fi
fi

if $SITE_EXISTS; then
  if gh workflow run azure-editor.yml --repo "$REPO" --ref main 2>/dev/null; then
    info "Started the \"Deploy editor to Azure\" workflow to deploy the code."
  else
    warn "Couldn't start \"Deploy editor to Azure\". Push .github/workflows/ to main, then run it from the Actions tab."
  fi
  say "Primed. Open $EDITOR_URL/login/ once the code deploy finishes (Actions tab)."
  if [ -n "$DOMAIN" ] && [ "$INVITE_HOST" = "$DOMAIN" ] && [ "$OLD_EDITOR_URL" != "$EDITOR_URL" ]; then
    info "New address: sign out and in again there. If it says your account isn't allowed, see docs/deploy.md, Troubleshooting."
  fi
else
  say "Primed, apart from the Static Web App: run again to deploy it."
fi
