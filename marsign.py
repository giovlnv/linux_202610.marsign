import argparse
import asyncio
import getpass
import platform
import shutil
import subprocess
import sys
import tempfile
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

from pymobiledevice3.lockdown import create_using_usbmux
from pymobiledevice3.services.installation_proxy import InstallationProxyService

import device
import notify
import registry
import signer
from apple import AppleError, account, data_dir, portal

SERVICE = "marsign-refresh"
UNIT_DIR = Path("/etc/systemd/system")
CREDSTORE = Path("/etc/credstore.encrypted")


def columns(rows):
    """Lines with every column but the last padded to the same width, so lists read down."""
    widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]) - 1)] if rows else []
    return ["  ".join([cell.ljust(w) for cell, w in zip(row, widths)] + [row[-1]]) for row in rows]


def check_ipa(path):
    ipa = Path(path)
    if not ipa.is_file():
        sys.exit(f"File not found: {ipa}")
    return ipa


async def describe(dev, connection):
    name = await dev.get_value(key="DeviceName")
    version = await dev.get_value(key="ProductVersion")
    udid = await dev.get_value(key="UniqueDeviceID")
    known = next((n for n, d in registry.load().items() if d.get("udid") == udid), None)
    print(f"{name}  iOS {version}  [{connection}]  {udid}" + (f"  ({known})" if known else ""))


def several_devices():
    return len(registry.load()) > 1


def label(name):
    """Device name in front of output lines, only once there is more than one device."""
    return f"{name}: " if several_devices() else ""


async def cmd_devices(args):
    usb = [d for d in await device.usb_devices() if d.is_usb]
    for d in usb:
        lockdown = await create_using_usbmux(serial=d.serial)
        try:
            await describe(lockdown, "USB")
        finally:
            await lockdown.close()
    if usb:
        return
    known = registry.load()
    if args.udid or len(known) <= 1:
        entry = next(iter(known.values()), {})
        async with device.wifi(args.udid or entry.get("udid"), entry.get("host")) as rsd:
            await describe(rsd, "Wi-Fi")
        return
    for name, entry in known.items():
        try:
            async with device.wifi(entry.get("udid"), entry.get("host")) as rsd:
                await describe(rsd, "Wi-Fi")
        except device.DeviceNotFound as e:
            print(f"{name}: {e}")


@asynccontextmanager
async def connect(args, name):
    """The phone of device NAME, over USB or Wi-Fi; a phone not seen before is remembered under NAME."""
    entry = registry.device(name) or {}
    known = entry.get("udid")
    try:
        async with device.connect(args.udid or known, entry.get("host")) as dev:
            udid = await dev.get_value(key="UniqueDeviceID")
            if known and udid != known:
                raise ValueError(f"That iPhone ({udid}) isn't {name} ({known}).")
            if not known:
                registry.update_device(name, udid=udid)
            yield dev
    except device.DeviceNotFound as e:
        raise device.DeviceNotFound(f"{label(name)}{e}") from None


async def cmd_apps(args):
    async with connect(args, args.device) as dev:
        async with InstallationProxyService(lockdown=dev) as proxy:
            apps = await proxy.get_apps(application_type="User")
    if not apps:
        print("No apps on the iPhone besides Apple's. Install one with: marsign.py install app.ipa")
    rows = [[info.get("CFBundleDisplayName") or info.get("CFBundleName", "?"),
             info.get("CFBundleShortVersionString", "?"), bundle_id] for bundle_id, info in sorted(apps.items())]
    for line in columns(rows):
        print(line)


async def cmd_login(args):
    saved = None if args.email else account.saved_email()
    if saved:
        print(f"Apple ID: {saved}")
    email = args.email or saved or input("Apple ID: ").strip()
    note = "not saved" if args.no_save else "saved in the system keyring"
    password = getpass.getpass(f"Password ({note}): ")
    s = account.login(email, password, lambda prompt: input(prompt).strip(), save_password=not args.no_save)
    print(f"Signed in as {s['email']}")
    print(f"Team {portal.team()}")


async def cmd_logout(args):
    account.logout()
    print("Signed out")


async def cmd_save_password(args):
    password = getpass.getpass("Apple ID password (encrypted with systemd-creds): ")
    subprocess.run(["sudo", "install", "-d", "-m", "700", str(CREDSTORE)], check=True)
    subprocess.run(
        ["sudo", "systemd-creds", "encrypt", f"--name={account.CREDENTIAL_NAME}", "-",
         str(CREDSTORE / account.CREDENTIAL_NAME)],
        input=password.encode(), check=True)
    print(f"Saved to {CREDSTORE / account.CREDENTIAL_NAME}; only {SERVICE}.service can read it")


async def cmd_setup(args):
    print(f"zsign ready: {signer.ensure_zsign()}")


async def cmd_profile(args):
    info = signer.read_profile(args.profile)
    print(f"Name:      {info['name']}")
    print(f"Bundle ID: {info['bundle_id']}")
    print(f"Team:      {info['team']}")
    print(f"Expires:   {aware(info['expires']).astimezone():%d/%m/%Y %H:%M}")
    print(f"Devices:   {', '.join(info['devices']) or 'none'}")


def aware(expires):
    """Profile dates come from the plist without a timezone; they are UTC."""
    return expires.replace(tzinfo=expires.tzinfo or timezone.utc)


def manual_sign(args, ipa, output=None):
    if not (args.p12 and args.profile):
        sys.exit("Manual signing needs both --p12 and --profile.")
    out, info = signer.sign(ipa, args.p12, args.profile, args.password, output)
    print(f"Signed {info['bundle_id']} (until {registry.until(aware(info['expires']))}) -> {out}")
    return out


async def cmd_sign(args):
    manual_sign(args, check_ipa(args.ipa), args.output)


async def push(dev, signed):
    print("Installing on the iPhone...")
    async with InstallationProxyService(lockdown=dev) as proxy:
        await proxy.install_from_local(signed)


async def sign_and_push(dev, ipa, name):
    app = signer.ipa_info(ipa)
    device_name = await dev.get_value(key="DeviceName")
    udid = await dev.get_value(key="UniqueDeviceID")
    print(f"{app['name']} {app['version']} -> {device_name}")
    assets = portal.provision(app["bundle_id"], app["name"], udid, device_name)
    signed = Path(tempfile.gettempdir()) / f"marsign-{assets['bundle_id']}.ipa"
    _, info = signer.sign(ipa, assets["p12"], assets["profile"], assets["password"], signed)
    info["expires"] = aware(info["expires"])
    print(f"Signed {info['bundle_id']} (until {registry.until(info['expires'])})")
    await push(dev, signed)
    signed.unlink(missing_ok=True)
    registry.record(name, ipa, app, info["bundle_id"], info["expires"])
    print(f"Installed {app['name']}")
    return info


async def cmd_install(args):
    ipa = check_ipa(args.ipa)
    async with connect(args, args.device) as dev:
        if args.unsigned_ok or args.p12 or args.profile:
            await push(dev, ipa if args.unsigned_ok else manual_sign(args, ipa))
            print(f"Installed {ipa.name}")
        else:
            await sign_and_push(dev, ipa, args.device)


def device_flag(name):
    return "" if name == registry.DEFAULT_DEVICE else f" --device {name}"


async def cmd_pair_wifi(args):
    known = registry.load()
    others = [d["udid"] for n, d in known.items() if n != args.device and d.get("udid")]
    record, udid = await device.pair_wifi(args.udid or known.get(args.device, {}).get("udid"), others)
    host = platform.node()
    registry.update_device(args.device, udid=udid, host=host)
    print(f"Wi-Fi pairing record for {args.device}: {record}")
    print("It gives full access to this iPhone; keep it private.")
    print(f"Copy it to the machine that re-signs and run: marsign.py import-pairing <file>{device_flag(args.device)} --host {host}")


async def cmd_import_pairing(args):
    target, udid = device.import_pairing(args.record)
    entry = registry.update_device(args.device, udid=udid, host=args.host)
    print(f"Imported to {target} for {args.device}")
    print(f"Connecting as {entry.get('host') or platform.node()}")


def chosen_devices(args):
    """--device NAME, or every known device."""
    known = registry.load()
    if args.device and args.device not in known:
        sys.exit(f"No device named {args.device}. Known: {', '.join(known) or 'none yet'}")
    return [args.device] if args.device else list(known)


async def cmd_status(args):
    names = chosen_devices(args)
    if not any(registry.apps(n) for n in names):
        print("No apps installed through Marsign yet. Install one with: marsign.py install app.ipa")
        return
    rows = [[label(n) + entry["name"], entry["version"], registry.describe(entry), bundle_id]
            for n in names for bundle_id, entry in sorted(registry.apps(n).items())]
    for line in columns(rows):
        print(line)
    if any(registry.days_left(e) <= 0 for n in names for e in registry.apps(n).values()):
        print("Expired apps no longer open; marsign.py refresh re-signs them.")


async def refresh(args, name, due):
    resigned, failed = [], []
    async with connect(args, name) as dev:
        for entry in due.values():
            ipa = registry.ipa_path(entry)
            if not ipa.is_file():
                failed.append(f"{entry['name']}: stored .ipa missing, install it again")
                continue
            try:
                info = await sign_and_push(dev, ipa, name)
                resigned.append((entry["name"], info["expires"]))
            except Exception as e:
                failed.append(f"{entry['name']}: {e}")
    return resigned, failed


async def refresh_device(args, name):
    """Re-signs what is due on one device and notifies; returns the problems, if any."""
    apps = registry.apps(name)
    due = {b: e for b, e in apps.items() if args.force or registry.days_left(e) <= args.days}
    print(f"[{datetime.now():%Y-%m-%d %H:%M}] {label(name)}{len(due)} of {len(apps)} {'app' if len(apps) == 1 else 'apps'} due for refresh")
    if not due:
        if apps:
            entry = min(apps.values(), key=registry.days_left)
            print(f"Next: {entry['name']} ({registry.describe(entry)}); re-signed at {args.days:g} {'day' if args.days == 1 else 'days'} or less")
        return []
    who = name if several_devices() else None
    try:
        resigned, failed = await refresh(args, name, due)
    except device.DeviceNotFound as e:
        notify.report(device=who, unreachable=[(a["name"], registry.describe(a)) for a in due.values()],
                      days_left=min(registry.days_left(a) for a in due.values()))
        return [str(e)]
    except Exception as e:
        notify.report(device=who, failed=[f"{type(e).__name__}: {e}"])
        return [f"{label(name)}{type(e).__name__}: {e}"]
    notify.report(device=who, resigned=resigned, failed=failed)
    return [label(name) + f for f in failed]


async def cmd_refresh(args):
    names = chosen_devices(args)
    if not any(registry.apps(n) for n in names):
        print(f"[{datetime.now():%Y-%m-%d %H:%M}] 0 of 0 apps due for refresh")
        print("No apps installed through Marsign yet. Install one with: marsign.py install app.ipa")
        return
    problems = [p for n in names for p in await refresh_device(args, n)]
    if problems:
        sys.exit("Refresh failed for:\n  " + "\n  ".join(problems))


async def cmd_uninstall(args):
    entry = registry.apps(args.device).get(args.bundle_id)
    name = f"{entry['name']} ({args.bundle_id})" if entry else args.bundle_id
    if not args.yes:
        if not sys.stdin.isatty():
            sys.exit(f"Not removed: add --yes to remove {name} without asking.")
        answer = input(f"Remove {name} and its data from {args.device}'s iPhone? This can't be undone. [y/N] ")
        if answer.strip().lower() not in ("y", "yes"):
            sys.exit("Not removed")
    async with connect(args, args.device) as dev:
        async with InstallationProxyService(lockdown=dev) as proxy:
            await proxy.uninstall(args.bundle_id)
    registry.forget(args.device, args.bundle_id)
    print(f"Removed {name}")


def units(time, credential):
    script = Path(__file__).resolve()
    service = f"""[Unit]
Description=marsign: re-sign iPhone apps
Wants=network-online.target
After=network-online.target

[Service]
Type=oneshot
User={getpass.getuser()}
WorkingDirectory={script.parent}
Environment=MARSIGN_DATA={data_dir()}
EnvironmentFile=-{data_dir() / "env"}
ExecStart={sys.executable} {script} refresh
"""
    if credential:
        service += f"LoadCredentialEncrypted={account.CREDENTIAL_NAME}\n"
    timer = f"""[Unit]
Description=marsign: daily re-sign check

[Timer]
OnCalendar=*-*-* {time}:00
Persistent=true

[Install]
WantedBy=timers.target
"""
    return service, timer


def sudo_write(path, text):
    subprocess.run(["sudo", "tee", str(path)], input=text.encode(), stdout=subprocess.DEVNULL, check=True)


async def cmd_schedule(args):
    if not shutil.which("systemctl"):
        sys.exit("Scheduling needs systemd.")
    credential = subprocess.run(["sudo", "test", "-f", str(CREDSTORE / account.CREDENTIAL_NAME)]).returncode == 0
    if not credential:
        print("No saved password yet (marsign.py save-password); refreshes work until Apple asks to sign in again.")
    service, timer = units(args.time, credential)
    sudo_write(UNIT_DIR / f"{SERVICE}.service", service)
    sudo_write(UNIT_DIR / f"{SERVICE}.timer", timer)
    subprocess.run(["sudo", "systemctl", "daemon-reload"], check=True)
    subprocess.run(["sudo", "systemctl", "enable", "--now", f"{SERVICE}.timer"], check=True)
    print(f"Scheduled daily at {args.time}; apps are re-signed when 3 days or less remain.")
    print(f"Log: journalctl -u {SERVICE}")


async def cmd_unschedule(args):
    subprocess.run(["sudo", "systemctl", "disable", "--now", f"{SERVICE}.timer"], check=True)
    subprocess.run(["sudo", "rm", "-f", str(UNIT_DIR / f"{SERVICE}.service"), str(UNIT_DIR / f"{SERVICE}.timer")],
                   check=True)
    subprocess.run(["sudo", "systemctl", "daemon-reload"], check=True)
    print("Removed the daily check; apps are no longer re-signed on their own.")


async def cmd_notify_test(args):
    if not notify.webhook():
        sys.exit("MARSIGN_HA_WEBHOOK is not set. Run it as MARSIGN_HA_WEBHOOK=<webhook url> marsign.py notify-test;"
                 f" the timer reads it from {data_dir() / 'env'}.")
    sent = notify.send("Marsign: test", "Notifications from Marsign work.")
    print("Sent" if sent else "Not sent: Home Assistant didn't accept it (see the error above)")


def build_parser():
    """Commands in the README's order: the everyday ones first, manual signing and setup last."""
    parser = argparse.ArgumentParser(
        prog="marsign.py", description="Sign, install and re-sign your own iPhone apps from Linux.")
    parser.add_argument("--udid", help="target a specific device")
    sub = parser.add_subparsers(dest="command", required=True, metavar="command")

    def signing_args(p):
        p.add_argument("--p12", help="use this certificate instead of your Apple ID")
        p.add_argument("--profile", help="use this provisioning profile instead of your Apple ID")
        p.add_argument("--password", default="", help="password for --p12")

    def device_arg(p, every=False):
        p.add_argument("--device", default=None if every else registry.DEFAULT_DEVICE, metavar="NAME",
                       help="iPhone by name (default: every device)" if every else
                       f"iPhone by name, e.g. giuliana (default: {registry.DEFAULT_DEVICE})")

    login = sub.add_parser("login", help="sign in with your Apple ID")
    login.add_argument("email", nargs="?", help="Apple ID email (default: the last one signed in, else asked)")
    login.add_argument("--no-save", action="store_true", help="don't save the password in the keyring")
    install = sub.add_parser("install", help="sign with your Apple ID and install an .ipa")
    install.add_argument("ipa", help=".ipa file to install")
    install.add_argument("--unsigned-ok", action="store_true", help="install the .ipa as-is")
    signing_args(install)
    device_arg(install)
    device_arg(sub.add_parser("status", help="show apps installed through Marsign and days left"), every=True)
    refresh_cmd = sub.add_parser("refresh", help="re-sign and reinstall apps close to expiring")
    device_arg(refresh_cmd, every=True)
    refresh_cmd.add_argument("--days", type=float, default=3, help="refresh apps with this many days left or fewer")
    refresh_cmd.add_argument("--force", action="store_true", help="refresh every app now")

    device_arg(sub.add_parser("pair-wifi", help="create the Wi-Fi pairing record (once, over USB)"))
    pairing = sub.add_parser("import-pairing", help="use a Wi-Fi pairing record made on another machine")
    pairing.add_argument("record", help="remote_<udid>.plist made by pair-wifi")
    pairing.add_argument("--host", help="hostname of the machine that ran pair-wifi")
    device_arg(pairing)
    sub.add_parser("save-password", help="save the Apple ID password for the daily check")
    schedule = sub.add_parser("schedule", help="re-sign every day with a systemd timer (the daily check)")
    schedule.add_argument("--time", default="03:00", help="daily check time, HH:MM")
    sub.add_parser("unschedule", help="remove the daily check")
    sub.add_parser("notify-test", help="send a test notification to Home Assistant")

    sub.add_parser("devices", help="show iPhones over USB, or over Wi-Fi when unplugged")
    device_arg(sub.add_parser("apps", help="list installed user apps"))
    uninstall = sub.add_parser("uninstall", help="remove an app from the iPhone")
    uninstall.add_argument("bundle_id", help="bundle ID, as shown by status or apps")
    uninstall.add_argument("--yes", action="store_true", help="don't ask before removing")
    device_arg(uninstall)
    sub.add_parser("logout", help="forget the saved Apple session")

    profile = sub.add_parser("profile", help="show what a provisioning profile allows")
    profile.add_argument("profile", help=".mobileprovision file")
    sign = sub.add_parser("sign", help="sign an .ipa with a given certificate and profile")
    sign.add_argument("ipa", help=".ipa file to sign")
    sign.add_argument("-o", "--output", help="where to write the signed .ipa (default: <name>-signed.ipa)")
    signing_args(sign)
    sub.add_parser("setup", help="download zsign")
    return parser


def main():
    args = build_parser().parse_args()
    handlers = {
        "devices": cmd_devices, "apps": cmd_apps, "login": cmd_login, "logout": cmd_logout,
        "save-password": cmd_save_password, "setup": cmd_setup, "profile": cmd_profile, "sign": cmd_sign,
        "install": cmd_install, "pair-wifi": cmd_pair_wifi, "import-pairing": cmd_import_pairing,
        "status": cmd_status, "refresh": cmd_refresh, "uninstall": cmd_uninstall,
        "schedule": cmd_schedule, "unschedule": cmd_unschedule, "notify-test": cmd_notify_test,
    }
    try:
        asyncio.run(handlers[args.command](args))
    except (device.DeviceNotFound, AppleError) as e:
        sys.exit(f"\n{e}")
    except (KeyboardInterrupt, EOFError):
        print("\nCancelled", file=sys.stderr)
        sys.exit(130)
    except FileNotFoundError as e:
        sys.exit(f"\nFile not found: {e.filename}")
    except (ValueError, RuntimeError) as e:
        sys.exit(f"\n{e}")
    except Exception as e:
        sys.exit(f"\nError: {type(e).__name__}: {e}")


if __name__ == "__main__":
    main()
