# SPDX-License-Identifier: GPL-3.0-only
"""Music from the server to the iPod's DAC: chosen with the clickwheel,
fetched and decoded on the virtual Raspberry Pi, sent as USB packets by
Linux's own driver, and judged by the samples the iPod would play."""

import time

import numpy as np
import pytest
import servers
from conftest import HOST, journal, vm
from ipod_sim import CENTER, NEXT, PLAY, PREVIOUS

PLAYER_COVERS = 2 * (128 * 128 * 2 + 32)  # bytes that stay with Apple's Now Playing


def heard(ipod, seconds):
    """The last `seconds` of the DAC as (left, right), and the rate."""
    with ipod.lock:
        blocks = list(ipod.heard)[-int(seconds * ipod.rate / 1024) or 1:]
        rate = ipod.rate
    pcm = np.frombuffer(b"".join(blocks), np.int16).reshape(-1, 2) if blocks else np.zeros((1, 2))
    return pcm[:, 0].astype(float), pcm[:, 1].astype(float), rate


def pitch(samples, rate):
    window = samples * np.hanning(len(samples))
    spectrum = np.abs(np.fft.rfft(window, 1 << 16))
    return np.argmax(spectrum) * rate / (1 << 16)


def expected(song):
    _, album, track = song.split("-")
    return 220 * 2 ** ((int(album) * 4 + int(track)) % 24 / 12)


def wait_for_song(ipod, song, timeout=30):
    """Until the DAC gets the song's own tone; returns the seconds it took."""
    start = time.monotonic()

    def right():
        time.sleep(0.1)  # a transform costs an emulated processor dearly
        left, _, rate = heard(ipod, 0.15)
        return len(left) > 4000 and abs(left).max() > 1000 and abs(pitch(left, rate) - expected(song)) < 3

    try:
        ipod.wait(right, timeout, f"the tone of {song}")
    except AssertionError:
        diagnose(ipod)
        raise
    return time.monotonic() - start


def diagnose(ipod):
    left, _, rate = heard(ipod, 0.15)
    print("DAC peak", abs(left).max(), "pitch", pitch(left, rate), "sounding", ipod.lib.sim_sounding())
    ipod.picture().save("/tmp/failed.png")
    print(vm("""export XDG_RUNTIME_DIR=/run/user/$(id -u ipodlink)
runuser -u ipodlink -- env XDG_RUNTIME_DIR=$XDG_RUNTIME_DIR wpctl status | grep -A12 Sinks
head -2 /proc/asound/iPod/pcm0p/sub0/status; cat /proc/loadavg
python3 - <<'X'
import glob, json, socket
for path in glob.glob("/run/user/*/ipodlink/mpv-*.sock"):
    s = socket.socket(socket.AF_UNIX); s.connect(path); f = s.makefile("rw")
    for name in ("pause", "time-pos", "duration", "path", "playlist-pos", "playlist-count", "paused-for-cache",
                 "core-idle", "audio-params", "audio-out-params", "current-ao", "idle-active", "demuxer-cache-duration"):
        f.write(json.dumps({"command": ["get_property", name], "request_id": 1}) + "\\n"); f.flush()
        while "request_id" not in (answer := json.loads(f.readline())): pass
        print(name, answer.get("data", answer.get("error")))
X""", check=False), journal(15))


@pytest.fixture(scope="module")
def album(bench, music):
    """Adds the server on the iPod itself and opens an album."""
    ipod = bench.ipod
    ipod.open_entry("Mornye")
    ipod.wait_screen("covers")
    ipod.choose("Add Server")
    ipod.choose("Subsonic")
    ipod.choose("Address")
    ipod.clear()
    ipod.type(f"{HOST}:{music.port}")
    ipod.accept()
    ipod.choose("User Name")
    ipod.type(servers.USER)
    ipod.accept()
    ipod.choose("Password")
    ipod.type(servers.PASSWORD)
    ipod.accept()
    ipod.choose("Connect")
    ipod.wait(lambda: ipod.screen == "menu" and len(ipod.rows()) == 9, 30, "the library")
    return bench


def open_album(ipod, name):
    ipod.home()
    ipod.open_library()
    ipod.choose("Albums")
    ipod.choose(name, 30)
    ipod.wait(lambda: ipod.title == name and len(ipod.rows()) == 4, 20, name)


def test_a_song_plays_through_the_ipods_dac(album, music, record_property):
    ipod = album.ipod
    open_album(ipod, "Album 0003")
    ipod.heard.clear()
    album.usb.captured.clear()
    ipod.choose("Song 1 of 0003")
    ipod.wait_screen("now")
    seconds = wait_for_song(ipod, "so-3-0")
    print(f"first start, players asleep: {seconds:.2f} s")
    time.sleep(3)
    left, right, rate = heard(ipod, 2.5)
    assert rate == 44100
    assert abs(pitch(left, rate) - expected("so-3-0")) < 1
    assert abs(pitch(right, rate) - 1.5 * expected("so-3-0")) < 1.5, "left and right are where they belong"
    assert abs(left).max() == pytest.approx(0.4 * 32767, rel=0.03), "full scale: nothing turned it down"


def test_the_samples_are_the_files_own(album, music):
    """What arrives at the iPod is the FLAC's audio, bit for bit: no
    resampling, no volume, no dither on the way."""
    import io

    import soundfile

    file, rate = soundfile.read(io.BytesIO(music.audio["so-3-0"]), dtype="int16")
    sent = np.frombuffer(b"".join(list(album.usb.captured)), np.int16).reshape(-1, 2)
    assert rate == 44100
    longest = 0
    for start in range(rate, 5 * rate, rate):
        piece = file[start : start + 64]
        for at in np.flatnonzero((sent[:-64, 0] == piece[0, 0]) & (sent[:-64, 1] == piece[0, 1])):
            if not np.array_equal(sent[at : at + 64], piece):
                continue
            room = min(len(sent) - at, len(file) - start)
            same = (sent[at : at + room] == file[start : start + room]).all(axis=1)
            longest = max(longest, room if same.all() else int(np.argmin(same)))
    print(f"identical for {longest} frames, {longest / rate:.1f} s, in one piece")
    assert longest > rate


def test_now_playing_shows_it(album):
    ipod = album.ipod
    open_album(ipod, "Album 0002")
    ipod.choose("Song 1 of 0002")
    chosen, transfers = time.monotonic(), album.usb.stats["control"]
    wait_for_song(ipod, "so-2-0")
    ipod.home()
    ipod.open_now_playing()
    assert ipod.now[:4] == ("Song 1 of 0002", "Copper Lake", "Album 0002", "1 of 4")
    before = ipod.now.position
    time.sleep(2)
    assert ipod.now.position - before == pytest.approx(2000, abs=400)
    ipod.wait(lambda: ipod.cover(), 60, "its cover")  # USB/IP is slow for messages
    print(f"the cover {time.monotonic() - chosen:.1f} s after the song was chosen, "
          f"{album.usb.stats['control'] - transfers} control transfers")


def test_next_previous_and_pause(album, music):
    ipod = album.ipod
    open_album(ipod, "Album 0004")
    ipod.choose("Song 1 of 0004")
    print(f"start: {wait_for_song(ipod, 'so-4-0'):.2f} s")
    for song in ("so-4-1", "so-4-2"):
        ipod.key(NEXT)
        print(f"next: {wait_for_song(ipod, song):.2f} s")
    time.sleep(4)
    ipod.key(PREVIOUS)  # past three seconds it starts the song again
    time.sleep(1)
    ipod.key(PREVIOUS)
    print(f"previous: {wait_for_song(ipod, 'so-4-1'):.2f} s")
    ipod.key(PLAY)
    ipod.wait(lambda: abs(heard(ipod, 0.1)[0]).max() == 0 or not ipod.heard, 10, "silence")
    start = time.monotonic()
    ipod.key(PLAY)
    wait_for_song(ipod, "so-4-1")
    print(f"resume: {time.monotonic() - start:.2f} s")


def test_a_48_khz_song_keeps_its_rate(album):
    ipod = album.ipod
    open_album(ipod, "Album 0004")
    ipod.choose("Song 4 of 0004")
    wait_for_song(ipod, "so-4-3")
    time.sleep(1.5)
    assert ipod.rate == 48000
    assert "48000" in vm("grep -h rate: /proc/asound/iPod/pcm0p/sub0/hw_params")


def test_seek_with_the_wheel(album, music):
    ipod = album.ipod
    open_album(ipod, "Album 0005")
    ipod.choose("Song 1 of 0005")
    wait_for_song(ipod, "so-5-0")
    ipod.key(CENTER)
    ipod.wheel(36)  # of sixty steps: 12 seconds on
    ipod.key(CENTER)
    # 20 s of song: from about 12 s on, the next one comes within 9 s.
    took = wait_for_song(ipod, "so-5-1", 18)
    assert 4 < took < 14, 'the wheel moved the song on'


def test_two_songs_join_without_a_gap(album):
    """The tail of so-5-1 and the head of so-5-2 are 20 ms fades; more than a
    tenth of a second of silence between them is a gap."""
    ipod = album.ipod
    ipod.open_now_playing()
    ipod.key(CENTER)
    ipod.wheel(36)
    ipod.key(CENTER)
    wait_for_song(ipod, "so-5-2", 20)
    left, _, rate = heard(ipod, 4)
    quiet = np.convolve(np.abs(left) < 100, np.ones(int(rate * 0.01)), "valid") >= rate * 0.0099
    longest = run = 0
    for value in quiet:
        run = run + 1 if value else 0
        longest = max(longest, run)
    print(f"longest silence at the join: {longest / rate * 1000 + 10:.0f} ms")
    assert longest / rate < 0.1


def test_the_connection_breaks_during_a_song(album, music):
    ipod = album.ipod
    open_album(ipod, "Album 0009")
    music.audio.pop("so-9-0", None)
    music.cut["so-9-0"] = 200_000
    ipod.choose("Song 1 of 0009")
    wait_for_song(ipod, "so-9-0")
    end = time.monotonic() + 14
    while time.monotonic() < end:
        left, _, rate = heard(ipod, 0.2)
        assert abs(pitch(left, rate) - expected("so-9-0")) < 12, "no hole in the music"
        time.sleep(0.4)
    assert [s for s in music.streams if s[0] == "so-9-0" and s[1] > 0], "it carried on from where it broke"


def test_the_ipods_own_music_takes_over(album):
    ipod = album.ipod
    assert ipod.lib.sim_sounding()
    with ipod.lock:
        import ctypes

        ctypes.c_int.in_dll(ipod.lib, "simulated_player_playing").value = 1
    ipod.wait(lambda: not ipod.lib.sim_sounding(), 3, "the output given back")
    assert not ipod.lib.sim_now_ours(), "Now Playing has the iPod's own song"
    with ipod.lock:
        ctypes.c_int.in_dll(ipod.lib, "simulated_player_playing").value = 0


def test_the_history_reaches_the_server(music):
    assert ("so-3-0", "false") in music.scrobbles
    assert any(s[1] == "true" for s in music.scrobbles)


def test_the_cable_during_a_song(album, music):
    ipod = album.ipod
    open_album(ipod, "Album 0011")
    ipod.choose("Song 1 of 0011")
    wait_for_song(ipod, "so-11-0")
    ipod.home()
    album.unplug()
    ipod.wait(lambda: ipod.lib.sim_held() <= PLAYER_COVERS, 5, "all other memory back")
    album.plug()
    open_album(ipod, "Album 0011")
    ipod.choose("Song 2 of 0011")
    try:
        wait_for_song(ipod, "so-11-1")
    except AssertionError:
        print(vm("runuser -u ipodlink -- env XDG_RUNTIME_DIR=/run/user/$(id -u ipodlink) wpctl status; "
                 "cat /proc/asound/iPod/pcm0p/sub0/status; ps -eo args | grep mpv", check=False), journal())
        raise
