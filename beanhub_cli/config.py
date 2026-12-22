import pathlib
import tempfile
from contextlib import contextmanager
from typing import Literal

import click
from filelock import FileLock
from pydantic import BaseModel


class AccessToken(BaseModel):
    token: str


class Repository(BaseModel, extra="allow"):
    default: str | None = None


class KeyringReference(BaseModel):
    id: str
    backend: str


class Config(BaseModel, extra="allow"):
    access_token: AccessToken | None = None
    keyring: KeyringReference | None = None
    token_storage: Literal["file"] | None = None
    repo: Repository | None = None


def get_config_path() -> pathlib.Path:
    return pathlib.Path.home() / ".beanhub" / "config.toml"


def load_config(file_path: pathlib.Path | None = None) -> Config | None:
    import tomli

    if file_path is None:
        file_path = get_config_path()
    if not file_path.exists():
        return

    try:
        with file_path.open("rb") as fo:
            config = Config.model_validate(tomli.load(fo))
        if config.keyring and (config.access_token or config.token_storage):
            raise ValueError("Conflicting credentials")
        return config
    except (ValueError, OSError):
        raise click.ClickException(
            "Cannot read BeanHub config. Check config.toml and its permissions."
        ) from None


def check_config_path():
    path = get_config_path()
    if path.is_symlink() or (path.exists() and path.stat().st_nlink > 1):
        raise click.ClickException(
            "Use a regular, unlinked config.toml before changing credentials."
        )


@contextmanager
def credential_update(expected: Config):
    """Serialize writes and reject stale state after browser or network waits."""
    path = get_config_path()
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with FileLock(str(path) + ".lock", timeout=5):
            check_config_path()
            if (load_config() or Config()) != expected:
                raise click.ClickException("BeanHub config changed. Retry the command.")
            yield
    except OSError:
        raise click.ClickException(
            "Cannot update config.toml. Check permissions and retry."
        ) from None


def save_config(config: Config, file_path: pathlib.Path | None = None):
    import tomli_w

    if file_path is None:
        file_path = get_config_path()
    file_path.parent.mkdir(parents=True, exist_ok=True)

    # Replace only after serialization succeeds. NamedTemporaryFile starts private.
    temp = tempfile.NamedTemporaryFile(dir=file_path.parent, delete=False)
    temp_path = pathlib.Path(temp.name)
    try:
        with temp:
            tomli_w.dump(config.model_dump(exclude_none=True), temp)
        temp_path.replace(file_path)
    finally:
        temp_path.unlink(missing_ok=True)
