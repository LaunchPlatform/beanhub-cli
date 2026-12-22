import logging
import os
import platform
import sys
import time
import webbrowser

import click
import httpx
from nacl.encoding import URLSafeBase64Encoder
from nacl.exceptions import CryptoError
from nacl.public import PrivateKey
from nacl.public import SealedBox

from .cli import cli
from .config import check_config_path
from .config import Config
from .config import load_config
from .credentials import clear_reference
from .credentials import forget_token
from .credentials import native_keyring
from .credentials import saved_token
from .credentials import store_token
from .credentials import validate_token
from .environment import Environment
from .environment import pass_env
from .http_client import make_auth_client
from .http_client import make_client
from .internal_api.api.auth import create_auth_session
from .internal_api.api.auth import poll_auth_session
from .internal_api.client import Client
from .internal_api.models import AuthSessionPollResponse
from .internal_api.models import AuthSessionRequest
from .internal_api.models import AuthSessionResponse
from .internal_api.types import Unset

logger = logging.getLogger(__name__)


def _extract_polled_token(
    payload: AuthSessionPollResponse,
    private_key: PrivateKey,
) -> str:
    encrypted = payload.encrypted_token
    if encrypted is None or isinstance(encrypted, Unset):
        # Older servers only return a plaintext token.
        token = payload.token
    else:
        if not isinstance(encrypted, str):
            raise click.ClickException("Invalid encrypted token. Run bh login again.")
        try:
            token = (
                SealedBox(private_key)
                .decrypt(encrypted.encode("ascii"), encoder=URLSafeBase64Encoder)
                .decode("utf-8")
            )
        except (CryptoError, ValueError):
            raise click.ClickException(
                "Could not decrypt the access token. Run bh login again."
            ) from None

    return validate_token(token, "Run bh login again.")


def run_login(client: Client, config: Config, api_url: str, storage: str):
    private_key = PrivateKey.generate()
    public_key = private_key.public_key.encode(encoder=URLSafeBase64Encoder).decode(
        "ascii"
    )
    auth_session = create_auth_session.sync(
        body=AuthSessionRequest(
            hostname=platform.node(),
            public_key=public_key,
        ),
        client=client,
    )
    if not isinstance(auth_session, AuthSessionResponse):
        raise click.ClickException("Could not create an auth session.")
    logger.info(
        "Auth Code: %s",
        auth_session.code,
    )
    if not webbrowser.open(auth_session.auth_url, new=2):
        logger.info(
            "Cannot open auth url, please open it manually in your browser: %s",
            auth_session.auth_url,
        )

    logger.info(
        "Waiting granting access for current auth session: %s ...", auth_session.id
    )
    while True:
        time.sleep(5)
        # TODO: provide a websocket for updates in the future
        resp = poll_auth_session.sync_detailed(
            secret_token=auth_session.secret_token,
            auth_session_id=auth_session.id,
            client=client,
        )
        if resp.status_code == 202:
            logger.debug("Session access not granted yet, try again later")
            continue
        if not isinstance(resp.parsed, AuthSessionPollResponse):
            raise click.ClickException(
                f"Failed to fetch access token (HTTP {resp.status_code}). Run bh login again."
            )
        token = _extract_polled_token(resp.parsed, private_key)
        try:
            store_token(config, api_url, token, storage)
        except (click.ClickException, OSError):
            raise click.ClickException(
                "Could not save your login. Revoke the newly granted token at https://app.beanhub.io/access-tokens/ and retry."
            ) from None
        logger.info("Session access granted, saved token using %s", storage)
        break
    logger.info("done")


@cli.command(name="login", help="Login your BeanHub account")
@click.option(
    "--token-storage",
    type=click.Choice(["keyring", "file"]),
    default="keyring",
    envvar="BEANHUB_TOKEN_STORAGE",
    show_default=True,
    help="Use the OS keychain or explicitly save plaintext in config.toml.",
)
@pass_env
def main(env: Environment, token_storage: str):
    _check_environment()
    check_config_path()
    config = load_config() or Config()
    if config.keyring is not None or config.access_token is not None:
        logger.error(
            'Already logged in. Run "bh logout" to remove the saved access token first'
        )
        sys.exit(-1)
    if token_storage == "keyring":
        native_keyring()
    else:
        logger.warning("Saving the access token in plaintext in config.toml.")

    logger.info("Creating auth session ...")
    with make_client(base_url=env.api_base_url) as client:
        # Keep auth response bodies and URLs containing session secrets out of errors.
        try:
            run_login(client, config, env.api_base_url, token_storage)
        except httpx.RequestError:
            raise click.ClickException(
                "Could not reach BeanHub. Run bh login again."
            ) from None


def _check_environment():
    if "BEANHUB_ACCESS_TOKEN" in os.environ:
        raise click.ClickException(
            "Unset BEANHUB_ACCESS_TOKEN before changing saved credentials."
        )


def _revoke_access_token(base_url: str, token: str) -> httpx.Response:
    with make_auth_client(base_url=base_url, token=token) as client:
        return client.get_httpx_client().request("DELETE", "/v1/auth/token")


@cli.command(name="logout", help="Log out of your BeanHub account")
@click.option(
    "--forget-keyring-reference",
    is_flag=True,
    help="Only clear a stale keychain reference. Does not revoke the token or delete a keychain entry.",
)
@pass_env
def logout(env: Environment, forget_keyring_reference: bool):
    _check_environment()
    check_config_path()
    config = load_config() or Config()
    if forget_keyring_reference:
        if config.keyring is None:
            raise click.ClickException("No keychain reference to clear.")
        clear_reference(config)
        click.echo(
            "Only the reference was removed. Revoke the token at https://app.beanhub.io/access-tokens/ and remove any remaining OS keychain entry.",
            err=True,
        )
        return
    token = saved_token(config, env.api_base_url, migrate=False)
    if token is None:
        logger.info("Not logged in")
        return

    try:
        resp = _revoke_access_token(env.api_base_url, token)
    except httpx.RequestError:
        logger.error(
            "Could not reach BeanHub to revoke the access token, so you are still logged in. Try again."
        )
        sys.exit(-1)

    if resp.status_code == 204:
        forget_token(config, env.api_base_url)
        logger.info(
            "Logged out. Revoked the access token and removed it from this computer.",
        )
        return
    if resp.status_code == 401:
        forget_token(config, env.api_base_url)
        logger.info(
            "Logged out. The access token was already invalid. Removed it from this computer.",
        )
        return
    if resp.status_code == 404:
        forget_token(config, env.api_base_url)
        logger.warning(
            "Logged out on this computer. Delete this token at %s so it stops working.",
            "https://app.beanhub.io/access-tokens/",
        )
        return

    logger.error(
        "Could not revoke the access token (HTTP %s), so you are still logged in. Try again.",
        resp.status_code,
    )
    sys.exit(-1)
