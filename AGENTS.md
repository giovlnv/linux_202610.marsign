# marsign

signs, installs and weekly re-signs Mars's own iphone apps from linux. python, command line only. `README.md` covers setup, commands and how it runs day to day. this repo is public.

## layout
- `marsign.py`: the commands
- `signer.py`: signing with zsign; `device.py`: the iphone over usb or wi-fi; `registry.py`: installed apps and expiry dates; `notify.py`: home assistant
- `apple/`: sign-in (`account.py`), device identity (`anisette.py`), certificates and profiles (`portal.py`)

## checks
    python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
    .venv/bin/python -m unittest discover -s tests -t .

no workflow runs these on a PR: run them yourself.

## rules
- never run `marsign.py` against the real apple account or a real iphone while developing: a fresh login can revoke the certificate that the installed apps are signed with. test with stubs, like `tests/` does
- never commit, print or log a password, session token, signing key, certificate, pairing record, device id, apple id, webhook address or `.ipa`. examples use placeholders like `<udid>`
- only older marsign certificates may be revoked, never altstore's or xcode's
- lean code, few comments. commit subjects in lowercase, with the area first: `refresh: …`
- code taken from another project goes in `THIRD_PARTY_NOTICES.md`
- a changed command or message updates the README in the same PR
