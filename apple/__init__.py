import os
from functools import lru_cache
from pathlib import Path

import certifi

ROOT = Path(__file__).resolve().parent.parent


class AppleError(Exception):
    pass


def _data_path():
    custom = os.environ.get("MARSIGN_DATA")
    return Path(custom) if custom else Path.home() / ".local" / "share" / "Marsign"


def data_dir():
    path = _data_path()
    path.mkdir(parents=True, exist_ok=True)
    return path


def load_env(path=None):
    """Settings from the data folder's env file, as the timer gets them; variables already set win."""
    path = path or _data_path() / "env"
    if not path.is_file():
        return
    for line in path.read_text().splitlines():
        key, sep, value = line.strip().partition("=")
        if sep and key and value.strip() and not key.startswith("#"):
            os.environ.setdefault(key.strip(), value.strip().strip("'\""))


load_env()


@lru_cache(maxsize=1)
def ca_bundle():
    bundle = data_dir() / "ca_bundle.pem"
    bundle.write_bytes(Path(certifi.where()).read_bytes() + b"\n" + (ROOT / "certs" / "apple_ca.pem").read_bytes())
    return str(bundle)
