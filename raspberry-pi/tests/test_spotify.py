# SPDX-License-Identifier: GPL-3.0-only
"""The Spotify app against stand-ins for Spotify's Web API, its accounts
service and Soloist, written from their documentation. Nothing here has met
Spotify itself: that takes a listener's own account and keys."""

import shutil
import socket
import sys
import tarfile
import time
from pathlib import Path

import aiohttp
import pytest
import servers
from conftest import Pair
from ipodlink.model import Problem
from ipod_sim import CENTER, NEXT, PLAY
from test_together import ipods_song

HERE = __file__.rsplit("/", 1)[0]
CLIENT = "0123456789abcdef0123456789abcdef"


class RemoteSoloist:
    """How the pretended Spotify reaches the pretended Soloist."""

    def __init__(self, folder):
        self.folder = folder

    async def ask(self, method, path, body=None):
        port = (self.folder / "ws.port").read_text()
        async with aiohttp.ClientSession() as http:
            async with http.request(method, f"http://127.0.0.1:{port}/{path}", json=body) as answer:
                return await answer.json() if method == "GET" else None

    async def begin(self, body):
        await self.ask("POST", "begin", body)


class Stage:
    def __init__(self, pair, spotify, folder):
        self.pair, self.spotify, self.soloist = pair, spotify, RemoteSoloist(folder)
        self.web = pair.hub.spotify.web

    async def _phone(self, method, url, form=None):
        async with aiohttp.ClientSession() as http:
            async with http.request(method, url, data=form, ssl=False) as answer:
                return answer.status, await answer.text()

    def phone(self, method, url, form=None):
        """What the listener's phone does with the page."""
        return self.pair.call(self._phone(method, url, form))

    def page(self):
        signin = self.pair.hub.signin
        return f"https://{signin.host}:{signin.port}/{signin.path}"

    def wait_code(self):
        self.pair.ipod.wait_screen("code")
        self.pair.ipod.wait(lambda: self.pair.hub.signin.closing, 10, "the page")

    def sign_in(self):
        self.pair.ipod.open_entry("Spotify")
        self.pair.ipod.choose("Sign In")
        self.wait_code()
        return self.phone("POST", self.page(), {"client": CLIENT})

    def set_up_soloist(self):
        status, text = self.phone("POST", self.page(), {"key": "solo-key-123"})
        assert status == 200 and "Saved" in text, text
        self.pair.ipod.wait(lambda: self.pair.hub.spotify.soloist.socket, 15, "Soloist")
        self.pair.call(self.soloist.ask("POST", "choose"))
        self.pair.ipod.wait(lambda: self.pair.hub.spotify.soloist.logged_in, 5, "the device chosen")


@pytest.fixture
def stage(ipod, tmp_path):
    program = tmp_path / "soloist"
    program.write_text(f"#!/bin/sh\nexec {sys.executable} {HERE}/fake_soloist.py \"$@\"\n")
    program.chmod(0o755)
    with socket.socket() as free:
        free.bind(("", 0))
        port = free.getsockname()[1]
    spotify = servers.SpotifyServer()
    options = {"soloist": str(program)}
    pair = Pair(ipod, tmp_path, spotify_options=options, signin_options={"host": "localhost", "port": port})
    runner, at = pair.call(servers.serve(spotify.app()))
    spotify.url = f"http://127.0.0.1:{at}"
    pair.hub.spotify.web.accounts, pair.hub.spotify.web.api = spotify.url, spotify.url + "/v1"
    pair.connect()
    made = Stage(pair, spotify, tmp_path / "state" / "soloist")
    spotify.soloist = made.soloist
    yield made
    pair.call(runner.cleanup())
    pair.close()
    ipod.home()
    ipod.plug(False)


def test_signing_in_with_the_code_on_the_screen(ipod, stage, tmp_path):
    ipod.open_entry("Spotify")
    ipod.choose("Sign In")
    stage.wait_code()
    cv2 = pytest.importorskip("cv2")
    import numpy as np

    time.sleep(0.5)
    picture = ipod.picture().resize((960, 720), 0)
    read, *_ = cv2.QRCodeDetector().detectAndDecode(np.asarray(picture)[:, :, ::-1].copy())
    assert read == stage.page(), "a phone can read the code"
    status, text = stage.phone("GET", stage.page())
    assert status == 200 and stage.pair.hub.signin.redirect in text
    status, text = stage.phone("POST", stage.page(), {"client": CLIENT})
    assert status == 200 and "You are signed in" in text, text
    ipod.wait(lambda: ipod.screen == "menu" and any(r[0] == "Search" for r in ipod.rows()), 10, "the library")
    saved = (tmp_path / "state" / "settings.json").read_text()
    assert "refresh-1" not in saved, "the token is encrypted"


def test_the_page_turns_strangers_away(stage):
    stage.pair.ipod.open_entry("Spotify")
    stage.pair.ipod.choose("Sign In")
    stage.wait_code()
    base = stage.page().rsplit("/", 1)[0]
    assert stage.phone("GET", f"{base}/guess")[0] == 404
    assert "not a Client ID" in stage.phone("POST", stage.page(), {"client": "short"})[1]
    status, text = stage.phone("GET", f"{base}/callback?code=x&state=forged")
    assert "started somewhere else" in text
    assert not stage.web.signed_in


def test_a_refusal_says_what_spotify_said(stage):
    stage.pair.ipod.open_entry("Spotify")
    stage.pair.ipod.choose("Sign In")
    stage.wait_code()
    base, page = stage.page().rsplit("/", 1)
    for error, reason in (("access_denied", "declined"), ("server_error", "User Management"),
                          ("something_new", "no permission")):
        _, text = stage.phone("GET", f"{base}/callback?error={error}&state=x")
        assert reason in text and f"<code>{error}</code>" in text and f"href='/{page}'" in text
    assert "&lt;b&gt;" in stage.phone("GET", f"{base}/callback?error=%3Cb%3E")[1]


def test_lists_and_search(ipod, stage):
    stage.sign_in()
    ipod.home()
    ipod.open_entry("Spotify")
    ipod.choose("Your Library")
    ipod.choose("Liked Songs")
    ipod.wait(lambda: ipod.title == "Liked Songs" and ipod.count == 120, 10, "120 songs")
    ipod.wheel(119)
    ipod.wait(lambda: ipod.row(119)[0] == "Spotify Song 119", 10, "the last of them")
    ipod.home()
    ipod.open_entry("Spotify")
    ipod.choose("Playlists")
    ipod.wait_screen("covers")
    ipod.choose("Mijn Mix")
    ipod.wait(lambda: ipod.count == 31, 10, "the playlist")
    ipod.home()
    ipod.open_entry("Spotify")
    ipod.choose("Search")
    ipod.type("test")
    rows = ipod.wait(lambda: any(r[0] == "Mix" for r in ipod.rows()) and ipod.rows(), 10, "results")
    names = [r[0] for r in rows[1:]]
    assert names[:5] == ["Test Artist", "Spotify Album 0", "Spotify Album 1", "Spotify Album 2", "Spotify Song 0"]
    assert names[-1] == "Mix", "the order of Apple's Search, and playlists last"
    ipod.choose("Spotify Album 1")
    ipod.wait(lambda: ipod.screen == "titles" and ipod.title == "Spotify Album 1", 10, "the album")


def test_home_artists_and_recently_played(ipod, stage):
    stage.sign_in()
    ipod.home()
    ipod.open_entry("Spotify")
    ipod.choose("Home")
    ipod.wait_screen("names")
    ipod.choose("Top Songs")
    ipod.wait(lambda: ipod.count == 20 and ipod.row(0)[:2] == ("Spotify Song 0", "E  Test Artist"), 10, "the songs")
    ipod.home()
    ipod.open_entry("Spotify")
    ipod.choose("Artists")
    ipod.wait(lambda: ipod.count == 6 and ipod.screen == "names", 10, "the artists")
    ipod.choose("Dorothea")
    ipod.wait(lambda: ipod.count == 4 and ipod.screen == "covers", 10, "her albums")
    ipod.home()
    ipod.open_entry("Spotify")
    ipod.choose("Recently Played")
    ipod.wait(lambda: [r[0] for r in ipod.rows()] == ["Spotify Song 4", "Spotify Song 2", "Spotify Song 9"], 10,
              "each song once")


@pytest.fixture
def song(ipod, stage):
    """Chooses a song of the third album."""
    def choose():
        ipod.home()
        ipod.open_entry("Spotify")
        ipod.choose("Albums")
        ipod.wait_screen("covers")
        ipod.choose("Spotify Album 2")
        ipod.choose("Spotify Song 3")

    return choose


def test_a_song_plays_on_soloist(ipod, stage, song):
    stage.sign_in()
    stage.set_up_soloist()
    ipod.home()
    ipod.open_entry("Spotify")
    assert not any(r[0] == "Play on iPod" for r in ipod.wait(ipod.rows, 10, "the menu"))
    song()
    ipod.wait_screen("now")
    assert ipod.now[:2] == ("Spotify Song 3", "") and ipod.now.place == "4 of 9"
    hub = stage.pair.hub
    ipod.wait(lambda: hub.spotify.track and hub.spotify.track.title == "Soloist plays t3", 10, "the song")
    ipod.wait(lambda: ipod.now.title == "Soloist plays t3" and ipod.now.place == "Spotify Very High", 5, "what Soloist tells")
    assert stage.spotify.plays == [("dev-ipod", {"context_uri": "spotify:album:b2",
                                                "offset": {"uri": "spotify:track:t3"}})]
    ipod.wait(lambda: hub.spotify.state == 2 or hub.spotify.state.name == "PLAYING", 5, "playing")
    time.sleep(0.7)
    ipod.key(PLAY)
    ipod.wait(lambda: hub.spotify.state.name == "PAUSED", 5, "the pause")
    ipod.key(NEXT)
    ipod.wait(lambda: hub.spotify.track.title == "Soloist plays skip_next", 5, "the next song")
    said = stage.pair.call(stage.soloist.ask("GET", "commands"))
    assert [c for c in said if not c.startswith("set_")] == ["activate", "pause", "skip_next"]


def test_up_next_and_a_jump(ipod, stage, song):
    """Spotify has no way to a song further on but over those before it."""
    stage.sign_in()
    stage.set_up_soloist()
    song()
    ipod.wait(lambda: stage.pair.hub.spotify.state.name == "PLAYING", 10, "the song")
    ipod.open_entry("Up Next")
    ipod.wait(lambda: ipod.count == 5 and ipod.row(3)[0] == "Spotify Song 6", 10, "what Spotify has next")
    ipod.choose("Spotify Song 6")
    ipod.wait_screen("now")

    def skipped():
        said = stage.pair.call(stage.soloist.ask("GET", "commands"))
        return said.count("skip_next") == 3

    ipod.wait(skipped, 10, "three songs passed over")


@pytest.mark.skipif(not shutil.which("mpv"), reason="Mornye's player is mpv")
def test_mornye_and_spotify_take_turns(ipod, stage):
    stage.sign_in()
    stage.set_up_soloist()
    music = servers.MusicServer(albums=3)
    hub = stage.pair.hub
    runner, port = stage.pair.call(servers.serve(music.app()))
    library = stage.pair.call(hub.servers.add(0, f"http://127.0.0.1:{port}", servers.USER, servers.PASSWORD))
    assert library
    ipod.home()
    ipod.open_library()
    ipod.choose("Albums")
    ipod.choose("Album 0001")
    ipod.choose("Song 1 of 0001")
    ipod.wait(lambda: hub.player.state.name == "PLAYING", 15, "Mornye playing")
    ipod.home()
    ipod.open_entry("Spotify")
    ipod.choose("Albums")
    ipod.choose("Spotify Album 1")
    ipod.choose("Spotify Song 1")
    ipod.wait(lambda: hub.spotify.state.name == "PLAYING" and hub.player.state.name == "STOPPED",
              10, "Spotify alone")
    ipod.home()
    ipod.open_library()
    ipod.choose("Albums")
    ipod.choose("Album 0002")
    ipod.choose("Song 1 of 0002")
    ipod.wait(lambda: hub.player.state.name == "PLAYING" and hub.spotify.state.name == "PAUSED",
              15, "Mornye alone")
    stage.pair.call(runner.cleanup())


def test_spotify_lets_go_when_the_ipod_plays_its_own(ipod, stage, song):
    """Pausing keeps this iPod the device that Spotify plays on. Another source
    gives it up, and coming back goes on where the song was."""
    stage.sign_in()
    stage.set_up_soloist()
    song()
    hub, soloist = stage.pair.hub, stage.pair.hub.spotify.soloist
    ipod.wait(lambda: hub.spotify.state.name == "PLAYING" and soloist.active, 10, "the song")
    time.sleep(0.7)
    ipod.key(PLAY)
    ipod.wait(lambda: hub.spotify.state.name == "PAUSED", 5, "a pause")
    time.sleep(0.5)
    assert soloist.active, "a pause is no goodbye"
    ipod.key(PLAY)
    ipod.wait(lambda: hub.spotify.state.name == "PLAYING", 5, "the song again")
    ipod.home()
    ipods_song(ipod, 1)
    try:
        ipod.wait(lambda: not soloist.active, 10, "the device for somebody else")
        ipod.wait(lambda: hub.spotify.state.name == "PAUSED", 5, "Spotify's song paused")
        key = hub.spotify.track.key

        async def elsewhere():
            hub.spotify._event({"type": "track_changed", "item": servers.SoloistServer().entity("spotify:track:of-a-phone")})

        stage.pair.call(elsewhere())
        assert hub.spotify.track.key == key, "what a phone plays elsewhere is not this iPod's"
    finally:
        ipods_song(ipod, 0)
    stage.pair.call(hub.spotify.pause(False))
    ipod.wait(lambda: soloist.active and hub.spotify.state.name == "PLAYING", 10, "back again")
    assert hub.spotify.track.key == key


def test_nothing_starts_in_another_room(ipod, stage, song):
    """A song that cannot play here says what is missing."""
    stage.sign_in()
    ipod.home()
    ipod.open_entry("Spotify")
    ipod.wait(lambda: any(r[0] == "Play on iPod" for r in ipod.rows()), 10, "how to play here")
    song()
    ipod.wait_screen("alert", 10)
    assert "Play on iPod" in ipod.message[1], ipod.message
    ipod.key(CENTER)
    ipod.wait(lambda: ipod.screen == "titles", 5, "the album: Now Playing has gone with the song")
    assert not stage.spotify.plays


def test_the_code_waits_until_the_ipod_is_chosen(ipod, stage, song):
    stage.sign_in()
    status, answer = stage.phone("POST", stage.page(), {"key": "solo-key-123"})
    assert status == 200 and "Saved" in answer
    soloist = stage.pair.hub.spotify.soloist
    ipod.wait(lambda: soloist.socket, 15, "Soloist")
    song()
    ipod.wait_screen("alert", 10)
    assert "choose the device iPod" in ipod.message[1], ipod.message
    ipod.key(CENTER)
    ipod.home()
    ipod.open_entry("Spotify")
    ipod.choose("Play on iPod")
    ipod.wait_screen("code")
    stage.pair.call(stage.soloist.ask("POST", "choose"))
    ipod.wait(lambda: ipod.screen == "menu" and any(r[0] == "Play On" for r in ipod.rows()), 10, "the menu, ready")
    song()
    ipod.wait(lambda: stage.pair.hub.spotify.state.name == "PLAYING", 10, "the song, here")


def test_the_choice_survives_a_restart_of_soloist(ipod, stage, song):
    stage.sign_in()
    stage.set_up_soloist()
    hub = stage.pair.hub
    stage.pair.call(hub.spotify.soloist.stop())
    assert not hub.spotify.soloist.logged_in and hub.spotify.soloist.was_chosen
    stage.pair.call(hub.spotify.play(hub.spotify.track_of(stage.spotify.track(3)), "spotify:album:b2"))
    ipod.wait(lambda: hub.spotify.state.name == "PLAYING", 10, "the song, after its start")
    assert stage.spotify.plays[-1][0] == "dev-ipod"


def test_another_device_by_choice_and_back(ipod, stage, song):
    stage.sign_in()
    stage.set_up_soloist()
    stage.spotify.devices.append({"id": "dev-phone", "name": "Ann's phone", "is_active": True})
    hub = stage.pair.hub
    ipod.home()
    ipod.open_entry("Spotify")
    ipod.choose("Play On")
    rows = ipod.wait(lambda: ipod.count == 2 and ipod.rows(), 10, "the devices")
    assert [r[:2] for r in rows] == [("This iPod", "Selected"), ("Ann's phone", "")]
    ipod.choose("Ann's phone")
    ipod.wait(lambda: ipod.row(1)[1] == "Selected", 10, "the choice")
    song()
    ipod.wait(lambda: stage.spotify.plays and stage.spotify.plays[-1][0] == "dev-phone", 10, "the phone")
    ipod.wait(lambda: hub.spotify.elsewhere == "Ann's phone", 10, "where it plays")
    ipod.home()
    ipod.open_entry("Spotify")
    ipod.choose("Play On")
    ipod.wait(lambda: ipod.count == 2, 10, "the devices")
    ipod.choose("This iPod")
    ipod.wait(lambda: stage.spotify.moves == ["dev-ipod"], 10, "the song came along")
    ipod.wait(lambda: ipod.row(0)[1] == "Selected", 10, "here again")
    ipod.wait(lambda: ipod.now.title == "Soloist plays t3" and not hub.spotify.elsewhere, 10, "the iPod plays it")


def test_a_chosen_device_that_went_is_told(ipod, stage, song):
    stage.sign_in()
    stage.pair.hub.spotify.target = "dev-gone", "Kitchen"
    stage.spotify.soloist, stage.spotify.no_device = None, True
    song()
    ipod.wait_screen("alert", 10)
    assert "Kitchen is gone" in ipod.message[1], ipod.message


def test_too_many_requests_wait_their_turn(ipod, stage):
    stage.sign_in()
    stage.spotify.limit = 1
    ipod.home()
    ipod.open_entry("Spotify")
    ipod.choose("Albums")
    ipod.wait(lambda: any(r[0] == "Spotify Album 0" for r in ipod.rows()), 10, "the albums after a wait")


def test_lists_stay_when_spotify_has_had_enough(ipod, stage):
    stage.sign_in()

    def albums():
        ipod.home()
        ipod.open_entry("Spotify")
        ipod.choose("Albums")
        ipod.wait(lambda: any(r[0] == "Spotify Album 0" for r in ipod.rows()), 10, "the albums")

    def asked():
        return sum(path.endswith("me/albums") for _, path in stage.spotify.calls)

    albums()
    once = asked()
    assert once
    albums()
    assert asked() == once, "what was just open is not asked for again"
    kept = stage.pair.hub.spotify.web.kept
    kept.touched()
    stage.spotify.used_up = True
    albums()
    assert asked() > once, "it was asked, and the old answer stood in"
    kept.clear()
    ipod.home()
    ipod.open_entry("Spotify")
    ipod.choose("Albums")
    ipod.wait_screen("alert", 10)
    assert "limit" in ipod.message[1] and "5 hours" in ipod.message[1], ipod.message
    # Until then it is not asked again, also not after a restart, and works after.
    tried = asked()
    web = stage.pair.hub.spotify.web
    with pytest.raises(Problem):
        stage.pair.call(web.call("GET", "/me/albums", limit=1))
    assert asked() == tried
    stage.spotify.used_up = False
    web.vault.set("spotify_waits", {name: time.time() - 1 for name in web.vault.get("spotify_waits")})
    ipod.key(CENTER)
    albums()


def test_a_withdrawn_permission_asks_to_sign_in_again(ipod, stage):
    stage.sign_in()
    stage.spotify.refresh = "refresh-2"
    stage.web.token = None
    ipod.home()
    ipod.open_entry("Spotify")
    ipod.choose("Albums")
    ipod.wait_screen("alert", 10)
    assert ipod.message[0] == "Sign In First", ipod.message
    ipod.home()
    ipod.open_entry("Spotify")
    ipod.wait(lambda: any(r[0] == "Sign In" for r in ipod.rows()), 10, "Sign In again")


def test_an_expired_soloist_says_so(ipod, stage, monkeypatch):
    stage.sign_in()
    monkeypatch.setenv("SOLOIST_EXIT", "10")
    stage.phone("POST", stage.page(), {"key": "solo-key-123"})
    soloist = stage.pair.hub.spotify.soloist
    ipod.wait(lambda: soloist.expired, 15, "the end of Soloist")
    ipod.home()
    ipod.open_entry("Spotify")
    ipod.wait(lambda: ipod.rows()[0][0] == "Get Spotify's Player", 10, "the way out")


def test_spotifys_player_comes_from_spotify(ipod, stage, tmp_path, monkeypatch):
    """As from the finished image, which may not contain it."""
    from aiohttp import web

    stage.sign_in()
    soloist = stage.pair.hub.spotify.soloist
    program = Path(soloist.command)
    with tarfile.open(tmp_path / "build.tar.gz", "w:gz") as archive:
        archive.add(program, "soloist-1.2/soloist")
    program.unlink()
    soloist.command = None
    app = web.Application()
    app.router.add_get("/{name}", lambda request: web.FileResponse(tmp_path / "build.tar.gz"))
    runner, port = stage.pair.call(servers.serve(app))
    soloist.builds = f"http://127.0.0.1:{port}/"
    monkeypatch.setattr("ipodlink.spotify.platform.machine", lambda: "aarch64")
    ipod.home()
    ipod.open_entry("Spotify")
    ipod.choose("Get Spotify's Player")
    ipod.wait(lambda: soloist.installed, 10, "the player")
    assert soloist.own.stat().st_mode & 0o100 and not list(soloist.own.parent.glob("*.tar.gz"))
    ipod.wait(lambda: ipod.message[1] == "Now choose Play on iPod.", 5, "what is next")
    ipod.key(CENTER)
    ipod.wait(lambda: ipod.rows()[0][0] == "Play on iPod", 5, "the next step")
    # A build that is too old is followed by the next one without a question.
    monkeypatch.setenv("SOLOIST_EXIT", "10")
    before = soloist.own.stat().st_mtime_ns
    assert "Get Spotify" not in stage.phone("GET", stage.page())[1]
    stage.phone("POST", stage.page(), {"key": "solo-key-123"})
    ipod.wait(lambda: soloist.own.stat().st_mtime_ns != before, 15, "a newer one")
    stage.pair.call(runner.cleanup())


def test_a_wrong_soloist_key(stage):
    stage.sign_in()
    assert "did not take the key" in stage.phone("POST", stage.page(), {"key": "nonsense"})[1]


def test_signing_out_leaves_nothing(ipod, stage, tmp_path):
    stage.sign_in()
    stage.set_up_soloist()
    ipod.home()
    ipod.open_entry("Spotify")
    ipod.choose("Settings")
    ipod.choose("Sign Out")
    ipod.wait(lambda: not stage.web.signed_in, 10, "signed out")
    ipod.wait(lambda: not (tmp_path / "state" / "soloist").exists(), 10, "Soloist's folder gone")
    assert "spotify_refresh" not in (tmp_path / "state" / "settings.json").read_text()
