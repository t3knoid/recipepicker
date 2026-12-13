# Admin login

Anyone can browse recipes. Adding, editing, previewing and deleting need an admin login.
There are two ways to log in, and you can turn on either or both. The login page shows the
ones that are set up.

**Default login.** If neither a password nor Entra ID is set up, you can log in as `admin` with
the password `admin`. This works only from the computer the app runs on (localhost), and a
banner reminds you to change it. Setting `RECIPEBOX_ADMIN_PASSWORD_HASH` or Entra ID turns the
default off. It is also off by default on Azure App Service, and `RECIPEBOX_ALLOW_DEFAULT_LOGIN=false`
turns it off anywhere. If you put the app behind a reverse proxy on the same machine, set a
password first: some proxies make every visitor look like localhost.

## Password login

Create the password hash with:

```bash
python -m recipebox hash-password --save
```

Set these in `.env` (see [configuration.md](configuration.md)):

| Variable | Default | Purpose |
|---|---|---|
| `RECIPEBOX_SECRET_KEY` | random per run | Signs the session cookie. Use a long random value and keep it the same; if it's unset, every restart logs you out. `hash-password --save` creates one. |
| `RECIPEBOX_ADMIN_PASSWORD_HASH` | none | Turns on password login. Create it with `python -m recipebox hash-password --save`. |
| `RECIPEBOX_ADMIN_USER` | `admin` | Username for password login. |
| `RECIPEBOX_MIN_PASSWORD_LENGTH` | `12` | Shortest password `hash-password` accepts. |
| `RECIPEBOX_SESSION_HOURS` | `8` | Log out after this many hours without activity. |
| `RECIPEBOX_LOGIN_MAX_ATTEMPTS` | `5` | Wrong passwords allowed from one address… |
| `RECIPEBOX_LOGIN_LOCKOUT_MINUTES` | `15` | …within this many minutes, before that address has to wait this long. |
| `RECIPEBOX_SECURE_COOKIE` | off | Send the cookie over HTTPS only. On automatically when `RECIPEBOX_BASE_URL` starts with `https://`. |
| `RECIPEBOX_PROXY_HOPS` | `0` | Number of reverse proxies in front of the app (1 on Azure), so the lockout counts each visitor's real address. |

Only the password hash is stored, never the password.

## Signing in with Microsoft Entra ID

1. Install the extra package: `pip install -r requirements-entra.txt`. (The Azure deploy
   installs it for you.)
2. In the Azure portal, open **Microsoft Entra ID → App registrations → New registration**.
   * Supported account types: **Accounts in this organizational directory only**.
   * Redirect URI: platform **Web**, `http://localhost:8000/auth/entra/callback`. Add the
     hosted editor's URL as well if you have one, for example
     `https://my-recipes.azurewebsites.net/auth/entra/callback`.
3. Under **Certificates & secrets**, create a client secret and copy its **Value**.
4. Decide who counts as an admin. Do one or both of these:
   * List the accounts in `RECIPEBOX_ENTRA_ADMINS`.
   * Under **App roles**, create a role with the value `Recipes.Admin`. Then, in **Enterprise
     applications → your app → Users and groups**, assign it to people or groups.
5. Set these variables and restart `serve`:

| Variable | Value |
|---|---|
| `RECIPEBOX_ENTRA_TENANT_ID` | **Directory (tenant) ID** from the app's Overview page |
| `RECIPEBOX_ENTRA_CLIENT_ID` | **Application (client) ID** |
| `RECIPEBOX_ENTRA_CLIENT_SECRET` | The secret value from step 3 |
| `RECIPEBOX_ENTRA_ADMINS` | Comma-separated emails, UPNs or object IDs, for example `me@contoso.com` |
| `RECIPEBOX_ENTRA_ADMIN_ROLE` | Optional. App role that grants access (default `Recipes.Admin`). |
| `RECIPEBOX_ENTRA_REDIRECT_URI` | Optional. The callback URL is normally `RECIPEBOX_BASE_URL` + `/auth/entra/callback`. Set this only if it must be something else. |

Signing in to Microsoft is not enough by itself: the account must also be in
`RECIPEBOX_ENTRA_ADMINS` or have the app role. Accounts from other tenants are refused.

The login only protects the editor pages. The REST write API keeps using
`RECIPEBOX_API_TOKEN` (see [api.md](api.md)), and the static site has no login or editor at all.
