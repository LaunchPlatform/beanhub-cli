import os

import click
import pytest

from beanhub_cli.auth import ensure_auth_config
from beanhub_cli.config import get_config_path
from beanhub_cli.config import load_config
from beanhub_cli.credentials import native_keyring
from beanhub_cli.credentials import saved_token
from beanhub_cli.main import cli

API = "https://api.beanhub.io"


def test_migration(mock_config, keychain):
    token = mock_config.access_token.token
    assert ensure_auth_config(API, None).token == token
    assert token not in get_config_path().read_text()
    assert load_config().repo == mock_config.repo
    assert ensure_auth_config(API, None).token == token
    assert len(keychain.entries) == 1
    with pytest.raises(click.ClickException):
        ensure_auth_config("https://other.example", None)


@pytest.mark.parametrize("failure", ["write", "verify", "config"])
def test_failed_migration_keeps_original(mock_config, keychain, mocker, failure):
    before = get_config_path().read_bytes()
    if failure == "write":
        mocker.patch.object(
            keychain,
            "set_password",
            side_effect=RuntimeError(mock_config.access_token.token),
        )
    elif failure == "verify":
        mocker.patch.object(keychain, "get_password", return_value="wrong")
    else:
        mocker.patch("pathlib.Path.replace", side_effect=OSError)
    with pytest.raises(click.ClickException) as exc:
        ensure_auth_config(API, None)
    assert mock_config.access_token.token not in str(exc.value)
    assert get_config_path().read_bytes() == before
    assert not keychain.entries


def test_explicit_file_opt_out(mock_config, monkeypatch, keychain):
    monkeypatch.setenv("BEANHUB_TOKEN_STORAGE", "file")
    assert ensure_auth_config(API, None).token == mock_config.access_token.token
    assert not keychain.entries
    if os.name != "nt":
        assert get_config_path().stat().st_mode & 0o777 == 0o600


def test_environment_precedence(mock_config, monkeypatch, keychain, cli_runner):
    before = get_config_path().read_bytes()
    monkeypatch.setenv("BEANHUB_ACCESS_TOKEN", "ci-secret")
    auth = ensure_auth_config(API, None)
    assert auth.token == "ci-secret"
    assert auth.repo == "MOCK_REPO"
    for command in ("login", "logout"):
        result = cli_runner.invoke(cli, [command])
        assert result.exit_code != 0
        assert "Unset BEANHUB_ACCESS_TOKEN" in result.output
        assert "ci-secret" not in result.output
    assert get_config_path().read_bytes() == before
    assert not keychain.entries


def test_environment_without_config(mock_home, monkeypatch):
    monkeypatch.setenv("BEANHUB_ACCESS_TOKEN", "ci-secret")
    assert ensure_auth_config(API, "user/book").token == "ci-secret"
    assert not get_config_path().exists()


def test_missing_entry_never_uses_file(mock_config, keychain, monkeypatch):
    ensure_auth_config(API, None)
    keychain.entries.clear()
    monkeypatch.setenv("BEANHUB_TOKEN_STORAGE", "file")
    with pytest.raises(click.ClickException):
        saved_token(load_config(), API)
    assert load_config().access_token is None


def test_unknown_backend_rejected(mocker, keychain):
    mocker.patch("keyring.get_keyring", return_value=keychain)
    with pytest.raises(click.ClickException, match="No supported OS keychain"):
        native_keyring()
