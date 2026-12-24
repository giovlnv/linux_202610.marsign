import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

from pymobiledevice3.common import get_home_folder

from apple import data_dir

DEFAULT_DEVICE = "mars"


def _file():
    return data_dir() / "devices.json"


def _migrate():
    """One-device data (apps.json, pairing-host, one remote_<udid>.plist) becomes the device 'mars'.
    The old files are kept as *.pre-devices."""
    folder = data_dir()
    apps, host = folder / "apps.json", folder / "pairing-host"
    records = sorted(get_home_folder().glob("remote_*.plist"))
    if not (apps.exists() or host.exists() or records):
        return {}
    devices = {DEFAULT_DEVICE: {
        "udid": records[0].stem.removeprefix("remote_") if len(records) == 1 else None,
        "host": host.read_text().strip() if host.exists() else None,
        "apps": json.loads(apps.read_text()) if apps.exists() else {},
    }}
    _save(devices)
    for old in (apps, host):
        if old.exists():
            old.rename(old.with_name(old.name + ".pre-devices"))
    return devices


def load():
    path = _file()
    return json.loads(path.read_text()) if path.exists() else _migrate()


def _save(devices):
    _file().write_text(json.dumps(devices, indent=2))


def _entry(devices, name):
    return devices.setdefault(name, {"udid": None, "host": None, "apps": {}})


def device(name):
    return load().get(name)


def apps(name):
    return (device(name) or {}).get("apps", {})


def update_device(name, udid=None, host=None):
    """Sets a device's udid and pairing host, adding the device if new. One phone belongs to one device."""
    devices = load()
    owner = next((n for n, d in devices.items() if udid and n != name and d.get("udid") == udid), None)
    if owner:
        raise ValueError(f"That iPhone ({udid}) is already the device '{owner}'.")
    entry = _entry(devices, name)
    entry.update({k: v for k, v in (("udid", udid), ("host", host)) if v})
    _save(devices)
    return entry


def ipa_path(entry):
    stored = Path(entry["ipa"])
    if not stored.is_absolute():
        return data_dir() / stored
    return stored if stored.is_file() else data_dir() / "ipas" / stored.name


def record(name, ipa, app, signed_bundle_id, expires):
    folder = data_dir() / "ipas" / name
    folder.mkdir(parents=True, exist_ok=True)
    stored = folder / f"{app['bundle_id']}.ipa"
    if Path(ipa).resolve() != stored.resolve():
        shutil.copyfile(ipa, stored)
    devices = load()
    _entry(devices, name)["apps"][signed_bundle_id] = {
        "name": app["name"],
        "version": app["version"],
        "ipa": f"ipas/{name}/{stored.name}",
        "expires": expires.replace(tzinfo=expires.tzinfo or timezone.utc).isoformat(),
    }
    _save(devices)


def forget(name, signed_bundle_id):
    devices = load()
    entry = devices.get(name, {}).get("apps", {}).pop(signed_bundle_id, None)
    _save(devices)
    return entry


def days_left(entry, now=None):
    expires = datetime.fromisoformat(entry["expires"])
    return (expires - (now or datetime.now(timezone.utc))).total_seconds() / 86400


def until(expires):
    """Expiry date as shown everywhere: day/month in local time (naive datetimes are already local)."""
    return f"{expires.astimezone():%d/%m}"


def describe(entry, now=None):
    """'until 26/11, 5.3 days left', or 'expired on 20/11' once it has run out."""
    left = days_left(entry, now)
    expires = datetime.fromisoformat(entry["expires"])
    if left <= 0:
        return f"expired on {until(expires)}"
    return f"until {until(expires)}, {left:.1f} {'day' if f'{left:.1f}' == '1.0' else 'days'} left"
