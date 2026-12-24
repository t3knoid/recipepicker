<#
.SYNOPSIS
Primes Azure and GitHub for the Recipe Box editor on Azure Static Web Apps. PowerShell version of infra/prime.sh.

.DESCRIPTION
The setup that needs your own rights (Owner of the subscription, or of the resource group). Afterwards .github/workflows/azure-editor.yml deploys the editor's code on every push, signing in with OpenID Connect and no stored password.

Safe to run again: it finds what exists and creates only what is missing. Each run also sets the editor's app settings from the env file, which is how you change a setting or a secret: the env file must hold the GitHub token every time.

With AZURE_CUSTOM_DOMAIN set, it also attaches that domain (after checking its CNAME record) and makes it the editor's address.

What it creates is listed in docs/deploy.md ("What priming creates"). infra/prime.sh and the Ansible role recipepicker_editor prime the same way: keep all three in step.

Runs in Windows PowerShell 5.1 and PowerShell 7. If scripts are blocked, run it with

  powershell -ExecutionPolicy Bypass -File infra\prime.ps1

.PARAMETER EnvFile
Settings and secrets to use (default: .env.azure). The same file infra/prime.sh reads:

KEY='value' lines. Single-quoted values are taken literally; $VAR isn't expanded.

.PARAMETER DryRun
Report what would change; create nothing.

.PARAMETER Yes
Deploy without asking after the preview.

.PARAMETER NoGitHub
Don't use the gh CLI; print the repository variables to set instead.

.EXAMPLE
infra\prime.ps1 -DryRun

.EXAMPLE
infra\prime.ps1
#>
[CmdletBinding()]
param(
    [string]$EnvFile = '.env.azure',
    [switch]$DryRun,
    [switch]$Yes,
    [switch]$NoGitHub
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

# --- Output ------------------------------------------------------------------------------

function Write-Step([string]$Message) { Write-Host ''; Write-Host "==> $Message" }
function Write-Info([string]$Message) { Write-Host "    $Message" }
function Write-Warn([string]$Message) { Write-Host "    WARNING: $Message" -ForegroundColor Yellow }
function Write-Would([string]$Message) { Write-Info "[dry run] would $Message" }

# Stops the script with a message; caught at the bottom of the file.
function Stop-Prime([string]$Message) { throw $Message }

# --- Native commands ---------------------------------------------------------------------
# az and gh signal failure only through their exit code. Windows PowerShell 5.1 also turns
# their error output into errors that $ErrorActionPreference = 'Stop' would throw on, so it
# is relaxed around each call.

$script:NativeExit = 0

# Runs a command and returns its trimmed output. Throws when it fails, unless -AllowFail;
# the exit code is then in $script:NativeExit. -Quiet hides the command's error output.
function Invoke-Native {
    param(
        [Parameter(Mandatory)][string]$Command,
        [Parameter(Mandatory)][string[]]$Arguments,
        [switch]$AllowFail,
        [switch]$Quiet
    )
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        if ($Quiet) { $output = & $Command @Arguments 2>$null } else { $output = & $Command @Arguments }
        $script:NativeExit = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $previous
    }
    if ($script:NativeExit -ne 0 -and -not $AllowFail) {
        throw "$Command $($Arguments[0..([Math]::Min(2, $Arguments.Count - 1))] -join ' ') failed (exit code $script:NativeExit)."
    }
    if ($null -eq $output) { return '' }
    return ((@($output) | ForEach-Object { "$_" }) -join "`n").Trim()
}

# Simple functions on purpose: $args passes -o, --query and the like through to az untouched.
function Invoke-Az { Invoke-Native az ([string[]]$args) }
function Test-Az {
    $null = Invoke-Native az ([string[]]$args) -AllowFail -Quiet
    return $script:NativeExit -eq 0
}
# Output of a lookup that may legitimately fail (empty when it does).
function Get-AzValue {
    $value = Invoke-Native az ([string[]]$args) -AllowFail -Quiet
    if ($script:NativeExit -ne 0) { return '' }
    return $value
}

# Entra ID objects take a few seconds to replicate, so a call right after creating one can fail.
function Invoke-Retry([scriptblock]$Block) {
    for ($i = 1; $i -le 8; $i++) {
        try { return & $Block }
        catch { if ($i -eq 8) { throw }; Start-Sleep -Seconds 5 }
    }
}

function Confirm-Deploy([string]$Question) {
    if ($Yes) { return $true }
    if ([Console]::IsInputRedirected) {
        Stop-Prime 'Not running in a terminal: pass -Yes to deploy without asking.'
    }
    $answer = Read-Host "$Question [y/N]"
    return $answer -match '^[yY]'
}

# The CNAME target of a DNS name, lower case without the final dot; '' if it has none, $null when
# there's no way to look it up. The name gets a final dot so no search domain is appended.
function Get-CnameTarget([string]$Name) {
    if (Get-Command Resolve-DnsName -ErrorAction SilentlyContinue) {
        try {
            $record = @(Resolve-DnsName -Name "$Name." -Type CNAME -DnsOnly -ErrorAction Stop |
                    Where-Object { "$($_.Type)" -eq 'CNAME' }) | Select-Object -First 1
        } catch { return '' }   # the name doesn't exist
        if ($record) { return "$($record.NameHost)".TrimEnd('.').ToLowerInvariant() }
        return ''
    }
    if (Get-Command dig -ErrorAction SilentlyContinue) {
        $out = Invoke-Native dig @('+short', 'CNAME', "$Name.") -AllowFail -Quiet
        return "$(@($out -split "`n")[0])".Trim().TrimEnd('.').ToLowerInvariant()
    }
    if (Get-Command nslookup -ErrorAction SilentlyContinue) {
        $out = Invoke-Native nslookup @('-type=CNAME', "$Name.") -AllowFail -Quiet
        $line = @($out -split "`n" | Where-Object { $_ -match 'canonical name\s*=\s*(\S+)' }) | Select-Object -First 1
        if ($line -and $line -match 'canonical name\s*=\s*(\S+)') { return $Matches[1].TrimEnd('.').ToLowerInvariant() }
        return ''
    }
    return $null
}

function New-TempJson([string]$Json) {
    $path = [IO.Path]::GetTempFileName()
    [IO.File]::WriteAllText($path, $Json, (New-Object Text.UTF8Encoding $false))
    $script:TempFiles += $path
    return $path
}

# --- Env file ----------------------------------------------------------------------------
# Reads the KEY='value' lines that infra/prime.sh sources with bash. Values go into this
# process's environment, where az reads them for infra/main.bicepparam; the previous values
# are restored when the script ends, so no secret stays behind in your session.

$script:SavedEnv = @{}
$script:TempFiles = @()

function Set-ProcessEnv([string]$Name, [string]$Value) {
    if (-not $script:SavedEnv.ContainsKey($Name)) {
        $script:SavedEnv[$Name] = [Environment]::GetEnvironmentVariable($Name, 'Process')
    }
    [Environment]::SetEnvironmentVariable($Name, $Value, 'Process')
}

function Get-Setting([string]$Name, [string]$Default = '') {
    $value = [Environment]::GetEnvironmentVariable($Name, 'Process')
    if ([string]::IsNullOrEmpty($value)) { return $Default }
    return $value
}

function Import-EnvFile([string]$Path) {
    $lineNumber = 0
    foreach ($line in [IO.File]::ReadAllLines($Path)) {
        $lineNumber++
        if ($line -match '^\s*(#|$)') { continue }
        if ($line -notmatch '^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)=(.*)$') {
            Stop-Prime "${Path}, line ${lineNumber}: expected KEY=value."
        }
        $name = $Matches[1]
        $rest = $Matches[2]
        if ($rest -match "^'([^']*)'") {
            $value = $Matches[1]                                  # literal
        } elseif ($rest -match '^"((?:[^"\\]|\\.)*)"') {
            $value = $Matches[1] -replace '\\(["\\$`])', '$1'     # basic escapes; no $VAR expansion
        } else {
            $value = ($rest -replace '\s+#.*$', '').Trim()        # unquoted; drop a trailing comment
        }
        Set-ProcessEnv $name $value
    }
}

# --- Priming -----------------------------------------------------------------------------

# Settings from the App Service setup, which the Static Web Apps editor doesn't use.
$ObsoleteSettings = 'AZURE_WEBAPP_NAME', 'AZURE_APP_SERVICE_SKU', 'AZURE_ADMIN_OBJECT_ID', 'AZURE_DEPLOY_INFRA',
    'AZURE_INFRA_APP_NAME', 'RECIPEBOX_SECRET_KEY', 'RECIPEBOX_ADMIN_PASSWORD_HASH', 'RECIPEBOX_PASSWORD_LOGIN',
    'RECIPEBOX_ENTRA_TENANT_ID', 'RECIPEBOX_ENTRA_CLIENT_ID', 'RECIPEBOX_ENTRA_CLIENT_SECRET', 'RECIPEBOX_ENTRA_ADMINS'

# Optional settings passed to the editor as they are, when set in the env file.
$PassedSettings = 'RECIPEBOX_TITLE', 'RECIPEBOX_AUTH_PROVIDERS', 'RECIPEBOX_ADMIN_ROLE', 'RECIPEBOX_GITHUB_BRANCH',
    'RECIPEBOX_GITHUB_DRAFTS_BRANCH', 'RECIPEBOX_GITHUB_PATH', 'RECIPEBOX_API_TOKEN'

$Regions = 'centralus', 'eastus2', 'westus2', 'westeurope', 'eastasia'   # must match main.bicep
$ProviderNames = @{ github = 'GitHub'; aad = 'AAD' }                          # az staticwebapp users names

function Invoke-Prime {
    # Settings
    if (-not (Test-Path -LiteralPath $EnvFile -PathType Leaf)) {
        Stop-Prime "$EnvFile not found. Make it as in docs/deploy.md, step 2."
    }
    $envPath = (Resolve-Path -LiteralPath $EnvFile).Path
    Push-Location (Split-Path -Parent $PSScriptRoot)   # the repository root, for infra/main.bicepparam
    $script:Pushed = $true

    Import-EnvFile $envPath

    $app = Get-Setting AZURE_STATIC_WEB_APP
    if (-not $app) {
        if (Get-Setting AZURE_WEBAPP_NAME) {
            Stop-Prime "$envPath is from the App Service setup. Rename AZURE_WEBAPP_NAME to AZURE_STATIC_WEB_APP (docs/deploy.md, step 2)."
        }
        Stop-Prime "Set AZURE_STATIC_WEB_APP in $envPath."
    }
    $repo = Get-Setting RECIPEBOX_GITHUB_REPO
    if ($repo -notmatch '^[^/\s]+/[^/\s]+$') { Stop-Prime "Set RECIPEBOX_GITHUB_REPO in $envPath to owner/name." }
    if (-not (Get-Setting RECIPEBOX_GITHUB_TOKEN)) {
        Stop-Prime "Set RECIPEBOX_GITHUB_TOKEN in ${envPath}: every run sets the editor's settings from this file (docs/deploy.md, step 1)."
    }
    $location = Get-Setting AZURE_LOCATION 'eastus2'
    if ($Regions -notcontains $location) {
        Stop-Prime "AZURE_LOCATION is $location, but Static Web Apps is only offered in $($Regions -join ', ')."
    }
    Set-ProcessEnv AZURE_LOCATION $location
    $providers = @((Get-Setting RECIPEBOX_AUTH_PROVIDERS 'github').ToLowerInvariant().Split(',') |
            ForEach-Object { $_.Trim() } | Where-Object { $_ })
    foreach ($p in $providers) {
        if (-not $ProviderNames.ContainsKey($p)) { Stop-Prime "RECIPEBOX_AUTH_PROVIDERS can list github and aad, not $p." }
    }
    $role = Get-Setting RECIPEBOX_ADMIN_ROLE 'admin'

    # Optional custom domain for the editor, such as edit.recipes.example.com (a subdomain: Static
    # Web Apps validates it with a CNAME record). Accepted with or without https:// and a final slash.
    $domainSetting = Get-Setting AZURE_CUSTOM_DOMAIN
    $domain = ($domainSetting.ToLowerInvariant() -replace '^https?://', '' -replace '/.*$', '').TrimEnd('.')
    if ($domain) {
        if ($domain -notmatch '^([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z]([a-z0-9-]*[a-z0-9])?$') {
            Stop-Prime "AZURE_CUSTOM_DOMAIN must be a host name such as edit.recipes.example.com, not $domainSetting."
        }
        if ($domain -notlike '*.*.*') {
            Stop-Prime "AZURE_CUSTOM_DOMAIN must be a subdomain such as edit.${domain}: a CNAME record can't sit at the root of a domain."
        }
    }

    $rg = Get-Setting AZURE_RESOURCE_GROUP "rg-$app"
    $deployApp = Get-Setting AZURE_DEPLOY_APP_NAME 'recipebox-deploy'
    $codeEnv = 'azure-editor'     # must match .github/workflows/azure-editor.yml

    $obsolete = @($ObsoleteSettings | Where-Object { Get-Setting $_ })
    if ($obsolete.Count -gt 0) {
        Write-Warn "Not used by the Static Web Apps editor, so ignored; remove them from ${envPath}: $($obsolete -join ' ')"
    }

    if ($DryRun) { Write-Step 'Dry run: nothing will be created or changed.' }

    # Azure sign-in
    Write-Step 'Azure account'
    if (-not (Get-Command az -ErrorAction SilentlyContinue)) {
        Stop-Prime 'Install the Azure CLI: https://learn.microsoft.com/cli/azure/install-azure-cli'
    }
    if (-not (Test-Az account show -o none)) { Stop-Prime 'Sign in first with az login.' }
    $subscriptionSetting = Get-Setting AZURE_SUBSCRIPTION_ID
    if ($subscriptionSetting) { Invoke-Az account set --subscription $subscriptionSetting | Out-Null }
    $tenantId = Invoke-Az account show --query tenantId -o tsv
    $subscriptionId = Invoke-Az account show --query id -o tsv
    Write-Info "Subscription $(Invoke-Az account show --query name -o tsv) ($subscriptionId)"

    # Custom domain: the DNS check, before anything changes
    $getDomainStatus = { Get-AzValue staticwebapp hostname show --name $app --resource-group $rg --hostname $domain --query status -o tsv }
    # 0: the domain is a CNAME for the host. 1: it isn't, and the record to add is printed. 3: no lookup tool.
    $checkCname = {
        param([string]$Target)
        $found = Get-CnameTarget $domain
        if ($null -eq $found) {
            Write-Warn 'No way to look up DNS records here, so Azure checks the record instead.'
            return 3
        }
        if ($found -eq $Target) { Write-Info "DNS: $domain is a CNAME for $Target"; return 0 }
        if (-not $found) { Write-Info "DNS: $domain has no CNAME record." } else { Write-Info "DNS: $domain is a CNAME for $found, not $Target." }
        Write-Info "Add this record where the domain's DNS is hosted. Most providers want the name without the"
        Write-Info 'zone (edit.recipes for edit.recipes.example.com). If the provider can proxy traffic'
        Write-Info "(Cloudflare's orange cloud), set the record to DNS only."
        Write-Info "  Type CNAME   Name $domain   Target $Target"
        return 1
    }
    $domainStatus = ''
    $dnsResult = $null
    if ($domain) {
        Write-Step "Custom domain $domain"
        $currentHost = Get-AzValue staticwebapp show --name $app --resource-group $rg --query defaultHostname -o tsv
        if (-not $currentHost) {
            Write-Info "The Static Web App doesn't exist yet. The address the CNAME record must point to is shown once it's deployed."
        } else {
            $domainStatus = & $getDomainStatus
            if ($domainStatus -eq 'Ready') {
                Write-Info "Attached to $app and ready"
            } else {
                $dnsResult = & $checkCname $currentHost
                if ($dnsResult -eq 1) {
                    if (-not $DryRun) {
                        Stop-Prime "Add the DNS record above, wait until Resolve-DnsName $domain -Type CNAME shows it, then run this again. Nothing was changed."
                    }
                    Write-Warn 'A real run stops here until the record exists.'
                }
            }
        }
    }

    # Resource group
    Write-Step "Resource group $rg"
    if (Test-Az group show --name $rg -o none) {
        Write-Info 'Exists'
        $rgExists = $true
    } elseif ($DryRun) {
        Write-Would "create it in $location"
        $rgExists = $false
    } else {
        Invoke-Az group create --name $rg --location $location -o none | Out-Null
        Write-Info "Created in $location"
        $rgExists = $true
    }

    # Code deploy identity: an app registration whose federated credential trusts GitHub's tokens
    # for workflow runs in the azure-editor environment. No secret: see docs/deploy.md.
    Write-Step "Code deploy identity (environment $codeEnv)"
    # The subject GitHub puts in the repository's tokens. Repositories created since July 2026, and
    # older ones that opted in, use the immutable form with the owner and repository IDs
    # (repo:owner@123/name@456); others use repo:owner/name. GitHub reports the prefix it uses.
    $oidc = $null
    if (-not $NoGitHub -and (Get-Command gh -ErrorAction SilentlyContinue)) {
        $json = Invoke-Native gh @('api', "repos/$repo/actions/oidc/customization/sub") -AllowFail -Quiet
        if ($script:NativeExit -eq 0 -and $json) { $oidc = $json | ConvertFrom-Json }
    }
    if (-not $oidc) {
        # Works without signing in for a public repository.
        try {
            [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
            $oidc = Invoke-RestMethod -Uri "https://api.github.com/repos/$repo/actions/oidc/customization/sub" `
                -Headers @{ Accept = 'application/vnd.github+json' } -UseBasicParsing
        } catch { $oidc = $null }
    }
    if ($oidc -and $oidc.sub_claim_prefix) {
        $subjectPrefix = $oidc.sub_claim_prefix
        if ($oidc.use_default -eq $false) {
            Write-Warn "The repository customizes its OpenID Connect subject claim. This script expects the default claims, ending in :environment:$codeEnv."
        }
    } else {
        $subjectPrefix = "repo:$repo"
        Write-Warn "Couldn't read the repository's OpenID Connect subject format from GitHub, so assuming $subjectPrefix. If the deploy fails with AADSTS700213, sign in with gh auth login and run this again."
    }
    $subject = "${subjectPrefix}:environment:$codeEnv"
    # A file, not an argument: Windows PowerShell and az.cmd would mangle the JSON's quotes.
    $params = New-TempJson (@{
            name      = "github-$codeEnv"
            issuer    = 'https://token.actions.githubusercontent.com'
            subject   = $subject
            audiences = @('api://AzureADTokenExchange')
        } | ConvertTo-Json -Compress)
    $deployClient = Invoke-Az ad app list --filter "displayName eq '$deployApp'" --query '[0].appId' -o tsv
    $deployObject = ''
    if (-not $deployClient) {
        if ($DryRun) {
            Write-Would "create app registration $deployApp, its service principal and a federated credential for $subject"
        } else {
            $deployClient = Invoke-Az ad app create --display-name $deployApp --sign-in-audience AzureADMyOrg --query appId -o tsv
            Write-Info "Created app registration $deployApp ($deployClient)"
        }
    } else {
        Write-Info "App registration $deployApp exists ($deployClient)"
    }
    if ($deployClient) {
        $deployObject = Get-AzValue ad sp show --id $deployClient --query id -o tsv
        if (-not $deployObject) {
            if ($DryRun) {
                Write-Would 'create its service principal'
            } else {
                $deployObject = Invoke-Retry { Invoke-Az ad sp create --id $deployClient --query id -o tsv }
                Write-Info 'Created its service principal'
            }
        }
        $current = Invoke-Az ad app federated-credential list --id $deployClient `
            --query "[?name=='github-$codeEnv'] | [0].subject" -o tsv
        if (-not $current) {
            if ($DryRun) {
                Write-Would "add a federated credential for $subject"
            } else {
                Invoke-Retry { Invoke-Az ad app federated-credential create --id $deployClient --parameters "@$params" -o none } | Out-Null
                Write-Info "Added a federated credential for $subject"
            }
        } elseif ($current -ne $subject) {
            if ($DryRun) {
                Write-Would "change its federated credential from $current to $subject"
            } else {
                Invoke-Az ad app federated-credential update --id $deployClient `
                    --federated-credential-id "github-$codeEnv" --parameters "@$params" -o none | Out-Null
                Write-Info "Changed its federated credential to $subject"
            }
        } else {
            Write-Info "Federated credential trusts $subject"
        }
    }
    Write-Info 'main.bicep gives it Contributor on the Static Web App only.'

    # The Static Web App
    Write-Step "Static Web App $app (infra/main.bicep)"
    Set-ProcessEnv AZURE_DEPLOY_OBJECT_ID $deployObject
    $siteExists = $rgExists -and (Test-Az staticwebapp show --name $app --resource-group $rg -o none)
    if (-not $rgExists) {
        Write-Would "deploy infra/main.bicep to the new resource group (no preview: it doesn't exist yet)"
    } else {
        & az deployment group what-if --resource-group $rg --name main --parameters infra/main.bicepparam | Out-Host
        if ($LASTEXITCODE -ne 0) { Stop-Prime 'The preview (what-if) failed; see the error above.' }
        if ($DryRun) {
            Write-Would 'deploy the changes above'
        } elseif (Confirm-Deploy 'Deploy these changes?') {
            Invoke-Az deployment group create --resource-group $rg --name main `
                --parameters infra/main.bicepparam -o none | Out-Null
            Write-Info 'Deployed'
            $siteExists = $true
        } else {
            Write-Info 'Skipped the deploy.'
        }
    }
    $hostName = ''
    $siteId = ''
    if ($siteExists) {
        $hostName = Invoke-Az staticwebapp show --name $app --resource-group $rg --query defaultHostname -o tsv
        $siteId = Invoke-Az staticwebapp show --name $app --resource-group $rg --query id -o tsv
        Write-Info "The editor is at https://$hostName"
    }
    $editorUrl = if ($hostName) { "https://$hostName" } else { '' }

    # Custom domain: attach it, and use it as the editor's address once it's ready
    $inviteHost = $hostName
    if ($domain -and $siteExists) {
        if ($domainStatus -ne 'Ready') {
            Write-Step "Custom domain $domain"
            $result = if ($null -ne $dnsResult) { $dnsResult } else { & $checkCname $hostName }   # checked above, unless this run created the app
            if ($result -eq 1) {
                Write-Info "Using $editorUrl until then: add the record and run this again."
            } elseif ($DryRun) {
                Write-Would "attach $domain to $app, wait until it's ready, and use https://$domain as the editor's address"
            } else {
                if (-not $domainStatus -or $domainStatus -eq 'Failed') {
                    Invoke-Az staticwebapp hostname set --name $app --resource-group $rg --hostname $domain --no-wait -o none | Out-Null
                    Write-Info 'Attaching it. Azure validates the record and issues a certificate: a few minutes, up to an hour.'
                } else {
                    Write-Info "Attached, status $domainStatus"
                }
                $deadline = (Get-Date).AddMinutes(15)
                $last = $null
                while ($true) {
                    $domainStatus = & $getDomainStatus
                    if ($domainStatus -eq 'Ready' -or $domainStatus -eq 'Failed' -or (Get-Date) -ge $deadline) { break }
                    if ($domainStatus -ne $last) { Write-Info "Waiting: $(if ($domainStatus) { $domainStatus } else { 'pending' })" }
                    $last = $domainStatus
                    Start-Sleep -Seconds 20
                }
                if ($domainStatus -eq 'Ready') {
                    Write-Info 'Ready'
                } elseif ($domainStatus -eq 'Failed') {
                    Write-Warn "Azure couldn't validate $domain. Check the DNS record, then run this again. Using $editorUrl for now."
                } else {
                    Write-Warn "$domain is still $(if ($domainStatus) { $domainStatus } else { 'pending' }) after 15 minutes. Using $editorUrl for now: run this again later to switch."
                }
            }
        }
        if ($domainStatus -eq 'Ready') {
            $editorUrl = "https://$domain"
            $inviteHost = $domain
            Write-Info "The editor is at $editorUrl"
        }
    }

    # Custom domains attached to the app but no longer in the env file. Detaching is left to you.
    if ($siteExists) {
        $attached = Get-AzValue staticwebapp hostname list --name $app --resource-group $rg --query '[].name' -o tsv
        foreach ($d in @($attached -split "`n" | ForEach-Object { $_.Trim() } | Where-Object { $_ })) {
            if ($d -eq $domain) { continue }
            Write-Warn "$d is attached to $app but isn't AZURE_CUSTOM_DOMAIN. To detach it:"
            Write-Warn "  az staticwebapp hostname delete --name $app --resource-group $rg --hostname $d --yes"
        }
    }

    # App settings: the whole list, replaced. Sent from a file, so no secret is on a command line.
    Write-Step 'App settings'
    $settings = [ordered]@{
        RECIPEBOX_AUTH         = 'swa'
        RECIPEBOX_GITHUB_REPO  = $repo
        RECIPEBOX_GITHUB_TOKEN = (Get-Setting RECIPEBOX_GITHUB_TOKEN)
    }
    if ($editorUrl) { $settings['RECIPEBOX_BASE_URL'] = $editorUrl }
    # The public site, where visitors who aren't signed in as admin are sent (and where Log out ends
    # up). From the env file, or else GitHub Pages' address for the repository, as https.
    $publicUrl = Get-Setting RECIPEBOX_PUBLIC_URL
    if (-not $publicUrl -and -not $NoGitHub -and (Get-Command gh -ErrorAction SilentlyContinue)) {
        $publicUrl = Invoke-Native gh @('api', "repos/$repo/pages", '--jq', '.html_url') -AllowFail -Quiet
        if ($script:NativeExit -ne 0) { $publicUrl = '' }
        $publicUrl = $publicUrl -replace '^http://', 'https://'
    }
    $publicUrl = $publicUrl.TrimEnd('/')
    if ($publicUrl) {
        $settings['RECIPEBOX_PUBLIC_URL'] = $publicUrl
        Write-Info "Visitors who aren't signed in as admin go to the public site, $publicUrl"
    } else {
        Write-Warn "No public site found: set RECIPEBOX_PUBLIC_URL in ${envPath}, or signed-out visitors browse a copy of the site at the editor's address."
    }
    foreach ($name in $PassedSettings) {
        $value = Get-Setting $name
        if ($value) { $settings[$name] = $value }
    }
    if (-not $settings.Contains('RECIPEBOX_API_TOKEN')) {
        Write-Info 'No RECIPEBOX_API_TOKEN: the REST API stays read-only.'
    }
    $names = ($settings.Keys | Sort-Object) -join ' '
    if (-not $siteExists) {
        Write-Would "set $names"
    } elseif ($DryRun) {
        Write-Would "replace the app settings with $names"
    } else {
        $body = New-TempJson (@{ properties = $settings } | ConvertTo-Json -Compress)
        Invoke-Az rest --method put --url "https://management.azure.com$siteId/config/appsettings?api-version=2024-04-01" `
            --body "@$body" -o none | Out-Null
        Write-Info "Set $names"
    }

    # Who may edit: the admin role, by invitation. Nobody has it until they accept.
    Write-Step "Editor admin (role $role)"
    $invitee = Get-Setting AZURE_ADMIN_INVITE
    $provider = $ProviderNames[$providers[0]]
    if (-not $invitee -and $providers[0] -eq 'github' -and (Get-Command gh -ErrorAction SilentlyContinue)) {
        $invitee = Invoke-Native gh @('api', 'user', '--jq', '.login') -AllowFail -Quiet
        if ($script:NativeExit -ne 0) { $invitee = '' }
    }
    if (-not $invitee) {
        Write-Warn "Set AZURE_ADMIN_INVITE to your $provider user name (an email address for aad) to be invited as the editor's admin."
    } elseif (-not $siteExists) {
        Write-Would "invite $invitee ($provider) to the $role role"
    } else {
        $roles = Invoke-Az staticwebapp users list --name $app --resource-group $rg `
            --query "[?userDetails=='$invitee' || displayName=='$invitee'].roles" -o tsv
        if (($roles -split '[,\s]+') -contains $role) {
            Write-Info "$invitee already has the $role role"
        } elseif ($DryRun) {
            Write-Would "invite $invitee ($provider) to the $role role"
        } else {
            $link = Invoke-Az staticwebapp users invite --name $app --resource-group $rg `
                --authentication-provider $provider --user-details $invitee --roles $role --domain $inviteHost `
                --invitation-expiration-in-hours 168 --query invitationUrl -o tsv
            Write-Info "Invited $invitee ($provider) to the $role role. Open this link, signed in as $invitee, within 7 days:"
            Write-Info "  $link"
        }
    }

    # GitHub
    Write-Step "GitHub repository $repo"
    $variables = [ordered]@{
        AZURE_STATIC_WEB_APP     = $app
        AZURE_RESOURCE_GROUP     = $rg
        AZURE_TENANT_ID          = $tenantId
        AZURE_SUBSCRIPTION_ID    = $subscriptionId
        AZURE_CLIENT_ID          = $deployClient
        RECIPEBOX_EDITOR_URL     = $editorUrl
        RECIPEBOX_AUTH_PROVIDERS = (Get-Setting RECIPEBOX_AUTH_PROVIDERS)   # the workflow builds the sign-in config
    }

    $useGh = -not $NoGitHub
    if ($useGh) {
        $ghReady = [bool](Get-Command gh -ErrorAction SilentlyContinue)
        if ($ghReady) { $null = Invoke-Native gh @('auth', 'status') -AllowFail -Quiet; $ghReady = $script:NativeExit -eq 0 }
        if (-not $ghReady) {
            Write-Warn "The gh CLI isn't installed or signed in, so the variables are printed instead."
            $useGh = $false
        }
    }

    if (-not $useGh -or $DryRun) {
        Write-Info 'Under Settings -> Secrets and variables -> Actions -> Variables, set:'
        foreach ($entry in $variables.GetEnumerator()) {
            if ($entry.Value) { Write-Info "  $($entry.Key)=$($entry.Value)" }
        }
        Write-Info "Under Settings -> Environments, create $codeEnv, limited to the main branch."
        if (-not $DryRun) {
            Write-Info 'Then run "Deploy editor to Azure" from the Actions tab to deploy the code.'
            if ($domain) { Write-Info "If RECIPEBOX_EDITOR_URL changed, also run the Pages workflow, so the site's Admin login link follows." }
            return
        }
    }

    if ($DryRun) {
        Write-Step 'Dry run finished. Run again without -DryRun to make these changes.'
        return
    }

    # The environment is created once, limited to main. An existing one is left alone, so
    # protection rules you added, such as required reviewers, stay.
    $policy = New-TempJson '{"deployment_branch_policy": {"protected_branches": false, "custom_branch_policies": true}}'
    $null = Invoke-Native gh @('api', "repos/$repo/environments/$codeEnv", '--silent') -AllowFail -Quiet
    if ($script:NativeExit -eq 0) {
        Write-Info "Environment $codeEnv exists"
    } else {
        Invoke-Native gh @('api', '--method', 'PUT', "repos/$repo/environments/$codeEnv", '--silent', '--input', $policy) | Out-Null
        Invoke-Native gh @('api', '--method', 'POST', "repos/$repo/environments/$codeEnv/deployment-branch-policies",
            '-f', 'name=main', '-f', 'type=branch', '--silent') | Out-Null
        Write-Info "Created environment $codeEnv, limited to the main branch"
    }

    $oldEditorUrl = Invoke-Native gh @('variable', 'get', 'RECIPEBOX_EDITOR_URL', '--repo', $repo) -AllowFail -Quiet
    if ($script:NativeExit -ne 0) { $oldEditorUrl = '' }
    foreach ($entry in $variables.GetEnumerator()) {
        if (-not $entry.Value) { continue }
        Invoke-Native gh @('variable', 'set', $entry.Key, '--repo', $repo, '--body', $entry.Value) | Out-Null
    }
    Write-Info 'Set the repository variables.'

    # The public site's Admin login link is built from RECIPEBOX_EDITOR_URL, so rebuild it on a change.
    if ($editorUrl -and $editorUrl -ne $oldEditorUrl) {
        $null = Invoke-Native gh @('workflow', 'run', 'pages.yml', '--repo', $repo, '--ref', 'main') -AllowFail -Quiet
        if ($script:NativeExit -eq 0) {
            Write-Info "The editor's address changed: started the Pages build, so the site's Admin login link follows."
        } else {
            Write-Warn "The editor's address changed. Run the Pages workflow from the Actions tab, so the site's Admin login link follows."
        }
    }

    if ($siteExists) {
        $null = Invoke-Native gh @('workflow', 'run', 'azure-editor.yml', '--repo', $repo, '--ref', 'main') -AllowFail -Quiet
        if ($script:NativeExit -eq 0) {
            Write-Info 'Started the "Deploy editor to Azure" workflow to deploy the code.'
        } else {
            Write-Warn "Couldn't start ""Deploy editor to Azure"". Push .github/workflows/ to main, then run it from the Actions tab."
        }
        Write-Step "Primed. Open $editorUrl/login/ once the code deploy finishes (Actions tab)."
        if ($domain -and $inviteHost -eq $domain -and $oldEditorUrl -ne $editorUrl) {
            Write-Info "New address: sign out and in again there. If it says your account isn't allowed, see docs/deploy.md, Troubleshooting."
        }
    } else {
        Write-Step 'Primed, apart from the Static Web App: run again to deploy it.'
    }
}

# --- Run ---------------------------------------------------------------------------------

$script:Pushed = $false
$exitCode = 0
$previousEncoding = [Console]::OutputEncoding
try {
    try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch { }   # az writes UTF-8, e.g. in what-if output
    Invoke-Prime
} catch {
    Write-Host ''
    Write-Host "Error: $($_.Exception.Message)" -ForegroundColor Red
    $exitCode = 1
} finally {
    foreach ($name in $script:SavedEnv.Keys) {
        [Environment]::SetEnvironmentVariable($name, $script:SavedEnv[$name], 'Process')
    }
    foreach ($path in $script:TempFiles) { Remove-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue }
    if ($script:Pushed) { Pop-Location }
    try { [Console]::OutputEncoding = $previousEncoding } catch { }
}
exit $exitCode
