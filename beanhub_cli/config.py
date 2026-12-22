import pathlib
import tempfile
from typing import Literal

from pydantic import BaseModel


class AccessToken(BaseModel):
    token: str


class Repository(BaseModel):
    default: str | None = None


class Config(BaseModel):
    access_token: AccessToken | None = None
    keyring_id: str | None = None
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

    with file_path.open("rb") as fo:
        obj = tomli.load(fo)
        return Config.model_validate(obj)


def save_config(config: Config, file_path: pathlib.Path | None = None):
    import tomli_w

    if file_path is None:
        file_path = get_config_path()
    file_path.parent.mkdir(parents=True, exist_ok=True)

    # Replace only after serialization succeeds. NamedTemporaryFile starts private.
    with tempfile.NamedTemporaryFile(dir=file_path.parent, delete=False) as fo:
        temp_path = pathlib.Path(fo.name)
        try:
            tomli_w.dump(config.model_dump(mode="json", exclude_none=True), fo)
            fo.close()
            temp_path.replace(file_path)
        finally:
            temp_path.unlink(missing_ok=True)
