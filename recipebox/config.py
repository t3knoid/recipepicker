"""Settings from environment variables, optionally loaded from a .env file.

`python -m recipebox ...` reads `.env` from the current folder (or the file named by
RECIPEBOX_ENV_FILE) before doing anything else. Variables already set in the real environment
win over the file, so CI and hosting settings keep working. See .env.example for every setting.
"""
from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

DEFAULT_ENV_FILE = ".env"


class ConfigError(ValueError):
    pass


def env_file_path() -> Path:
    return Path(os.environ.get("RECIPEBOX_ENV_FILE") or DEFAULT_ENV_FILE)


def load_env_file(path: str | os.PathLike | None = None) -> Path | None:
    """Load KEY=value lines into os.environ without overriding existing variables.

    Returns the file's path if it was found. Values are taken literally (no $VAR expansion),
    so a password hash such as scrypt$32768$... is safe unquoted or in single quotes.
    Empty values (`KEY=`) are skipped, so they mean "use the default".
    """
    from dotenv import dotenv_values

    p = Path(path) if path else env_file_path()
    if not p.is_file():
        return None
    for key, value in dotenv_values(p, interpolate=False, encoding="utf-8").items():
        if value and key not in os.environ:
            os.environ[key] = value
    return p.resolve()


def env_int(name: str, default: int, minimum: int | None = None) -> int:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ConfigError(f"{name} must be a whole number, not {raw!r}.") from None
    if minimum is not None and value < minimum:
        raise ConfigError(f"{name} must be at least {minimum} (it is {value}).")
    return value


def env_float(name: str, default: float, minimum: float | None = None) -> float:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        raise ConfigError(f"{name} must be a number, not {raw!r}.") from None
    if minimum is not None and value < minimum:
        raise ConfigError(f"{name} must be at least {minimum:g} (it is {value:g}).")
    return value


def env_bool(name: str, default: bool = False) -> bool:
    raw = (os.environ.get(name) or "").strip().lower()
    if not raw:
        return default
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    raise ConfigError(f"{name} must be true or false, not {raw!r}.")


def check_key_vault_references() -> None:
    """Refuse to start if Azure couldn't resolve a Key Vault reference.

    When App Service can't read a referenced secret (missing secret, no access yet), it passes
    the reference text itself, e.g. "@Microsoft.KeyVault(VaultName=...;SecretName=...)", as the
    value. That text is public (it's in the Bicep template), so running with it would mean a
    guessable session key or API token. Stopping is safer.
    """
    bad = sorted(k for k, v in os.environ.items()
                 if k.startswith("RECIPEBOX_") and v.strip().startswith("@Microsoft.KeyVault("))
    if bad:
        raise ConfigError(
            f"Azure couldn't read {', '.join(bad)} from Key Vault, so the setting still holds the "
            "reference text. Check that each secret exists and that the app's managed identity has "
            "the Key Vault Secrets User role, then restart the app.")


def working_copy_dir() -> str:
    """The editor's recipes folder: RECIPEBOX_RECIPES, else recipes/ in the current folder.

    The hosted editor (RECIPEBOX_GITHUB_REPO set) defaults to a temporary folder instead: its
    working copy is rebuilt from GitHub on every start, which would replace a recipes/ folder in a
    git clone, and serverless hosts only let it write to the temp folder anyway.
    """
    if os.environ.get("RECIPEBOX_RECIPES"):
        return os.environ["RECIPEBOX_RECIPES"]
    if os.environ.get("RECIPEBOX_GITHUB_REPO"):
        return os.path.join(tempfile.gettempdir(), "recipebox", "recipes")
    return "recipes"


def min_password_length() -> int:
    return env_int("RECIPEBOX_MIN_PASSWORD_LENGTH", 12, minimum=1)


_KEY = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=")


def set_env_values(values: dict[str, str], path: str | os.PathLike | None = None) -> Path:
    """Add or replace KEY='value' lines in the .env file, keeping everything else as is."""
    p = Path(path) if path else env_file_path()
    lines = p.read_text(encoding="utf-8").splitlines() if p.exists() else []
    remaining = dict(values)
    for i, line in enumerate(lines):
        m = _KEY.match(line)
        if m and m.group(1) in remaining:
            lines[i] = f"{m.group(1)}={_quote(remaining.pop(m.group(1)))}"
    if remaining and lines and lines[-1].strip():
        lines.append("")
    lines += [f"{k}={_quote(v)}" for k, v in remaining.items()]
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return p.resolve()


def _quote(value: str) -> str:
    if "'" in value or "\n" in value:
        raise ConfigError("Values written to .env can't contain single quotes or line breaks.")
    return f"'{value}'"  # single quotes: taken literally, $ included
