"""Resolve CLI credentials without putting keychain or CI secrets in Config."""

import hashlib
import os
import uuid

import click

from .config import AccessToken
from .config import Config
from .config import credential_update
from .config import get_config_path
from .config import KeyringReference
from .config import save_config

# Never let a chained backend silently write to a third-party plaintext store.
_NATIVE_BACKENDS = {
    "keyring.backends.macOS.Keyring",
    "keyring.backends.Windows.WinVaultKeyring",
    "keyring.backends.SecretService.Keyring",
    "keyring.backends.kwallet.DBusKeyring",
}


def validate_token(token: object, hint: str) -> str:
    # The token must be usable as an HTTP header value.
    if (
        not isinstance(token, str)
        or not token
        or not token.isascii()
        or not token.isprintable()
        or " " in token
    ):
        raise click.ClickException(f"Missing or invalid access token. {hint}")
    return token


def _backend_name(backend) -> str:
    cls = type(backend)
    return f"{cls.__module__}.{cls.__name__}"


def native_keyring(required: str | None = None):
    import keyring
    from keyring.backends.chainer import ChainerBackend

    try:
        selected = keyring.get_keyring()
        candidates = (
            selected.backends if isinstance(selected, ChainerBackend) else [selected]
        )
        for backend in candidates:
            name = _backend_name(backend)
            if name in _NATIVE_BACKENDS and (required is None or name == required):
                return backend
    except Exception:
        # Platform-specific exceptions can contain credential data.
        pass
    if required:
        raise click.ClickException(
            "Saved OS keychain unavailable. Restore your keychain or use BEANHUB_ACCESS_TOKEN."
        )
    raise click.ClickException(
        "No supported OS keychain available. Unlock your keychain or use "
        "BEANHUB_ACCESS_TOKEN. For plaintext storage set BEANHUB_TOKEN_STORAGE=file."
    )


def _service(api_url: str, keyring_id: str) -> str:
    endpoint = hashlib.sha256(api_url.rstrip("/").encode()).hexdigest()
    return f"BeanHub CLI:{endpoint}:{keyring_id}"


def store_token(config: Config, api_url: str, token: str, storage: str):
    with credential_update(config):
        _store_token(config, api_url, token, storage)


def _store_token(config: Config, api_url: str, token: str, storage: str):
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
                "keyring": KeyringReference(
                    id=keyring_id, backend=_backend_name(backend)
                ),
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
    if config.keyring is not None:
        backend = native_keyring(config.keyring.backend)
        try:
            token = backend.get_password(_service(api_url, config.keyring.id), "token")
        except Exception:
            raise click.ClickException(
                "Could not read the OS keychain. Unlock it and retry."
            ) from None
        if not token:
            raise click.ClickException(
                "Saved token missing from the OS keychain. Check BEANHUB_API_URL and your keychain. For a lost entry use bh logout --forget-keyring-reference."
            )
        return validate_token(token, "Check the OS keychain.")
    if config.access_token is None:
        return None
    token = validate_token(config.access_token.token, "Check config.toml.")
    if migrate and config.token_storage is None:
        storage = os.getenv("BEANHUB_TOKEN_STORAGE", "keyring")
        if storage not in ("file", "keyring"):
            raise click.ClickException("BEANHUB_TOKEN_STORAGE must be keyring or file.")
        if storage == "keyring":
            store_token(config, api_url, token, storage)
    return token


def _clear_config(config: Config):
    updated = config.model_copy(
        update={"keyring": None, "access_token": None, "token_storage": None}
    )
    if updated.model_dump(exclude_none=True):
        save_config(updated)
    else:
        get_config_path().unlink(missing_ok=True)


def clear_reference(config: Config):
    with credential_update(config):
        _clear_config(config)


def forget_token(config: Config, api_url: str):
    with credential_update(config):
        if config.keyring is not None:
            backend = native_keyring(config.keyring.backend)
            service = _service(api_url, config.keyring.id)
            try:
                backend.delete_password(service, "token")
                if backend.get_password(service, "token") is not None:
                    raise ValueError("Entry still present")
            except Exception:
                raise click.ClickException(
                    "Could not verify OS keychain removal. Check your keychain and retry bh logout."
                ) from None
        _clear_config(config)
