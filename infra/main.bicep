// Recipe Box editor on Azure App Service, with its secrets in Key Vault.
//
// Declares, in an existing resource group:
//   * a Linux App Service plan (Free F1 by default)
//   * the web app: Python, startup command, HTTPS only, a system-assigned managed identity
//   * a Key Vault (RBAC mode) holding the secrets; the app settings point to them
//   * role assignments: the app may read secrets; optionally you may manage them, and the
//     GitHub deploy identity may deploy code to this one app
//
// Code is not deployed here: .github/workflows/azure-editor.yml does that on every push.
// Usage and the full walkthrough: docs/deploy.md ("Deploy with Bicep").
//
//   az group create --name rg-<app> --location eastus
//   az deployment group create --resource-group rg-<app> --parameters infra/main.bicepparam

targetScope = 'resourceGroup'

// ── App ──────────────────────────────────────────────────────────────────────────────────

@description('Globally unique app name. The editor is served at https://<appName>.azurewebsites.net.')
@minLength(2)
@maxLength(60)
param appName string

@description('Azure region. Defaults to the resource group\'s region.')
param location string = resourceGroup().location

@description('App Service plan tier. F1 is free; B1 (about US$13/month) adds Always On and custom domains.')
@allowed(['F1', 'B1'])
param sku string = 'F1'

param pythonVersion string = '3.12'

@description('Site title shown in the editor (RECIPEBOX_TITLE).')
param siteTitle string = 'Recipe Box'

@description('Repository the editor publishes to, as owner/name (RECIPEBOX_GITHUB_REPO).')
param githubRepo string

param githubBranch string = 'main'
param githubPath string = 'recipes'

@description('Reverse proxies in front of the app. Azure\'s front end is one.')
param proxyHops int = 1

@description('Turn on password login: the app then requires the admin-password-hash secret.')
param passwordLogin bool = true

@description('Microsoft Entra ID sign-in (optional). Leave the client ID empty to turn it off.')
param entraTenantId string = ''
param entraClientId string = ''
@description('Comma-separated admin emails for Entra ID sign-in. Empty: use the app role instead.')
param entraAdmins string = ''

@description('Any other app settings, as { NAME: value }. Settings set outside this file are removed on deploy, so put extras here.')
param extraAppSettings object = {}

// ── Identities ───────────────────────────────────────────────────────────────────────────

@description('Your Entra object ID (az ad signed-in-user show --query id -o tsv). Grants you Key Vault Secrets Officer so you can set secrets with az keyvault secret set. Empty: no grant.')
param adminPrincipalId string = ''

@description('Object ID of the GitHub Actions deploy service principal. Grants it Contributor on this web app only. Empty: no grant.')
param deployPrincipalId string = ''

// ── Secrets ──────────────────────────────────────────────────────────────────────────────
// Each one is written to Key Vault only when given. Leave one empty to keep the value already
// in the vault, e.g. when you rotate secrets separately with az keyvault secret set.

@secure()
@description('RECIPEBOX_ADMIN_PASSWORD_HASH, from python -m recipebox hash-password.')
param adminPasswordHash string = ''

@secure()
@description('RECIPEBOX_SECRET_KEY: signs login cookies.')
param secretKey string = ''

@secure()
@description('RECIPEBOX_API_TOKEN: protects the write API.')
param apiToken string = ''

@secure()
@description('RECIPEBOX_GITHUB_TOKEN: fine-grained token, this repository only, Contents: Read and write.')
param githubToken string = ''

@secure()
@description('RECIPEBOX_ENTRA_CLIENT_SECRET, when Entra ID sign-in is on.')
param entraClientSecret string = ''

@description('Key Vault name: globally unique, 3-24 characters.')
@minLength(3)
@maxLength(24)
param keyVaultName string = 'kv-${uniqueString(resourceGroup().id, appName)}'

// ── Names and fixed values ───────────────────────────────────────────────────────────────

var planName = 'plan-${appName}'
var baseUrl = 'https://${appName}.azurewebsites.net'
var entraEnabled = !empty(entraClientId)

// Built-in role definition IDs (the same in every tenant).
var roles = {
  keyVaultSecretsUser: '4633458b-17de-408a-b874-0445c86b69e6'
  keyVaultSecretsOfficer: 'b86a8fe4-44ce-4948-aee5-eccb2c155cd7'
  contributor: 'b24988ac-6180-42a0-ab88-20f7382dd24c'
}

// Secret name in Key Vault → the secret's value from the parameters above.
var secretValues = {
  'admin-password-hash': adminPasswordHash
  'secret-key': secretKey
  'api-token': apiToken
  'github-token': githubToken
  'entra-client-secret': entraClientSecret
}

func kvRef(vault string, secret string) string => '@Microsoft.KeyVault(VaultName=${vault};SecretName=${secret})'

// ── Resources ────────────────────────────────────────────────────────────────────────────

resource plan 'Microsoft.Web/serverfarms@2024-04-01' = {
  name: planName
  location: location
  kind: 'linux'
  sku: {
    name: sku
  }
  properties: {
    reserved: true // Linux
  }
}

resource site 'Microsoft.Web/sites@2024-04-01' = {
  name: appName
  location: location
  kind: 'app,linux'
  identity: {
    type: 'SystemAssigned'
  }
  properties: {
    serverFarmId: plan.id
    httpsOnly: true
    keyVaultReferenceIdentity: 'SystemAssigned'
    siteConfig: {
      linuxFxVersion: 'PYTHON|${pythonVersion}'
      appCommandLine: 'python -m recipebox serve --host 0.0.0.0 --port 8000'
      alwaysOn: sku != 'F1' // F1 doesn't allow Always On
      ftpsState: 'Disabled'
      minTlsVersion: '1.2'
      http20Enabled: true
    }
  }
}

resource vault 'Microsoft.KeyVault/vaults@2023-07-01' = {
  name: keyVaultName
  location: location
  properties: {
    tenantId: subscription().tenantId
    sku: {
      family: 'A'
      name: 'standard'
    }
    enableRbacAuthorization: true
    softDeleteRetentionInDays: 7
    // App Service F1 has no VNet integration, so the vault is reached over its public endpoint;
    // access is still limited by RBAC to the identities granted below.
    publicNetworkAccess: 'Enabled'
  }
}

resource secrets 'Microsoft.KeyVault/vaults/secrets@2023-07-01' = [
  for s in items(secretValues): if (!empty(s.value)) {
    parent: vault
    name: s.key
    properties: {
      value: s.value
    }
  }
]

// The web app's managed identity may read secrets.
resource appReadsSecrets 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(vault.id, site.id, roles.keyVaultSecretsUser)
  scope: vault
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.keyVaultSecretsUser)
    principalId: site.identity.principalId
    principalType: 'ServicePrincipal'
  }
}

// You may set and rotate secrets.
resource adminManagesSecrets 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (!empty(adminPrincipalId)) {
  name: guid(vault.id, adminPrincipalId, roles.keyVaultSecretsOfficer)
  scope: vault
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.keyVaultSecretsOfficer)
    principalId: adminPrincipalId
    principalType: 'User'
  }
}

// GitHub Actions may deploy code to this web app, and nothing else.
resource deployerDeploys 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (!empty(deployPrincipalId)) {
  name: guid(site.id, deployPrincipalId, roles.contributor)
  scope: site
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.contributor)
    principalId: deployPrincipalId
    principalType: 'ServicePrincipal'
  }
}

// App settings become environment variables. This replaces the whole list on every deploy.
var plainSettings = {
  SCM_DO_BUILD_DURING_DEPLOYMENT: 'true'
  RECIPEBOX_RECIPES: '/home/data/recipes' // only /home survives restarts
  RECIPEBOX_BASE_URL: baseUrl
  RECIPEBOX_PROXY_HOPS: string(proxyHops)
  RECIPEBOX_TITLE: siteTitle
  RECIPEBOX_GITHUB_REPO: githubRepo
  RECIPEBOX_GITHUB_BRANCH: githubBranch
  RECIPEBOX_GITHUB_PATH: githubPath
}

var secretSettings = {
  RECIPEBOX_SECRET_KEY: kvRef(vault.name, 'secret-key')
  RECIPEBOX_API_TOKEN: kvRef(vault.name, 'api-token')
  RECIPEBOX_GITHUB_TOKEN: kvRef(vault.name, 'github-token')
}

var passwordSettings = passwordLogin ? {
  RECIPEBOX_ADMIN_PASSWORD_HASH: kvRef(vault.name, 'admin-password-hash')
} : {}

var entraSettings = entraEnabled ? {
  RECIPEBOX_ENTRA_TENANT_ID: entraTenantId
  RECIPEBOX_ENTRA_CLIENT_ID: entraClientId
  RECIPEBOX_ENTRA_CLIENT_SECRET: kvRef(vault.name, 'entra-client-secret')
  RECIPEBOX_ENTRA_ADMINS: entraAdmins
} : {}

resource appSettings 'Microsoft.Web/sites/config@2024-04-01' = {
  parent: site
  name: 'appsettings'
  properties: union(plainSettings, secretSettings, passwordSettings, entraSettings, extraAppSettings)
  // Secrets and read access first, so the references resolve when the app restarts.
  dependsOn: [
    secrets
    appReadsSecrets
  ]
}

// ── Outputs ──────────────────────────────────────────────────────────────────────────────

output editorUrl string = baseUrl
output keyVaultName string = vault.name
output appPrincipalId string = site.identity.principalId
