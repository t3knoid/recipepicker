<#
.SYNOPSIS
Primes Azure and GitHub for the Recipe Box editor. PowerShell version of infra/prime.sh.

.DESCRIPTION
The one-time setup that needs your own rights (Owner of the subscription, or of the resource group). Afterwards GitHub Actions takes over, signing in with OpenID Connect and no stored password:
  .github/workflows/azure-infra.yml   deploys changes to infra/ (when AZURE_DEPLOY_INFRA=true)
  .github/workflows/azure-editor.yml  deploys the editor's code

Safe to run again: it finds what exists and creates only what is missing. Each run also deploys main.bicep with the secrets in the env file, which is how you change them.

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

function Invoke-Prime {
    # Settings
    if (-not (Test-Path -LiteralPath $EnvFile -PathType Leaf)) {
        Stop-Prime "$EnvFile not found. Make it as in docs/deploy.md, step 2."
    }
    $envPath = (Resolve-Path -LiteralPath $EnvFile).Path
    Push-Location (Split-Path -Parent $PSScriptRoot)   # the repository root, for infra/main.bicepparam
    $script:Pushed = $true

    Import-EnvFile $envPath

    $app = Get-Setting AZURE_WEBAPP_NAME
    if (-not $app) { Stop-Prime "Set AZURE_WEBAPP_NAME in $envPath." }
    $repo = Get-Setting RECIPEBOX_GITHUB_REPO
    if ($repo -notmatch '^[^/\s]+/[^/\s]+$') { Stop-Prime "Set RECIPEBOX_GITHUB_REPO in $envPath to owner/name." }

    $rg = Get-Setting AZURE_RESOURCE_GROUP "rg-$app"
    $location = Get-Setting AZURE_LOCATION 'eastus'
    $deployApp = Get-Setting AZURE_DEPLOY_APP_NAME 'recipebox-deploy'
    $infraApp = Get-Setting AZURE_INFRA_APP_NAME 'recipebox-infra'
    $codeEnv = 'azure-editor'     # must match .github/workflows/azure-editor.yml
    $infraEnv = 'azure-infra'     # must match .github/workflows/azure-infra.yml
    $editorUrl = "https://$app.azurewebsites.net"

    # Built-in role definition IDs (the same in every tenant). main.bicep assigns the first
    # three; the infrastructure identity may assign those and no others.
    $kvSecretsUser = '4633458b-17de-408a-b874-0445c86b69e6'
    $kvSecretsOfficer = 'b86a8fe4-44ce-4948-aee5-eccb2c155cd7'
    $contributor = 'b24988ac-6180-42a0-ab88-20f7382dd24c'
    $rbacAdmin = 'f58310d9-a9f6-439a-9e8d-f62e7b41a168'
    $assignable = "$kvSecretsUser, $kvSecretsOfficer, $contributor"
    $rbacCondition = "((!(ActionMatches{'Microsoft.Authorization/roleAssignments/write'})) OR " +
        "(@Request[Microsoft.Authorization/roleAssignments:RoleDefinitionId] ForAnyOfAnyValues:GuidEquals {$assignable})) AND " +
        "((!(ActionMatches{'Microsoft.Authorization/roleAssignments/delete'})) OR " +
        "(@Resource[Microsoft.Authorization/roleAssignments:RoleDefinitionId] ForAnyOfAnyValues:GuidEquals {$assignable}))"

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

    $adminObjectId = Get-Setting AZURE_ADMIN_OBJECT_ID
    if (-not $adminObjectId) {
        $adminObjectId = Get-AzValue ad signed-in-user show --query id -o tsv
        if (-not $adminObjectId) {
            Stop-Prime "Couldn't look up your Entra object ID. Sign in as a user with az login, or set AZURE_ADMIN_OBJECT_ID."
        }
    }
    Write-Info "You ($adminObjectId) get Key Vault Secrets Officer on the vault."

    # Secrets: checked before anything is created. The first deploy needs every secret; later
    # ones leave a secret missing from the env file unchanged in Key Vault.
    Write-Step "Secrets in $(Split-Path -Leaf $envPath)"
    $vault = ''
    if (Test-Az group show --name $rg -o none) {
        $vault = Get-AzValue keyvault list --resource-group $rg --query '[0].name' -o tsv
    }
    $missing = @()
    foreach ($name in 'RECIPEBOX_SECRET_KEY', 'RECIPEBOX_API_TOKEN', 'RECIPEBOX_GITHUB_TOKEN') {
        if (-not (Get-Setting $name)) { $missing += $name }
    }
    if ((Get-Setting RECIPEBOX_PASSWORD_LOGIN 'true').ToLowerInvariant() -ne 'false' -and
        -not (Get-Setting RECIPEBOX_ADMIN_PASSWORD_HASH)) {
        $missing += 'RECIPEBOX_ADMIN_PASSWORD_HASH'
    }
    if ((Get-Setting RECIPEBOX_ENTRA_CLIENT_ID) -and -not (Get-Setting RECIPEBOX_ENTRA_CLIENT_SECRET)) {
        $missing += 'RECIPEBOX_ENTRA_CLIENT_SECRET'
    }
    if ($missing.Count -gt 0) {
        if (-not $vault) {
            Stop-Prime "Set $($missing -join ' ') in ${envPath}: the first deploy needs them (docs/deploy.md, steps 1 and 2)."
        }
        Write-Info "Not in $envPath, so left unchanged in Key Vault ${vault}: $($missing -join ' ')"
    } else {
        Write-Info 'All set'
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
    $rgId = "/subscriptions/$subscriptionId/resourceGroups/$rg"

    # Deploy identities: an app registration whose federated credential trusts GitHub's tokens
    # for workflow runs in one environment of the repository. No secret: see docs/deploy.md.
    function Confirm-Identity([string]$Name, [string]$Environment) {
        $subject = "repo:${repo}:environment:$Environment"
        # A file, not an argument: Windows PowerShell and az.cmd would mangle the JSON's quotes.
        $params = New-TempJson (@{
                name      = "github-$Environment"
                issuer    = 'https://token.actions.githubusercontent.com'
                subject   = $subject
                audiences = @('api://AzureADTokenExchange')
            } | ConvertTo-Json -Compress)
        $result = @{ Client = ''; Object = '' }

        $client = Invoke-Az ad app list --filter "displayName eq '$Name'" --query '[0].appId' -o tsv
        if (-not $client) {
            if ($DryRun) {
                Write-Would "create app registration $Name, its service principal and a federated credential for $subject"
                return $result
            }
            $client = Invoke-Az ad app create --display-name $Name --sign-in-audience AzureADMyOrg --query appId -o tsv
            Write-Info "Created app registration $Name ($client)"
        } else {
            Write-Info "App registration $Name exists ($client)"
        }
        $result.Client = $client

        $object = Get-AzValue ad sp show --id $client --query id -o tsv
        if (-not $object) {
            if ($DryRun) {
                Write-Would 'create its service principal'
            } else {
                $object = Invoke-Retry { Invoke-Az ad sp create --id $client --query id -o tsv }
                Write-Info 'Created its service principal'
            }
        }
        $result.Object = $object

        $current = Invoke-Az ad app federated-credential list --id $client `
            --query "[?name=='github-$Environment'] | [0].subject" -o tsv
        if (-not $current) {
            if ($DryRun) {
                Write-Would "add a federated credential for $subject"
            } else {
                Invoke-Retry { Invoke-Az ad app federated-credential create --id $client --parameters "@$params" -o none } | Out-Null
                Write-Info "Added a federated credential for $subject"
            }
        } elseif ($current -ne $subject) {
            if ($DryRun) {
                Write-Would "change its federated credential from $current to $subject"
            } else {
                Invoke-Az ad app federated-credential update --id $client `
                    --federated-credential-id "github-$Environment" --parameters "@$params" -o none | Out-Null
                Write-Info "Changed its federated credential to $subject"
            }
        } else {
            Write-Info "Federated credential trusts $subject"
        }
        return $result
    }

    Write-Step "Code deploy identity (environment $codeEnv)"
    $deployIdentity = Confirm-Identity $deployApp $codeEnv
    Write-Info 'main.bicep gives it Contributor on the web app only.'

    Write-Step "Infrastructure deploy identity (environment $infraEnv)"
    $infraIdentity = Confirm-Identity $infraApp $infraEnv
    $infraObjectId = $infraIdentity.Object

    # Whether the infrastructure identity holds the role on the resource group.
    function Test-Role([string]$RoleId) {
        if (-not $infraObjectId -or -not $rgExists) { return $false }
        # No parentheses in the query (e.g. length(@)): az.cmd runs inside a cmd IF ( ... ) block,
        # and an unquoted ')' closes it early ("-o was unexpected at this time").
        $ids = Invoke-Az role assignment list --assignee $infraObjectId --role $RoleId --scope $rgId `
            --query '[].id' -o tsv
        return [bool]$ids
    }

    # Contributor deploys the resources; Role Based Access Control Administrator, limited by a
    # condition to the roles main.bicep assigns, lets it make those role assignments.
    if (Test-Role $contributor) {
        Write-Info "Has Contributor on $rg"
    } elseif ($DryRun) {
        Write-Would "grant it Contributor on $rg"
    } else {
        Invoke-Retry {
            Invoke-Az role assignment create --assignee-object-id $infraObjectId `
                --assignee-principal-type ServicePrincipal --role $contributor --scope $rgId -o none
        } | Out-Null
        Write-Info "Granted Contributor on $rg"
    }

    if (Test-Role $rbacAdmin) {
        Write-Info "Has Role Based Access Control Administrator on $rg"
    } elseif ($DryRun) {
        Write-Would "grant it Role Based Access Control Administrator on $rg, limited to the roles main.bicep assigns"
    } else {
        Invoke-Retry {
            Invoke-Az role assignment create --assignee-object-id $infraObjectId `
                --assignee-principal-type ServicePrincipal --role $rbacAdmin --scope $rgId `
                --condition $rbacCondition --condition-version 2.0 `
                --description 'Recipe Box: may assign only the roles infra/main.bicep uses' -o none
        } | Out-Null
        Write-Info "Granted Role Based Access Control Administrator on $rg, limited to the roles main.bicep assigns"
    }

    # First deploy, with the secrets. Key Vault doesn't exist until main.bicep runs, and the
    # app won't start without its secrets, so priming deploys once with them. They go from
    # this machine to Key Vault, never to GitHub.
    Write-Step 'Azure resources (infra/main.bicep)'
    Set-ProcessEnv AZURE_DEPLOY_OBJECT_ID $deployIdentity.Object
    Set-ProcessEnv AZURE_ADMIN_OBJECT_ID $adminObjectId
    $deployed = $false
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
            # The app caches Key Vault values: a restart makes it read changed secrets.
            Invoke-Az webapp restart --resource-group $rg --name $app -o none | Out-Null
            Write-Info "Deployed and restarted. The editor will be at $editorUrl"
            $deployed = $true
        } else {
            Write-Info 'Skipped the deploy.'
        }
    }

    # GitHub
    Write-Step "GitHub repository $repo"
    $variables = [ordered]@{
        AZURE_WEBAPP_NAME      = $app
        AZURE_RESOURCE_GROUP   = $rg
        AZURE_TENANT_ID        = $tenantId
        AZURE_SUBSCRIPTION_ID  = $subscriptionId
        AZURE_CLIENT_ID        = $deployIdentity.Client
        AZURE_INFRA_CLIENT_ID  = $infraIdentity.Client
        AZURE_DEPLOY_OBJECT_ID = $deployIdentity.Object
        AZURE_ADMIN_OBJECT_ID  = $adminObjectId
        AZURE_DEPLOY_INFRA     = (Get-Setting AZURE_DEPLOY_INFRA 'true')
        RECIPEBOX_EDITOR_URL   = $editorUrl
    }
    # Settings main.bicepparam reads, so the workflow deploys what this script deployed.
    foreach ($name in 'RECIPEBOX_TITLE', 'AZURE_APP_SERVICE_SKU', 'RECIPEBOX_PASSWORD_LOGIN',
        'RECIPEBOX_ENTRA_TENANT_ID', 'RECIPEBOX_ENTRA_CLIENT_ID', 'RECIPEBOX_ENTRA_ADMINS') {
        $value = Get-Setting $name
        if ($value) { $variables[$name] = $value }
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
        Write-Info "Under Settings -> Environments, create $codeEnv and $infraEnv, each limited to the main branch."
        if (-not $DryRun) {
            Write-Info 'Then run "Deploy editor to Azure" from the Actions tab to deploy the code.'
            return
        }
    }

    if ($DryRun) {
        Write-Step 'Dry run finished. Run again without -DryRun to make these changes.'
        return
    }

    # Environments are created once, limited to main. An existing one is left alone, so
    # protection rules you added, such as required reviewers, stay.
    $policy = New-TempJson '{"deployment_branch_policy": {"protected_branches": false, "custom_branch_policies": true}}'
    foreach ($environment in $codeEnv, $infraEnv) {
        $null = Invoke-Native gh @('api', "repos/$repo/environments/$environment", '--silent') -AllowFail -Quiet
        if ($script:NativeExit -eq 0) {
            Write-Info "Environment $environment exists"
        } else {
            Invoke-Native gh @('api', '--method', 'PUT', "repos/$repo/environments/$environment", '--silent', '--input', $policy) | Out-Null
            Invoke-Native gh @('api', '--method', 'POST', "repos/$repo/environments/$environment/deployment-branch-policies",
                '-f', 'name=main', '-f', 'type=branch', '--silent') | Out-Null
            Write-Info "Created environment $environment, limited to the main branch"
        }
    }

    foreach ($entry in $variables.GetEnumerator()) {
        if (-not $entry.Value) { continue }
        Invoke-Native gh @('variable', 'set', $entry.Key, '--repo', $repo, '--body', $entry.Value) | Out-Null
    }
    Write-Info 'Set the repository variables.'

    if ($deployed) {
        $null = Invoke-Native gh @('workflow', 'run', 'azure-editor.yml', '--repo', $repo, '--ref', 'main') -AllowFail -Quiet
        if ($script:NativeExit -eq 0) {
            Write-Info 'Started the "Deploy editor to Azure" workflow to deploy the code.'
        } else {
            Write-Warn "Couldn't start ""Deploy editor to Azure"". Push .github/workflows/ to main, then run it from the Actions tab."
        }
    }

    Write-Step "Primed. Open $editorUrl/login/ once the code deploy finishes (Actions tab)."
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
