// Recipe Box editor on Azure Static Web Apps (Free), in an existing resource group.
//
// Declares:
//   * the Static Web App. Its managed Function runs the editor; see recipebox/swa.py.
//   * Contributor on that Static Web App, and nothing else, for the GitHub code deploy identity:
//     .github/workflows/azure-editor.yml signs in with it to read the deployment token.
//
// Not declared here:
//   * App settings (the GitHub token and the rest). infra/prime.sh and infra/prime.ps1 set them:
//     a Bicep appsettings resource replaces every setting on each deploy, secrets included.
//   * Who may edit. That's the admin role, given by invitation (the prime scripts invite you).
//   * The code. The workflow deploys it on every push.
//
// Deploy with the prime scripts (docs/deploy.md), or by hand:
//   az deployment group create --resource-group rg-<app> --name main --parameters infra/main.bicepparam

targetScope = 'resourceGroup'

@description('Name of the Static Web App. The editor is served at its generated *.azurestaticapps.net address.')
@minLength(2)
@maxLength(40)
param appName string

@description('Region of the Static Web App and its managed Function. Only these regions offer it.')
@allowed([
  'centralus'
  'eastus2'
  'westus2'
  'westeurope'
  'eastasia'
])
param location string = 'eastus2'

@description('Object ID of the GitHub Actions code deploy service principal. Gets Contributor on this Static Web App only. Empty: no grant.')
param deployPrincipalId string = ''

param tags object = {
  app: 'recipebox'
}

// Built-in role definition ID (the same in every tenant).
var contributor = 'b24988ac-6180-42a0-ab88-20f7382dd24c'

resource site 'Microsoft.Web/staticSites@2024-04-01' = {
  name: appName
  location: location
  tags: tags
  sku: {
    name: 'Free'
    tier: 'Free'
  }
  properties: {
    stagingEnvironmentPolicy: 'Disabled' // deploys always go to production: no preview environments
    allowConfigFileUpdates: true         // apply the staticwebapp.config.json each deploy uploads
  }
}

// GitHub Actions may read this site's deployment token, and nothing else.
resource deployerDeploys 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (!empty(deployPrincipalId)) {
  name: guid(site.id, deployPrincipalId, contributor)
  scope: site
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', contributor)
    principalId: deployPrincipalId
    principalType: 'ServicePrincipal'
  }
}

output siteId string = site.id
output defaultHostname string = site.properties.defaultHostname
output editorUrl string = 'https://${site.properties.defaultHostname}'
