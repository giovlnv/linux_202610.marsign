# Marsign

Personal installer and weekly re-signer for my own iPhone apps (Familiar, Athena), run on Linux.
It signs for two iPhones by name: `mars` and `giuliana`.
Day to day it runs on ares: a systemd timer re-signs the apps over Wi-Fi and Home Assistant sends the result.

## Setup

    sudo apt install -y usbmuxd python3-venv git
    git clone https://github.com/giovlnv/linux_202610.marsign && cd linux_202610.marsign
    python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
    .venv/bin/python marsign.py setup

## Commands

Run as `.venv/bin/python marsign.py <command>`. Settings in the data folder's `env` file
(`MARSIGN_ANISETTE`, `MARSIGN_HA_WEBHOOK`) are read by every command, like the timer; variables set in the
shell win. `--device NAME` picks the iPhone for install, apps,
uninstall, pair-wifi and import-pairing (default `mars`), and limits status and refresh to one
iPhone (default: all of them).

    login                    sign in with your Apple ID (asks only the password after the first time;
                             password kept in the keyring, when there is one, unless --no-save)
    install app.ipa          sign with your Apple ID, install, and remember it for refresh
    status                   apps installed through Marsign, until when, and days left
    refresh [--force]        re-sign apps with 3 days or less left, on every iPhone
    pair-wifi                create the Wi-Fi pairing record (once, iPhone on USB)
    import-pairing FILE --host NAME   use a Wi-Fi pairing record made on machine NAME
    save-password            save the Apple ID password for the daily check (systemd-creds)
    schedule [--time 03:00]  daily check with a systemd timer
    unschedule               remove the daily check
    notify-test              send a test notification to Home Assistant
    devices                  iPhones over USB, or over Wi-Fi when nothing is plugged in
    apps                     installed user apps
    uninstall BUNDLE_ID      remove an app from the iPhone (asks first; --yes skips the question)
    logout                   forget the saved Apple session

Manual signing, without an Apple ID:

    profile dev.mobileprovision
    sign app.ipa --p12 cert.p12 --password PW --profile dev.mobileprovision
    install app.ipa --p12 cert.p12 --password PW --profile dev.mobileprovision

## Wi-Fi

iOS 17 and later cut off the old Wi-Fi connection as soon as a service starts, so Marsign uses the
same RemotePairing tunnel as Xcode. `pair-wifi` creates its record once over USB, with no prompt on
the iPhone; it is saved as `~/.local/share/pymobiledevice3/remote_<udid>.plist`. After that every
command finds the iPhone on the local network by itself. A plugged-in iPhone is always used over USB.

The iPhone only accepts the record from the hostname that paired it, so Marsign saves that name with
the device in `devices.json` and sends it when connecting. `import-pairing --host` sets it on
another machine.

The record gives full access to the iPhone: keep it private and never commit it.

## Devices

`devices.json` in the data folder lists each iPhone by name: its UDID, pairing host and the apps
installed on it. Each device keeps its own copy of the .ipa (`ipas/<device>/`), so the two phones can
run different builds of the same app. A phone belongs to one name only, and a command for `mars` refuses
to run on any other phone.

Data from before devices existed (`apps.json`, `pairing-host`, one `remote_<udid>.plist`) becomes the
device `mars` on the first run. The old files are kept as `apps.json.pre-devices` and
`pairing-host.pre-devices`. To go back to an older Marsign, rename them back.

`refresh` goes through every device. If an iPhone can't be reached, that iPhone gets its own report
and its own Home Assistant notification, which names it. The other iPhones still re-sign.

### Adding Giuliana's iPhone

Every phone is signed with Mars's free Apple ID, so:

- The account can register at most 10 app IDs a week. The same app on both phones shares one app ID,
  so Familiar on Giuliana's phone uses no new one.
- Each phone can have at most 3 apps signed with this account. That limit is per phone.
- Giuliana's iPhone needs Developer Mode (Settings > Privacy & Security > Developer Mode, then restart).
  If the switch isn't there yet, it shows up after the first install attempt. Turn it on, restart and
  install again.
- The first pairing has to be over USB. After that, re-signing happens over the home Wi-Fi.
- The pairing record `remote_<udid>.plist` gives full access to Giuliana's iPhone. Keep it private,
  delete stray copies, and never commit it.

Steps on ares (as `mars`, `export MARSIGN_DATA=/srv/config/marsign`):

1. Plug in Giuliana's iPhone, unlock it and tap Trust. Run `marsign.py devices`.
2. `marsign.py pair-wifi --device giuliana` creates the record and remembers the phone as `giuliana`.
3. `marsign.py install Familiar.ipa --device giuliana`. On the phone, trust the developer under
   Settings > General > VPN & Device Management.
4. Unplug it. `marsign.py apps --device giuliana` should reach it over Wi-Fi.

On the marsbook instead: run steps 1 and 2 there. Copy `remote_<udid>.plist` to ares and run
`marsign.py import-pairing remote_<udid>.plist --device giuliana --host <marsbook hostname>`, then delete
the copy. Do steps 3 and 4 on ares.

## Away from home

ares can't re-sign over Tailscale. Checked 2026-12-10 with the iPhone on mobile data and Tailscale on:
its Tailscale address answers only on Tailscale's own ports, and no RemotePairing service. iOS offers
RemotePairing on Wi-Fi only, so knowing the port wouldn't help.

The daily check starts trying 3 days before a signature runs out. While the iPhone can't be reached,
the notification says so. With 2 days or less left it becomes "apps stop opening soon" and gives the
way out: plug the iPhone into the marsbook over USB and run `marsign.py refresh` there. Add
`--device NAME` when it is Giuliana's iPhone. For that, the
marsbook needs a copy of ares's data folder (`/srv/config/marsign`, same certificate and Apple
session). Never a fresh login: that would revoke the certificate the apps are signed with. Copy the
folder back to ares afterwards, so `devices.json` has the new expiry dates.

## ares

Everything below runs on ares as `mars`, after the setup above.

1. Copy the data from the machine that already signs (`~/.local/share/Marsign` and the
   `remote_<udid>.plist` record), so the same certificate and Apple session are reused. Starting fresh
   instead would revoke the certificate the installed apps are signed with.

        sudo install -d -o mars -g mars /srv/config/marsign
        rsync -a ~/.local/share/Marsign/ ~/.local/share/pymobiledevice3/remote_*.plist mars@ares:/srv/config/marsign/

2. On ares:

        export MARSIGN_DATA=/srv/config/marsign
        .venv/bin/python marsign.py import-pairing /srv/config/marsign/remote_<udid>.plist --host <pairing machine>   # --device NAME for another iPhone
        rm /srv/config/marsign/remote_<udid>.plist
        .venv/bin/python marsign.py save-password
        echo 'MARSIGN_HA_WEBHOOK=http://localhost:8123/api/webhook/<webhook_id>' > /srv/config/marsign/env
        chmod 600 /srv/config/marsign/env
        .venv/bin/python marsign.py devices
        .venv/bin/python marsign.py schedule
        sudo systemctl start marsign-refresh.service    # first run; add --force by hand to test a re-sign

3. Logs: `journalctl -u marsign-refresh`.

Discovery uses mDNS: if ufw is on, allow it with `sudo ufw allow 5353/udp`.

## Home Assistant

Marsign posts `{"title", "message"}` to the webhook after each refresh: apps re-signed, a re-sign
failed, or the iPhone was not reachable while apps were due. With more than one iPhone there is one
notification per iPhone, and its title names it, e.g. `Marsign (giuliana): iPhone not reachable`. An automation passes it to the phone:

    alias: marsign notifications
    triggers:
      - trigger: webhook
        webhook_id: <webhook_id>
        allowed_methods: [POST]
        local_only: true
    actions:
      - action: notify.mobile_app_<iphone>
        data:
          title: "{{ trigger.json.title }}"
          message: "{{ trigger.json.message }}"

## Where things are kept

`~/.local/share/Marsign`, or `MARSIGN_DATA` when set: the Apple session token, this machine's device
identity, the signing key and certificate, provisioning profiles, a copy of each installed .ipa and
the device and app list (`devices.json`). The password lives in the keyring (desktop) or in
`/etc/credstore.encrypted/marsign-apple` (ares), which only the timer's service can decrypt.

Apple rejects locally generated device identity data now, so Marsign gets it from an anisette v3 server:
`mac-ani.jkcoxson.com` by default, the same as iloader. Alternatives are `new.ani.sidestore.io` and
`ani3.stikstore.app`; set `MARSIGN_ANISETTE` to use one.
The server sees this machine's device identifier, never the Apple ID, password or codes.

The certificate is registered under the machine name "Marsign", so it lives alongside AltStore's
or Xcode's instead of replacing them. Only older Marsign certificates are ever revoked.

## Tests

    .venv/bin/python -m unittest discover -s tests -t .

## Credits

The Apple sign-in and developer-portal flow follows [iPASide](https://github.com/pwnapplehat/iPASide)
(MIT). Signing uses [zsign](https://github.com/zhlynn/zsign); device access and the Wi-Fi tunnel use
[pymobiledevice3](https://github.com/doronz88/pymobiledevice3); the anisette v3 protocol follows
[isideload](https://github.com/nab138/isideload), iloader's library.
