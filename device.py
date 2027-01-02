import platform
import shutil
from contextlib import asynccontextmanager
from pathlib import Path

from pymobiledevice3.common import get_home_folder
from pymobiledevice3.exceptions import ConnectionFailedToUsbmuxdError, RemotePairingCompletedError
from pymobiledevice3.lockdown import create_using_usbmux
from pymobiledevice3.remote import tunnel_service, userspace_tunnel
from pymobiledevice3.usbmux import list_devices


class DeviceNotFound(Exception):
    pass


async def usb_devices():
    try:
        return await list_devices()
    except ConnectionFailedToUsbmuxdError:
        return []


async def _wifi_provider(udid):
    services = await tunnel_service.get_remote_pairing_tunnel_services(udid=udid)
    if not services:
        if not (record_path(udid).is_file() if udid else pairing_records()):
            raise DeviceNotFound("No iPhone on USB, and Wi-Fi isn't set up on this machine yet. Plug the iPhone in,"
                                 " or run marsign.py pair-wifi once (or import-pairing with a record from another machine).")
        raise DeviceNotFound("iPhone not found on Wi-Fi. Keep it on the same network as this computer.")
    for extra in services[1:]:
        await extra.close()
    return services[0], None


@asynccontextmanager
async def wifi(udid=None, host=None):
    async def provider(serial, autopair, remotepairing_fallback=True):
        return await _wifi_provider(udid)

    userspace_tunnel._create_no_root_tunnel_provider = provider
    host, node = host or platform.node(), platform.node
    platform.node = lambda: host
    try:
        async with userspace_tunnel.UserspaceRsdTunnel() as rsd:
            yield rsd
    finally:
        platform.node = node


@asynccontextmanager
async def connect(udid=None, host=None):
    usb = [d for d in await usb_devices() if d.is_usb and udid in (None, d.serial)]
    if not usb:
        async with wifi(udid, host) as rsd:
            yield rsd
        return
    lockdown = await create_using_usbmux(serial=usb[0].serial)
    try:
        yield lockdown
    finally:
        await lockdown.close()


def pairing_records():
    return sorted(get_home_folder().glob("remote_*.plist"))


def record_path(udid):
    return get_home_folder() / f"remote_{udid}.plist"


async def pair_wifi(udid=None, others=()):
    """Pairs the plugged-in iPhone (udid, or any not in others); returns the record and the udid."""
    usb = [d for d in await usb_devices() if d.is_usb and udid in (None, d.serial) and d.serial not in others]
    if not usb:
        raise DeviceNotFound("Plug the iPhone in over USB and unlock it.")
    lockdown = await create_using_usbmux(serial=usb[0].serial)
    try:
        service = await tunnel_service.RemotePairingLockdownService.create(lockdown)
        try:
            await service.connect(autopair=True)
        except RemotePairingCompletedError:
            pass
        finally:
            await service.close()
        return record_path(lockdown.udid), lockdown.udid
    finally:
        await lockdown.close()


def import_pairing(path):
    """Copies a remote_<udid>.plist into place; returns it and the udid."""
    source = Path(path)
    if not source.name.startswith("remote_") or source.suffix != ".plist":
        raise ValueError(f"{source.name} isn't a pairing record; expected the remote_<udid>.plist made by pair-wifi")
    target = get_home_folder() / source.name
    if source.resolve() != target.resolve():
        shutil.copyfile(source, target)
    target.chmod(0o600)
    return target, source.stem.removeprefix("remote_")
