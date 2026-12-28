# SPDX-License-Identifier: GPL-3.0-only
"""A Windows share, served by Samba on the virtual Raspberry Pi."""

import time

import pytest
import servers
from conftest import HOST, vm
from ipod_sim import LOOKS
from test_music import heard, pitch

SHARE = "/srv/ipodlink-test"


@pytest.fixture(scope="module")
def share(bench):
    if "smbd" not in vm("command -v smbd || true"):
        pytest.skip("samba is not installed")
    vm(f"""mkdir -p '{SHARE}/Live opnames'
cat > /tmp/smb.conf <<'EOF'
[global]
map to guest = never
log file = /tmp/smbd.log
[muziek]
path = {SHARE}
read only = yes
EOF
id muziekvriend > /dev/null 2>&1 || useradd -M -s /usr/sbin/nologin muziekvriend
printf 'geheim 12\\ngeheim 12\\n' | smbpasswd -c /tmp/smb.conf -s -a muziekvriend
systemctl stop smbd 2> /dev/null || true
smbd -D -s /tmp/smb.conf""")
    for name, frequency in (("Live opnames/01 - Opening #1.flac", 330), ("Losse track.flac", 440)):
        with open(f"{SHARE}/{name}", "wb") as out:
            out.write(servers.tone(frequency, 25))
    with open(f"{SHARE}/Live opnames/cover.jpg", "wb") as out:
        out.write(servers.cover(3))
    vm(f"chmod -R a+rX {SHARE}")
    yield bench
    vm(f"pkill smbd; rm -rf {SHARE} /tmp/smb.conf; userdel muziekvriend", check=False)


def fill(ipod, password):
    ipod.open_entry("Mornye")
    ipod.wait_screen("covers")
    ipod.choose("Add Server")
    ipod.choose("Windows Share")
    ipod.choose("Address")
    ipod.wait_screen("typing")
    assert ipod.typed == "smb://"
    ipod.type(f"{HOST}/muziek")
    ipod.accept()
    ipod.choose("User Name")
    ipod.type("muziekvriend")
    ipod.accept()
    ipod.choose("Password")
    ipod.type(password)
    ipod.accept()
    ipod.choose("Connect")


def test_a_wrong_password(share):
    ipod = share.ipod
    fill(ipod, "nope")
    ipod.wait_screen("alert", 40)
    print(ipod.message)
    assert ipod.message[0] == "Wrong Password"
    ipod.home()


def test_folders_and_a_song(share):
    ipod = share.ipod
    fill(ipod, "geheim 12")
    ipod.wait(lambda: ipod.screen in LOOKS and [r[0] for r in ipod.rows()] == ["Live opnames", "Losse track"],
              40, "the folder")
    ipod.choose("Live opnames")
    ipod.choose("Opening #1")
    ipod.wait_screen("now")

    def sounds():
        time.sleep(0.1)
        left, _, rate = heard(ipod, 0.15)
        return len(left) > 4000 and abs(left).max() > 1000 and abs(pitch(left, rate) - 330) < 3

    start = time.monotonic()
    ipod.wait(sounds, 30, "the song")
    print(f"start: {time.monotonic() - start:.2f} s")
    ipod.home()
