# Configuration

All settings are environment variables that start with `RECIPEBOX_`. The easiest way to set them is a `.env` file in the folder you run `python -m recipebox` from:

```bash
cp .env.example .env    # Windows: copy .env.example .env
```

[`.env.example`](../.env.example) lists every setting with its default and a short explanation. For the ones to set first (admin password, secret key, title, API token), see [getting-started.md](getting-started.md#4-configure-your-settings).

How `.env` is read:
* An empty value (`RECIPEBOX_TITLE=`) or a missing line means "use the default".
* Values are taken literally. To include `$` or `#`, wrap the value in single quotes, for example `RECIPEBOX_ADMIN_PASSWORD_HASH='scrypt$32768$...'`. `hash-password --save` does this for you.
* Real environment variables take priority over `.env`. CI and hosting services, such as the Pages workflow, Cloudflare and Azure Static Web Apps, keep using their own settings.
* To use a different file, set `RECIPEBOX_ENV_FILE=/path/to/file`.
* Restart `serve` after changing `.env`.
* An invalid value, such as `RECIPEBOX_SESSION_HOURS=forever`, stops the command with a message naming the setting.

`.env` holds secrets, such as your password hash and secret key. It's in `.gitignore`; don't commit it. `.env.example` is committed and should contain no secrets.

## Settings by topic

| Topic | Settings | Details |
| --- | --- | --- |
| Site | `RECIPEBOX_TITLE`, `RECIPEBOX_RECIPES`, `RECIPEBOX_BASE_URL`, `RECIPEBOX_BASE_PATH`, `RECIPEBOX_READONLY` | [`.env.example`](../.env.example) |
| Admin login (your computer or server) | `RECIPEBOX_SECRET_KEY`, `RECIPEBOX_ADMIN_USER`, `RECIPEBOX_ADMIN_PASSWORD_HASH`, `RECIPEBOX_MIN_PASSWORD_LENGTH`, `RECIPEBOX_SESSION_HOURS`, `RECIPEBOX_LOGIN_MAX_ATTEMPTS`, `RECIPEBOX_LOGIN_LOCKOUT_MINUTES`, `RECIPEBOX_SECURE_COOKIE`, `RECIPEBOX_ALLOW_DEFAULT_LOGIN`, `RECIPEBOX_PROXY_HOPS` | [authentication.md](authentication.md) |
| Microsoft Entra ID | `RECIPEBOX_ENTRA_*` | [authentication.md](authentication.md#signing-in-with-microsoft-entra-id) |
| Hosted editor | `RECIPEBOX_GITHUB_REPO`, `RECIPEBOX_GITHUB_TOKEN`, `RECIPEBOX_GITHUB_BRANCH`, `RECIPEBOX_GITHUB_DRAFTS_BRANCH`, `RECIPEBOX_GITHUB_PATH`, `RECIPEBOX_EDITOR_URL`, `RECIPEBOX_PUBLIC_URL` | [deploy.md](deploy.md#editor-on-azure-static-web-apps) |
| Hosted sign-in | `RECIPEBOX_AUTH`, `RECIPEBOX_AUTH_PROVIDERS`, `RECIPEBOX_ADMIN_ROLE` | [authentication.md](authentication.md#signing-in-to-the-hosted-editor) |
| REST API | `RECIPEBOX_API_TOKEN` | [api.md](api.md) |
| Text import | `RECIPEBOX_LLM_BASE_URL`, `RECIPEBOX_LLM_MODEL`, `RECIPEBOX_LLM_API_KEY` | [importing.md](importing.md) |

The GitHub repository variables used by the workflows (`RECIPEBOX_TITLE`, `RECIPEBOX_EDITOR_URL`, `RECIPEBOX_AUTH_PROVIDERS`, `AZURE_*`) are listed in [deploy.md](deploy.md#github-secrets-and-variables).
