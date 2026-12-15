// Parameters for main.bicep, read from environment variables so no value, secret or not, has to
// be written into this file. Set the variables in your shell (or let a tool such as Ansible
// set them), then deploy:
//
//   az deployment group create --resource-group rg-<app> --parameters infra/main.bicepparam
//
// Leave a secret variable unset to keep the value already in Key Vault.
using './main.bicep'

param appName = readEnvironmentVariable('AZURE_WEBAPP_NAME')
param githubRepo = readEnvironmentVariable('RECIPEBOX_GITHUB_REPO')
param siteTitle = readEnvironmentVariable('RECIPEBOX_TITLE', 'Recipe Box')
param sku = readEnvironmentVariable('AZURE_APP_SERVICE_SKU', 'F1')
param passwordLogin = toLower(readEnvironmentVariable('RECIPEBOX_PASSWORD_LOGIN', 'true')) != 'false'

param adminPrincipalId = readEnvironmentVariable('AZURE_ADMIN_OBJECT_ID', '')
param deployPrincipalId = readEnvironmentVariable('AZURE_DEPLOY_OBJECT_ID', '')

param entraTenantId = readEnvironmentVariable('RECIPEBOX_ENTRA_TENANT_ID', '')
param entraClientId = readEnvironmentVariable('RECIPEBOX_ENTRA_CLIENT_ID', '')
param entraAdmins = readEnvironmentVariable('RECIPEBOX_ENTRA_ADMINS', '')

// Secrets: written to Key Vault when set, left alone when not.
param adminPasswordHash = readEnvironmentVariable('RECIPEBOX_ADMIN_PASSWORD_HASH', '')
param secretKey = readEnvironmentVariable('RECIPEBOX_SECRET_KEY', '')
param apiToken = readEnvironmentVariable('RECIPEBOX_API_TOKEN', '')
param githubToken = readEnvironmentVariable('RECIPEBOX_GITHUB_TOKEN', '')
param entraClientSecret = readEnvironmentVariable('RECIPEBOX_ENTRA_CLIENT_SECRET', '')
