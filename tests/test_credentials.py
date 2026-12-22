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


@pytest.mark.parametrize("source", ["env", "legacy", "keyring"])
def test_reject_invalid_token_before_use(mock_config, monkeypatch, keychain, source):
    bad = "secret-value\n"
    if source == "env":
        monkeypatch.setenv("BEANHUB_ACCESS_TOKEN", bad)
    elif source == "legacy":
        get_config_path().write_text('[access_token]\ntoken = "secret-value\\n"')
    else:
        ensure_auth_config(API, None)
        keychain.entries[next(iter(keychain.entries))] = bad
    before = get_config_path().read_bytes()
    with pytest.raises(click.ClickException) as exc:
        ensure_auth_config(API, None)
    assert "secret-value" not in str(exc.value)
    assert get_config_path().read_bytes() == before


def test_symlink_migration_refused(mock_config, keychain):
    path = get_config_path()
    original = path.rename(path.with_suffix(".original"))
    path.symlink_to(original)
    with pytest.raises(click.ClickException, match="unlinked"):
        ensure_auth_config(API, None)
    assert path.is_symlink()
    assert mock_config.access_token.token in original.read_text()
    assert not keychain.entries


def test_stale_migration_cannot_overwrite_new_reference(mock_config, keychain):
    stale = load_config()
    ensure_auth_config(API, None)
    current = load_config()
    with pytest.raises(click.ClickException, match="config changed"):
        saved_token(stale, API)
    assert load_config() == current
    assert len(keychain.entries) == 1


def test_recover_missing_entry_preserves_settings(mock_config, keychain, cli_runner):
    with get_config_path().open("a") as fh:
        fh.write('\n[extensions]\nsetting = "keep"\n')
    ensure_auth_config(API, None)
    keychain.entries.clear()
    result = cli_runner.invoke(cli, ["logout"])
    assert result.exit_code != 0
    assert "--forget-keyring-reference" in result.output
    assert load_config().keyring is not None
    result = cli_runner.invoke(cli, ["logout", "--forget-keyring-reference"])
    assert result.exit_code == 0
    assert "Revoke the token" in result.output
    config = load_config()
    assert config.keyring is None
    assert config.repo == mock_config.repo
    assert config.extensions == {"setting": "keep"}


def test_chainer_selects_only_expected_native_backend(mocker, keychain):
    from keyring.backends.chainer import ChainerBackend
    from keyring.backends.SecretService import Keyring

    native = Keyring()
    mocker.patch.object(ChainerBackend, "backends", [keychain, native])
    mocker.patch("keyring.get_keyring", return_value=ChainerBackend())
    assert native_keyring() is native
    assert native_keyring("keyring.backends.SecretService.Keyring") is native
    with pytest.raises(click.ClickException, match="unavailable"):
        native_keyring("keyring.backends.kwallet.DBusKeyring")
