# Admin login

Anyone can browse recipes. Adding, editing, previewing and deleting need an admin login. How you sign in depends on where the editor runs:

| Where the editor runs | Sign-in |
| --- | --- |
| Your computer, or your own server | The editor's own login: a [password](#password-login), [Microsoft Entra ID](#signing-in-with-microsoft-entra-id), or both. The login page shows the ones that are set up. |
| Azure Static Web Apps | [Static Web Apps' built-in sign-in](#signing-in-to-the-hosted-editor), with a GitHub or Microsoft account and an invitation. Password and Entra ID login aren't available there. |

**Default login.** On your computer, if neither a password nor Entra ID is set up, you can log in as `admin` with the password `admin`. This works only from the computer the app runs on (localhost), and a banner reminds you to change it. Setting `RECIPEBOX_ADMIN_PASSWORD_HASH` or Entra ID turns the default off, and `RECIPEBOX_ALLOW_DEFAULT_LOGIN=false` turns it off anywhere. If you put the app behind a reverse proxy on the same machine, set a password first, or turn the default off: some proxies make every visitor look like localhost.

## Password login

Create the password hash with:

```bash
python -m recipebox hash-password --save
```

Set these in `.env` (see [configuration.md](configuration.md)):

| Variable | Default | Purpose |
| --- | --- | --- |
| `RECIPEBOX_SECRET_KEY` | random per run | Signs the session cookie. Use a long random value and keep it the same; if it's unset, every restart logs you out. `hash-password --save` creates one. |
| `RECIPEBOX_ADMIN_PASSWORD_HASH` | none | Turns on password login. Create it with `python -m recipebox hash-password --save`. |
| `RECIPEBOX_ADMIN_USER` | `admin` | Username for password login. |
| `RECIPEBOX_MIN_PASSWORD_LENGTH` | `12` | Shortest password `hash-password` accepts. |
| `RECIPEBOX_SESSION_HOURS` | `8` | Log out after this many hours without activity. |
| `RECIPEBOX_LOGIN_MAX_ATTEMPTS` | `5` | Wrong passwords allowed from one address… |
| `RECIPEBOX_LOGIN_LOCKOUT_MINUTES` | `15` | …within this many minutes, before that address has to wait this long. |
| `RECIPEBOX_SECURE_COOKIE` | off | Send the cookie over HTTPS only. On automatically when `RECIPEBOX_BASE_URL` starts with `https://`. |
| `RECIPEBOX_PROXY_HOPS` | `0` | Number of reverse proxies in front of the app, so the lockout counts each visitor's real address. |

Only the password hash is stored, never the password.

## Signing in with Microsoft Entra ID

This is for the editor on your computer or your own server. The hosted editor on Azure uses [its own sign-in](#signing-in-to-the-hosted-editor), which can also offer Microsoft accounts.

1. Install the extra package: `pip install -r requirements-entra.txt`.
2. In the Azure portal, open **Microsoft Entra ID → App registrations → New registration**.
   * Supported account types: **Accounts in this organizational directory only**.
   * Redirect URI: platform **Web**, `http://localhost:8000/auth/entra/callback`. On your own server, add its address as well, for example `https://recipes.example.com/auth/entra/callback`.
3. Under **Certificates & secrets**, create a client secret and copy its **Value**.
4. Decide who counts as an admin. Do one or both of these:
   * List the accounts in `RECIPEBOX_ENTRA_ADMINS`.
   * Under **App roles**, create a role with the value `Recipes.Admin`. Then, in **Enterprise applications → your app → Users and groups**, assign it to people or groups.
5. Set these variables and restart `serve`:

| Variable | Value |
| --- | --- |
| `RECIPEBOX_ENTRA_TENANT_ID` | **Directory (tenant) ID** from the app's Overview page |
| `RECIPEBOX_ENTRA_CLIENT_ID` | **Application (client) ID** |
| `RECIPEBOX_ENTRA_CLIENT_SECRET` | The secret value from step 3 |
| `RECIPEBOX_ENTRA_ADMINS` | Comma-separated emails, UPNs or object IDs, for example `me@contoso.com` |
| `RECIPEBOX_ENTRA_ADMIN_ROLE` | Optional. App role that grants access (default `Recipes.Admin`). |
| `RECIPEBOX_ENTRA_REDIRECT_URI` | Optional. The callback URL is normally `RECIPEBOX_BASE_URL` + `/auth/entra/callback`. Set this only if it must be something else. |

Signing in to Microsoft is not enough by itself: the account must also be in `RECIPEBOX_ENTRA_ADMINS` or have the app role. Accounts from other tenants are refused.

The login only protects the editor pages. The REST write API keeps using `RECIPEBOX_API_TOKEN` (see [api.md](api.md)), and the static site has no login or editor at all.

## Signing in to the hosted editor

The editor on Azure Static Web Apps doesn't have a login page of its own. Static Web Apps signs people in, and tells the editor who they are and which roles they hold. The editor lets in only people with the `admin` role. Everyone else who signs in sees "You're signed in as …, which isn't allowed to edit recipes".

The editor runs in this mode when `RECIPEBOX_AUTH=swa`. The priming script sets it, and the editor's Azure Function sets it by default. Don't set it anywhere else: the editor then trusts a request header that only Static Web Apps can be relied on to set.

| Setting | Default | Purpose |
| --- | --- | --- |
| `RECIPEBOX_AUTH_PROVIDERS` | `github` | Sign-in providers to offer: `github`, `aad` (Microsoft accounts), or both, comma-separated. Providers not listed are switched off. Set it in `.env.azure`; priming copies it to the app and to the GitHub variable the deploy workflow reads. |
| `RECIPEBOX_ADMIN_ROLE` | `admin` | The role that may edit. |

### Adding an admin

Admins are added by invitation. The priming script invites you (`AZURE_ADMIN_INVITE`, or your GitHub user name) the first time. To invite someone else:

1. In the [Azure portal](https://portal.azure.com), open the Static Web App, then **Settings → Role management → Invite**.
2. Choose the provider (**GitHub**, or **Microsoft Entra ID** for a Microsoft account), and enter their GitHub user name or email address. **Domain:** the editor's address: your custom domain if you set `AZURE_CUSTOM_DOMAIN`, otherwise the `azurestaticapps.net` one. **Role:** `admin`. **Invitation expiration:** up to 168 hours (7 days).
3. Click **Generate** and send them the link. They open it, sign in with that account, and accept.

Or with the Azure CLI:

```bash
az staticwebapp users invite --name <app> --resource-group <group> \
  --authentication-provider GitHub --user-details <github-user> --roles admin \
  --domain <editor address without https://> --invitation-expiration-in-hours 168 \
  --query invitationUrl -o tsv
```

The Free plan allows 25 invited users per app.

### Removing an admin

In the portal, open **Role management**, select the user, and delete them or remove `admin` from their roles. (The Azure CLI can list users with `az staticwebapp users list`, but has no command to remove one.) Static Web Apps puts a person's roles in their sign-in, so someone already signed in may keep access until that sign-in ends.

### Signing out

**Log out** in the top bar signs you out of Static Web Apps and takes you to the public site (see `RECIPEBOX_PUBLIC_URL` in [deploy.md](deploy.md#2-write-envazure)). Anyone at the editor's address who isn't signed in as admin is sent there too. It doesn't sign you out of GitHub or Microsoft, so the next sign-in may not ask for your password.
