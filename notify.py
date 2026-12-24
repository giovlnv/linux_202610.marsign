import os

import requests

from registry import until


def webhook():
    return os.environ.get("MARSIGN_HA_WEBHOOK", "").strip()


URGENT_DAYS = 2


def message(resigned=(), failed=(), unreachable=(), days_left=None, device=None):
    """device names the phone once there is more than one; None keeps the one-phone wording."""
    phone = f"{device}'s iPhone" if device else "the iPhone"
    flag = f" --device {device}" if device else ""
    lines = []
    urgent = unreachable and days_left is not None and days_left <= URGENT_DAYS
    if unreachable:
        apps = ", ".join(f"{name} ({state})" for name, state in unreachable)
        lines.append(f"Couldn't reach {phone} to re-sign {apps}. Keep it on the home Wi-Fi; the next daily check tries again.")
    if urgent:
        lines.append(f"Away from home: plug {phone} into the marsbook over USB and run marsign.py refresh{flag} there. "
                     "ares can't re-sign over Tailscale (the iPhone only offers re-signing on Wi-Fi).")
    lines.extend(failed)
    if failed:
        lines.append(f"Run marsign.py refresh{flag} on ares to see the details and try again.")
    if resigned:
        apps = ", ".join(f"{name} (until {until(expires)})" for name, expires in resigned)
        lines.append(f"Re-signed {apps}" + (f" on {phone}." if device else "."))
    if not lines:
        return None
    if urgent:
        title = "apps stop opening soon"
    elif unreachable:
        title = "iPhone not reachable"
    elif failed:
        title = "re-sign failed"
    else:
        title = "apps re-signed"
    return f"Marsign{f' ({device})' if device else ''}: {title}", "\n".join(lines)


def send(title, body):
    url = webhook()
    if not url:
        return False
    try:
        requests.post(url, json={"title": title, "message": body}, timeout=15).raise_for_status()
        return True
    except requests.RequestException as e:
        print(f"Home Assistant notification failed: {e}")
        return False


def report(**results):
    content = message(**results)
    if content:
        send(*content)
