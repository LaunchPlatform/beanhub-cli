import pathlib
import platform
import secrets
import uuid

import httpx
import pytest
from click.testing import CliRunner
from nacl.encoding import URLSafeBase64Encoder
from nacl.public import PrivateKey
from nacl.public import SealedBox
from pytest_httpx import HTTPXMock
from pytest_mock import MockFixture

from beanhub_cli.config import Config
from beanhub_cli.config import get_config_path
from beanhub_cli.config import load_config
from beanhub_cli.config import save_config
from beanhub_cli.credentials import saved_token
from beanhub_cli.main import cli


@pytest.fixture
def login_session(mock_home: pathlib.Path, httpx_mock: HTTPXMock, mocker: MockFixture):
    mocker.patch("beanhub_cli.login.time.sleep")
    open_browser = mocker.patch("webbrowser.open")
    private_key = PrivateKey.generate()
    mocker.patch("beanhub_cli.login.PrivateKey.generate", return_value=private_key)
    public_key_b64 = private_key.public_key.encode(encoder=URLSafeBase64Encoder).decode(
        "ascii"
    )
    secret_token = secrets.token_urlsafe(8)
    session_id = uuid.uuid4()
    auth_url = (
        f"https://app.beanhub.io/access-tokens/create?auth_session_id={session_id}"
    )
    httpx_mock.add_response(
        url="https://api.beanhub.io/v1/auth/sessions",
        method="POST",
        status_code=201,
        json=dict(
            id=str(session_id),
            code="ABCD-1234",
            auth_url=auth_url,
            secret_token=secret_token,
        ),
        match_json=dict(hostname=platform.node(), public_key=public_key_b64),
    )
    poll_url = httpx.URL(
        f"https://api.beanhub.io/v1/auth/sessions/{session_id}/poll",
        params=dict(secret_token=secret_token),
    )

    def poll(payload, status_code=200):
        httpx_mock.add_response(
            url=poll_url, method="GET", status_code=status_code, json=payload
        )

    yield poll, SealedBox(private_key.public_key), open_browser
    open_browser.assert_called_once_with(auth_url, new=2)


@pytest.mark.parametrize("open_browser_success", [True, False])
@pytest.mark.parametrize("include_plaintext", [True, False])
def test_login(
    cli_runner: CliRunner,
    login_session,
    open_browser_success: bool,
    include_plaintext: bool,
):
    poll, box, open_browser = login_session
    open_browser.return_value = open_browser_success
    mock_token = secrets.token_urlsafe(8)
    encrypted = box.encrypt(mock_token.encode(), encoder=URLSafeBase64Encoder).decode()
    poll(dict(code="try_again", message="Try again later"), 202)
    payload = dict(encrypted_token=encrypted)
    if include_plaintext:
        payload["token"] = "ignored-plaintext"
    poll(payload)

    result = cli_runner.invoke(cli, ["login"])
    assert result.exit_code == 0
    config = load_config()
    assert config.access_token is None
    assert mock_token not in get_config_path().read_text()
    assert saved_token(config, "https://api.beanhub.io") == mock_token
    assert config.repo is None


def test_login_falls_back_to_plaintext_token_for_legacy_server(
    cli_runner: CliRunner, login_session, mock_config: Config
):
    mock_config.access_token = None
    save_config(mock_config)
    poll, _, _ = login_session
    mock_token = secrets.token_urlsafe(8)
    poll(dict(token=mock_token))

    result = cli_runner.invoke(cli, ["login"])
    assert result.exit_code == 0
    config = load_config()
    assert config.access_token is None
    assert mock_token not in get_config_path().read_text()
    assert saved_token(config, "https://api.beanhub.io") == mock_token
    assert config.repo == mock_config.repo


@pytest.mark.parametrize(
    "status, payload",
    [
        (500, {"detail": "ignored-plaintext"}),
        (404, {"detail": "Not Found"}),
        (422, {"detail": []}),
        (200, {}),
        (200, {"token": None, "encrypted_token": None}),
        (200, {"token": " "}),
        (200, {"token": 42}),
        (200, {"token": "bad\nheader"}),
        (200, {"encrypted_token": 42, "token": "ignored-plaintext"}),
        (200, {"encrypted_token": "invalid", "token": "ignored-plaintext"}),
        (200, {"encrypted_token": "AAAA", "token": "ignored-plaintext"}),
    ],
)
def test_login_rejects_invalid_response(
    cli_runner: CliRunner, login_session, status, payload
):
    poll, _, _ = login_session
    poll(payload, status)
    result = cli_runner.invoke(cli, ["login"])
    assert result.exit_code == 1
    assert "Run bh login again" in result.output
    assert "ignored-plaintext" not in result.output
    assert load_config() is None


@pytest.mark.parametrize("raw", [b"", b"\xff"])
def test_login_rejects_invalid_decrypted_token(
    cli_runner: CliRunner, login_session, raw
):
    poll, box, _ = login_session
    encrypted = box.encrypt(raw, encoder=URLSafeBase64Encoder).decode()
    poll(dict(encrypted_token=encrypted, token="ignored-plaintext"))
    result = cli_runner.invoke(cli, ["login"])
    assert result.exit_code == 1
    assert "Run bh login again" in result.output
    assert load_config() is None


def test_login_rejected_session(
    cli_runner: CliRunner, httpx_mock: HTTPXMock, mock_home
):
    httpx_mock.add_response(method="POST", status_code=422, json={"detail": []})
    result = cli_runner.invoke(cli, ["login"])
    assert result.exit_code == 1
    assert "Could not create an auth session" in result.output
    assert load_config() is None


def test_login_network_error(cli_runner: CliRunner, httpx_mock: HTTPXMock, mock_home):
    httpx_mock.add_exception(httpx.ConnectError("sensitive request URL"))
    result = cli_runner.invoke(cli, ["login"])
    assert result.exit_code == 1
    assert "Could not reach BeanHub" in result.output
    assert "sensitive request URL" not in result.output
    assert load_config() is None


def test_already_login(
    cli_runner: CliRunner,
    mock_config: Config,
):
    _ = mock_config
    cli_runner.mix_stderr = False
    result = cli_runner.invoke(cli, ["login"])
    assert result.exit_code == -1
    assert "Already logged in" in result.stderr
    assert "bh logout" in result.stderr


def _mock_revoke(httpx_mock: HTTPXMock, token: str, status_code: int):
    httpx_mock.add_response(
        url="https://api.beanhub.io/v1/auth/token",
        method="DELETE",
        status_code=status_code,
        match_headers={"access-token": token},
    )


def test_logout_keeps_other_settings(
    cli_runner: CliRunner,
    httpx_mock: HTTPXMock,
    mock_config: Config,
):
    token = mock_config.access_token.token
    _mock_revoke(httpx_mock, token, 204)
    cli_runner.mix_stderr = False
    result = cli_runner.invoke(cli, ["logout"])
    assert result.exit_code == 0
    assert "Revoked the access token" in result.stderr

    config = load_config()
    assert config is not None
    assert config.access_token is None
    assert config.repo is not None
    assert config.repo.default == mock_config.repo.default
    saved = pathlib.Path.home().joinpath(".beanhub", "config.toml").read_text()
    assert token not in saved


@pytest.mark.parametrize("config_username", [None])
@pytest.mark.parametrize("config_repo_name", [None])
def test_logout_deletes_config_when_it_only_holds_the_token(
    cli_runner: CliRunner,
    httpx_mock: HTTPXMock,
    mock_home: pathlib.Path,
    mock_config: Config,
):
    _mock_revoke(httpx_mock, mock_config.access_token.token, 204)
    config_path = mock_home / ".beanhub" / "config.toml"
    assert config_path.exists()
    cli_runner.mix_stderr = False
    result = cli_runner.invoke(cli, ["logout"])
    assert result.exit_code == 0
    assert not config_path.exists()
    assert load_config() is None


@pytest.mark.parametrize(
    "status_code, message",
    [
        (401, "invalid"),
        (404, "stops working"),
    ],
)
def test_logout_drops_local_token_when_revoke_cannot_succeed(
    cli_runner: CliRunner,
    httpx_mock: HTTPXMock,
    mock_config: Config,
    status_code: int,
    message: str,
):
    _mock_revoke(httpx_mock, mock_config.access_token.token, status_code)
    cli_runner.mix_stderr = False
    result = cli_runner.invoke(cli, ["logout"])
    assert result.exit_code == 0
    assert message in result.stderr
    config = load_config()
    assert config.access_token is None
    assert config.repo.default == mock_config.repo.default


def test_logout_keeps_login_when_revoke_fails(
    cli_runner: CliRunner,
    httpx_mock: HTTPXMock,
    mock_config: Config,
):
    token = mock_config.access_token.token
    _mock_revoke(httpx_mock, token, 500)
    cli_runner.mix_stderr = False
    result = cli_runner.invoke(cli, ["logout"])
    assert result.exit_code == -1
    assert "still logged in" in result.stderr
    assert load_config().access_token.token == token


def test_logout_keeps_login_when_bean_hub_is_unreachable(
    cli_runner: CliRunner,
    httpx_mock: HTTPXMock,
    mock_config: Config,
):
    token = mock_config.access_token.token
    httpx_mock.add_exception(httpx.ConnectError("offline"))
    cli_runner.mix_stderr = False
    result = cli_runner.invoke(cli, ["logout"])
    assert result.exit_code == -1
    assert "still logged in" in result.stderr
    assert load_config().access_token.token == token


def test_logout_when_not_logged_in(
    cli_runner: CliRunner,
    httpx_mock: HTTPXMock,
    mock_home: pathlib.Path,
):
    _ = mock_home
    _ = httpx_mock
    cli_runner.mix_stderr = False
    result = cli_runner.invoke(cli, ["logout"])
    assert result.exit_code == 0
    assert "Not logged in" in result.stderr
    assert load_config() is None


def test_file_login(cli_runner, login_session, keychain):
    poll, _, _ = login_session
    poll({"token": "headless-token"})
    result = cli_runner.invoke(cli, ["login", "--token-storage", "file"])
    assert result.exit_code == 0
    assert "plaintext" in result.output
    assert saved_token(load_config(), "https://api.beanhub.io") == "headless-token"
    assert "headless-token" in get_config_path().read_text()
    assert not keychain.entries


def test_keychain_logout(cli_runner, login_session, httpx_mock, keychain):
    poll, _, _ = login_session
    poll({"token": "saved-token"})
    assert cli_runner.invoke(cli, ["login"]).exit_code == 0
    _mock_revoke(httpx_mock, "saved-token", 500)
    assert cli_runner.invoke(cli, ["logout"]).exit_code != 0
    assert keychain.entries
    _mock_revoke(httpx_mock, "saved-token", 204)
    assert cli_runner.invoke(cli, ["logout"]).exit_code == 0
    assert not keychain.entries
    assert load_config() is None


def test_logout_detects_failed_deletion(
    cli_runner, login_session, keychain, httpx_mock, mocker
):
    poll, _, _ = login_session
    poll({"token": "saved-token"})
    assert cli_runner.invoke(cli, ["login"]).exit_code == 0
    _mock_revoke(httpx_mock, "saved-token", 204)
    mocker.patch.object(keychain, "delete_password", return_value=None)
    result = cli_runner.invoke(cli, ["logout"])
    assert result.exit_code != 0
    assert "Could not verify" in result.output
    assert load_config().keyring is not None
