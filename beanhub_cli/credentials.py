"""Resolve CLI credentials without putting keychain or CI secrets in Config."""

import os
import uuid

import click

from .config import AccessToken
from .config import Config
from .config import get_config_path
from .config import save_config

# Never let a chained backend silently write to a third-party plaintext store.
_NATIVE_BACKENDS = {
    "keyring.backends.macOS.Keyring",
    "keyring.backends.Windows.WinVaultKeyring",
    "keyring.backends.SecretService.Keyring",
    "keyring.backends.kwallet.DBusKeyring",
}


def native_keyring():
    import keyring
    from keyring.backends.chainer import ChainerBackend

    try:
        selected = keyring.get_keyring()
        candidates = (
            selected.backends if isinstance(selected, ChainerBackend) else [selected]
        )
        for backend in candidates:
            cls = type(backend)
            if f"{cls.__module__}.{cls.__name__}" in _NATIVE_BACKENDS:
                return backend
    except Exception:
        # Platform-specific exceptions can contain credential data.
        pass
    raise click.ClickException(
        "No supported OS keychain available. Unlock your keychain or use "
        "BEANHUB_ACCESS_TOKEN. For plaintext storage set BEANHUB_TOKEN_STORAGE=file."
    )


def _service(api_url: str, keyring_id: str) -> str:
    return f"BeanHub CLI:{api_url.rstrip('/')}:{keyring_id}"


def store_token(config: Config, api_url: str, token: str, storage: str):
    if storage == "file":
        config.access_token = AccessToken(token=token)
        config.token_storage = "file"
        save_config(config)
        return

    backend = native_keyring()
    keyring_id = str(uuid.uuid4())
    service = _service(api_url, keyring_id)
    try:
        backend.set_password(service, "token", token)
        if backend.get_password(service, "token") != token:
            raise ValueError("Keychain verification failed")
        updated = config.model_copy(
            update={
                "access_token": None,
                "keyring_id": keyring_id,
                "token_storage": None,
            }
        )
        save_config(updated)
    except Exception:
        try:
            backend.delete_password(service, "token")
        except Exception:
            pass
        raise click.ClickException(
            "Could not save and verify the token in the OS keychain. Check your keychain and config permissions."
        ) from None


def saved_token(config: Config, api_url: str, *, migrate: bool = True) -> str | None:
    if config.keyring_id is not None:
        backend = native_keyring()
        try:
            token = backend.get_password(_service(api_url, config.keyring_id), "token")
        except Exception:
            raise click.ClickException(
                "Could not read the OS keychain. Unlock it and retry."
            ) from None
        if not token:
            raise click.ClickException(
                "Saved token missing from the OS keychain. Check BEANHUB_API_URL and your keychain."
            )
        return token
    if config.access_token is None:
        return None
    token = config.access_token.token
    if migrate and config.token_storage is None:
        storage = os.getenv("BEANHUB_TOKEN_STORAGE", "keyring")
        if storage not in ("file", "keyring"):
            raise click.ClickException("BEANHUB_TOKEN_STORAGE must be keyring or file.")
        if storage == "keyring":
            store_token(config, api_url, token, storage)
    return token


def forget_token(config: Config, api_url: str):
    if config.keyring_id is not None:
        backend = native_keyring()
        try:
            backend.delete_password(_service(api_url, config.keyring_id), "token")
        except Exception:
            raise click.ClickException(
                "Could not remove the OS keychain entry. Retry bh logout."
            ) from None
    config.keyring_id = None
    config.access_token = None
    config.token_storage = None
    if config.model_dump(exclude_none=True):
        save_config(config)
    else:
        get_config_path().unlink(missing_ok=True)
