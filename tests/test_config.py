import os

import pytest
from fastapi.testclient import TestClient

from recipebox.__main__ import main
from recipebox.app import create_app
from recipebox.auth import AuthConfig, verify_password
from recipebox.config import (ConfigError, env_bool, env_int, load_env_file, min_password_length, set_env_values,
                              working_copy_dir)

from test_recipebox import admin_auth


@pytest.fixture(autouse=True)
def clean_env(monkeypatch, tmp_path):
    """Run in an empty folder, and undo anything load_env_file put in os.environ."""
    saved = dict(os.environ)
    for k in list(os.environ):
        if k.startswith("RECIPEBOX_"):
            monkeypatch.delenv(k)
    monkeypatch.chdir(tmp_path)
    yield
    os.environ.clear()
    os.environ.update(saved)


def test_env_file_loading(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text(
        "# comment\n"
        "RECIPEBOX_TITLE=Mia's Kitchen\n"
        "RECIPEBOX_ADMIN_PASSWORD_HASH='scrypt$1024$8$1$abc$def'\n"
        "RECIPEBOX_BASE_URL=\n"                  # empty: keep the default
        "export RECIPEBOX_SESSION_HOURS=2\n"
        "RECIPEBOX_ADMIN_USER=from-file\n")
    monkeypatch.setenv("RECIPEBOX_ADMIN_USER", "from-real-env")
    assert load_env_file() == tmp_path / ".env"
    assert os.environ["RECIPEBOX_TITLE"] == "Mia's Kitchen"
    assert os.environ["RECIPEBOX_ADMIN_PASSWORD_HASH"] == "scrypt$1024$8$1$abc$def"  # $ kept literally
    assert "RECIPEBOX_BASE_URL" not in os.environ
    assert os.environ["RECIPEBOX_ADMIN_USER"] == "from-real-env"  # real environment wins
    cfg = AuthConfig.from_env()
    assert cfg.session_hours == 2 and cfg.admin_user == "from-real-env"


def test_missing_env_file_and_custom_path(tmp_path, monkeypatch):
    assert load_env_file() is None
    (tmp_path / "prod.env").write_text("RECIPEBOX_TITLE=Prod\n")
    monkeypatch.setenv("RECIPEBOX_ENV_FILE", str(tmp_path / "prod.env"))
    load_env_file()
    assert os.environ["RECIPEBOX_TITLE"] == "Prod"


def test_typed_settings(monkeypatch):
    assert min_password_length() == 12
    monkeypatch.setenv("RECIPEBOX_MIN_PASSWORD_LENGTH", "16")
    assert min_password_length() == 16
    for bad in ["twelve", "0", "-3"]:
        monkeypatch.setenv("RECIPEBOX_MIN_PASSWORD_LENGTH", bad)
        with pytest.raises(ConfigError, match="RECIPEBOX_MIN_PASSWORD_LENGTH"):
            min_password_length()
    monkeypatch.setenv("X", "yes")
    assert env_bool("X") is True and env_bool("UNSET_X") is False
    monkeypatch.setenv("X", "maybe")
    with pytest.raises(ConfigError):
        env_bool("X")
    assert env_int("UNSET_X", 7) == 7


def test_set_env_values_updates_in_place(tmp_path):
    env = tmp_path / ".env"
    env.write_text("# keep me\nRECIPEBOX_TITLE=Mine\nRECIPEBOX_ADMIN_PASSWORD_HASH=old\n")
    set_env_values({"RECIPEBOX_ADMIN_PASSWORD_HASH": "scrypt$new", "RECIPEBOX_SECRET_KEY": "k"})
    assert env.read_text() == ("# keep me\nRECIPEBOX_TITLE=Mine\nRECIPEBOX_ADMIN_PASSWORD_HASH='scrypt$new'\n"
                               "\nRECIPEBOX_SECRET_KEY='k'\n")
    with pytest.raises(ConfigError):
        set_env_values({"X": "it's"})


def run_hash_password(monkeypatch, *answers, args=("hash-password",)):
    it = iter(answers)
    monkeypatch.setattr("getpass.getpass", lambda prompt="": next(it))
    return main(list(args))


def test_hash_password_respects_min_length(tmp_path, monkeypatch, capsys):
    (tmp_path / ".env").write_text("RECIPEBOX_MIN_PASSWORD_LENGTH=20\n")
    with pytest.raises(SystemExit, match="at least 20 characters"):
        run_hash_password(monkeypatch, "only-sixteen-chr")
    run_hash_password(monkeypatch, "twenty-characters-ok", "twenty-characters-ok")
    out = capsys.readouterr().out
    assert "RECIPEBOX_ADMIN_PASSWORD_HASH='scrypt$" in out and "RECIPEBOX_SECRET_KEY='" in out
    assert "RECIPEBOX_API_TOKEN='" in out


def test_hash_password_save_writes_env(tmp_path, monkeypatch, capsys):
    (tmp_path / ".env").write_text("RECIPEBOX_TITLE=Mine\nRECIPEBOX_SECRET_KEY=keep-this\n")
    run_hash_password(monkeypatch, "correct horse battery", "correct horse battery",
                      args=("hash-password", "--save"))
    text = (tmp_path / ".env").read_text()
    assert "RECIPEBOX_TITLE=Mine" in text and "RECIPEBOX_SECRET_KEY=keep-this" in text  # not replaced
    assert "Saved RECIPEBOX_ADMIN_PASSWORD_HASH, RECIPEBOX_API_TOKEN to" in capsys.readouterr().out
    os.environ.pop("RECIPEBOX_SECRET_KEY")
    load_env_file()
    assert verify_password("correct horse battery", os.environ["RECIPEBOX_ADMIN_PASSWORD_HASH"])
    token = os.environ["RECIPEBOX_API_TOKEN"]
    assert len(token) >= 40 and token != "keep-this"

    # changing the password later keeps the existing secret key and API token
    run_hash_password(monkeypatch, "another long password", "another long password",
                      args=("hash-password", "--save"))
    assert "Saved RECIPEBOX_ADMIN_PASSWORD_HASH to" in capsys.readouterr().out
    text = (tmp_path / ".env").read_text()
    assert f"RECIPEBOX_API_TOKEN='{token}'" in text and text.count("RECIPEBOX_API_TOKEN") == 1


def test_bad_setting_is_reported_clearly(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("RECIPEBOX_MIN_PASSWORD_LENGTH=lots\n")
    with pytest.raises(SystemExit, match="Configuration error: RECIPEBOX_MIN_PASSWORD_LENGTH must be a whole number"):
        run_hash_password(monkeypatch, "x")


def test_configurable_login_lockout(tmp_path):
    c = TestClient(create_app(tmp_path, auth=admin_auth(login_max_attempts=2, login_lockout_minutes=1)))
    bad = {"username": "admin", "password": "nope"}
    assert c.post("/login/", data=bad).status_code == 401
    assert c.post("/login/", data=bad).status_code == 401
    r = c.post("/login/", data=bad)
    assert r.status_code == 429 and "Try again in 1 minute." in r.text


def test_unresolved_key_vault_reference_stops_the_app(tmp_path, monkeypatch):
    from recipebox.app import app_from_env
    monkeypatch.setenv("RECIPEBOX_RECIPES", str(tmp_path))
    monkeypatch.setenv("RECIPEBOX_SECRET_KEY", "@Microsoft.KeyVault(VaultName=kv-x;SecretName=secret-key)")
    monkeypatch.setenv("RECIPEBOX_API_TOKEN", "fine")
    with pytest.raises(ConfigError, match="RECIPEBOX_SECRET_KEY from Key Vault"):
        app_from_env()
    monkeypatch.setenv("RECIPEBOX_SECRET_KEY", "a-resolved-value")
    assert app_from_env().state.auth.secret_key == "a-resolved-value"


def test_working_copy_dir(tmp_path, monkeypatch):
    import tempfile
    assert working_copy_dir() == "recipes"                          # local editor: the clone's folder
    monkeypatch.setenv("RECIPEBOX_GITHUB_REPO", "me/recipes")       # hosted: rebuilt from GitHub, so temp
    assert working_copy_dir() == os.path.join(tempfile.gettempdir(), "recipebox", "recipes")
    monkeypatch.setenv("RECIPEBOX_RECIPES", str(tmp_path))          # an explicit folder always wins
    assert working_copy_dir() == str(tmp_path)


def test_serve_uses_the_working_copy_dir(monkeypatch):
    import tempfile
    import uvicorn
    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: None)
    monkeypatch.setenv("RECIPEBOX_GITHUB_REPO", "me/recipes")
    main(["serve"])
    assert os.environ["RECIPEBOX_RECIPES"] == os.path.join(tempfile.gettempdir(), "recipebox", "recipes")
    main(["--recipes", "mine", "serve"])
    assert os.environ["RECIPEBOX_RECIPES"] == "mine"
