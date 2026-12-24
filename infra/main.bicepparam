// Parameters for main.bicep, read from environment variables, so no value has to be written into
// this file. The prime scripts set them from .env.azure; or set them in your shell, then:
//
//   az deployment group create --resource-group rg-<app> --name main --parameters infra/main.bicepparam
using './main.bicep'

param appName = readEnvironmentVariable('AZURE_STATIC_WEB_APP')
param location = readEnvironmentVariable('AZURE_LOCATION', 'eastus2')
param deployPrincipalId = readEnvironmentVariable('AZURE_DEPLOY_OBJECT_ID', '')
