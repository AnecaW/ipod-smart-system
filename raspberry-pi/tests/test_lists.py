# SPDX-License-Identifier: GPL-3.0-only
"""The order of the lists, their covers, the settings beside a value, and the
songs the listener likes."""

import time

import pytest
from ipod_sim import CENTER, MENU, PLAY
from ipodlink import protocol_ids as ids
from ipodlink.sorting import spelled
from test_spotify import song, stage  # noqa: F401
from test_together import music, playing  # noqa: F401


def values(ipod):
    return dict(ipod.rows()) if ipod.screen == "values" else {}


def offered(ipod, label):
    """Whether the menu of Now Playing has this row now."""
    return ipod.entries()[label][2]


def setting(ipod, name, value):
    """Selects a row until it says `value`."""
    for _ in range(8):
        if ipod.wait(lambda: values(ipod).get(name), 10, name) == value:
            return
        before = values(ipod)[name]
        ipod.choose(name)
        ipod.wait(lambda: values(ipod).get(name) not in (None, before), 10, f"the next {name}")
    raise AssertionError(values(ipod))


def sort(ipod, by, order=None):
    title = ipod.title
    ipod.choose_context("Sort By...")
    ipod.wait_screen("values")
    assert ipod.title == "Sort"
    setting(ipod, "Sort By", by)
    if order:
        setting(ipod, "Order", order)
    time.sleep(0.8)
    ipod.key(MENU)
    ipod.wait(lambda: ipod.title == title and ipod.screen != "values", 5, title)


def names(ipod, count):
    return [row[0] for row in ipod.rows()[:count]]


def test_how_apple_spells():
    words = ["Étude", "the Zoo", "2 Unlimited", "eagle", "A Bee", "Zebra"]
    assert sorted(words, key=spelled) == ["A Bee", "eagle", "Étude", "Zebra", "the Zoo", "2 Unlimited"]


def test_songs_of_a_server_in_another_order(ipod, pair, playing, music):  # noqa: F811
    ipod.home()
    ipod.open_library()
    ipod.choose("Songs")
    ipod.wait_screen("songs")
    ipod.wait(lambda: ipod.count == 1200 and ipod.row(0)[0] == "Song 1 of 0000", 10, "the songs")
    sort(ipod, "Date Added")
    ipod.wait(lambda: ipod.row(0)[0] == "Song 1 of 0299", 20, "the newest first")
    assert ipod.count == 1200
    sort(ipod, "Date Added", "Oldest First")
    ipod.wait(lambda: ipod.row(0)[0].endswith("0000"), 20, "the oldest first")
    sort(ipod, "Title", "Z to A")
    ipod.wait(lambda: names(ipod, 2) == ["Song 4 of 0299", "Song 4 of 0298"], 20, "from the end")
    ipod.choose("Song 4 of 0298")
    ipod.wait(lambda: pair.hub.player.track and pair.hub.player.track.title == "Song 4 of 0298", 15, "the song")
    ipod.wait(lambda: len(pair.hub.player.queue) == 1200, 15, "all of them behind it")
    assert [t.title for t in pair.hub.player.queue[:3]] == ["Song 4 of 0299", "Song 4 of 0298", "Song 4 of 0297"]
    ipod.home()
    ipod.open_library()
    ipod.choose("Songs")
    ipod.wait(lambda: ipod.count == 1200 and ipod.row(0)[0] == "Song 4 of 0299", 10, "the order is kept")
    sort(ipod, "Automatic")
    ipod.wait(lambda: ipod.row(0)[0] == "Song 1 of 0000", 10, "as it was")


def test_covers_in_lists_and_without(ipod, pair, playing):  # noqa: F811
    ipod.home()
    ipod.open_library()
    ipod.choose("Playlists")
    ipod.wait_screen("covers")
    ipod.choose("Onderweg")
    ipod.wait_screen("songs")
    ipod.wait(lambda: isinstance(ipod.row_picture(1), object) and ipod.count == 6, 10, "songs with covers")
    ipod.home()
    ipod.open_library()
    ipod.choose("Settings")
    setting(ipod, "Artwork in Lists", "Off")
    ipod.home()
    ipod.open_library()
    ipod.choose("Playlists")
    ipod.wait_screen("icons")
    ipod.choose("Onderweg")
    ipod.wait_screen("lines")


def test_a_lower_quality_for_streaming(ipod, pair, playing, music):  # noqa: F811
    ipod.wait(lambda: music.asked, 10, "the song")
    assert set(music.asked) == {("raw", None)}
    ipod.home()
    ipod.open_library()
    ipod.choose("Settings")
    setting(ipod, "Streaming Quality", "192 kbps")
    music.asked.clear()
    ipod.home()
    ipod.open_library()
    ipod.choose("Albums")
    ipod.choose("Album 0007")
    ipod.choose("Song 1 of 0007")
    ipod.wait(lambda: music.asked, 10, "a song")
    assert set(music.asked) == {("mp3", "192")}


def test_a_favourite_of_a_server(ipod, pair, playing, music):  # noqa: F811
    ipod.wait(lambda: pair.hub.player.state.name == "PLAYING", 10, "the song")
    ipod.open_entry("Add to Favourites")
    ipod.wait(lambda: "so-2-0" in music.starred, 10, "the star")
    ipod.wait(lambda: offered(ipod, "Remove from Favourites"), 5, "the other word")
    ipod.open_entry("Remove from Favourites")
    ipod.wait(lambda: "so-2-0" not in music.starred, 10, "no star")
    ipod.open_entry("Add to Playlist")
    ipod.wait(lambda: ipod.title == "Add to Playlist" and ipod.count == 1, 10, "the playlists")
    ipod.choose("Onderweg")
    ipod.wait_screen("alert", 10)
    assert music.added == [("pl-1", "so-2-0")] and ipod.message == ("Done", "Added to Onderweg.")


def test_a_song_of_spotify_is_liked(ipod, stage, song):  # noqa: F811
    stage.sign_in()
    stage.set_up_soloist()
    song()  # t3, which is liked
    ipod.wait(lambda: offered(ipod, "Remove from Liked Songs"), 10, "what Spotify says")
    ipod.open_entry("Remove from Liked Songs")
    ipod.wait(lambda: "spotify:track:t3" not in stage.spotify.liked, 10, "it is liked no more")
    ipod.wait(lambda: offered(ipod, "Add to Liked Songs"), 5, "the other word")
    ipod.open_entry("Add to Liked Songs")
    ipod.wait(lambda: "spotify:track:t3" in stage.spotify.liked, 10, "liked again")
    ipod.open_entry("Add to Playlist")
    ipod.wait(lambda: ipod.title == "Add to Playlist" and ipod.count, 10, "the playlists")
    ipod.wait(lambda: ipod.rows() == [("Mijn Mix", "")], 10, "the listener's own")
    ipod.choose("Mijn Mix")
    ipod.wait(lambda: stage.spotify.added == ["spotify:track:t3"], 10, "the song in it")


def test_an_old_permission_asks_to_sign_in_again(ipod, stage, song):  # noqa: F811
    stage.spotify.scope = "user-library-read"
    stage.sign_in()
    stage.set_up_soloist()
    song()
    ipod.wait(lambda: offered(ipod, "Remove from Liked Songs"), 10, "what Spotify says")
    ipod.open_entry("Remove from Liked Songs")
    ipod.wait_screen("alert", 10)
    assert "Sign In Again" in ipod.message[1], ipod.message
    ipod.key(CENTER)
    ipod.home()
    ipod.open_entry("Spotify")
    ipod.choose("Settings")
    ipod.wait(lambda: "Sign In Again" in values(ipod), 10, "the way to it")
    stage.spotify.scope += " user-library-modify"
    before = stage.page()
    ipod.choose("Sign In Again")
    ipod.wait(lambda: stage.page() != before, 10, "a new page")
    stage.wait_code()
    stage.phone("POST", stage.page(), {"client": stage.web.client_id})
    ipod.wait(lambda: ipod.screen == "values" and "Sign In Again" not in values(ipod), 10, "it is done")


def test_liked_songs_sorted_and_played_in_that_order(ipod, stage):  # noqa: F811
    stage.sign_in()
    stage.set_up_soloist()
    ipod.home()
    ipod.open_entry("Spotify")
    ipod.choose("Your Library")
    ipod.choose("Liked Songs")
    ipod.wait(lambda: ipod.screen == "songs" and ipod.count == 120, 10, "the songs")
    ipod.choose("Spotify Song 1")
    ipod.wait(lambda: stage.spotify.plays, 10, "the first")
    first = stage.spotify.plays[-1][1]
    assert first["uris"][:3] == [f"spotify:track:t{n}" for n in range(3)] and len(first["uris"]) == 100
    assert first["offset"] == {"uri": "spotify:track:t1"}, "Previous leads to the one before"
    ipod.key(MENU)
    ipod.wait_screen("songs")
    sort(ipod, "Automatic", "Reversed")
    ipod.wait(lambda: ipod.row(0)[0] == "Spotify Song 119", 10, "the oldest first")
    ipod.choose("Spotify Song 119")
    ipod.wait(lambda: len(stage.spotify.plays) == 2, 10, "the oldest")
    assert stage.spotify.plays[-1][1]["uris"][:2] == ["spotify:track:t119", "spotify:track:t118"]


def test_play_brings_the_music_back_from_a_phone(ipod, stage, song):  # noqa: F811
    """A phone took over. Play on the iPod goes on here, unless another device
    was chosen on the iPod itself."""
    stage.sign_in()
    stage.set_up_soloist()
    song()
    hub = stage.pair.hub
    ipod.wait(lambda: hub.spotify.state.name == "PLAYING", 10, "the song")
    ipod.key(PLAY)
    ipod.wait(lambda: hub.spotify.state.name == "PAUSED", 10, "the pause")
    hub.spotify.soloist.active = False
    ipod.key(PLAY)
    ipod.wait(lambda: len(stage.spotify.plays) == 2, 10, "a start on this iPod")
    device, body = stage.spotify.plays[-1]
    assert device == "dev-ipod" and body["offset"]["uri"] == "spotify:track:t3" and "position_ms" in body


def test_new_headphones_bring_spotify_home(ipod, stage):  # noqa: F811
    stage.sign_in()
    hub = stage.pair.hub
    hub.spotify.target = "dev-phone", "Phone"
    hub.outputs.begin -= 100
    hub.sound.plugged = {"alsa_output.usb-DAC": "Pocket DAC"}
    stage.pair.call(hub.outputs.look_at_cards())
    ipod.wait(lambda: hub.spotify.target is None, 5, "this iPod again")


def bar(ipod, steps):
    """The bar for Shuffle: Select until it is there, then the wheel."""
    while ipod.lib.sim_now_mode() != 2:
        ipod.key(CENTER)
        time.sleep(0.05)
    ipod.wheel(steps)


def test_the_bar_has_repeat_and_shuffle_for_spotify(ipod, stage, song):  # noqa: F811
    stage.sign_in()
    stage.set_up_soloist()
    song()
    spotify = stage.pair.hub.spotify
    ipod.wait(lambda: spotify.state.name == "PLAYING", 10, "the song")
    bar(ipod, 1)
    ipod.wait(lambda: spotify.repeat == ids.Repeat.ALL and not spotify.shuffled, 10, "Repeat")
    ipod.wheel(1)
    ipod.wait(lambda: spotify.shuffled and spotify.repeat == ids.Repeat.OFF, 10, "Shuffle")
    ipod.wait(lambda: ipod.now.shuffle == ids.Shuffle.SONGS and ipod.now.repeat == 0, 5, "what the iPod shows")
    stage.pair.call(spotify.soloist.stop())
    song()
    ipod.wait(lambda: spotify.state.name == "PLAYING" and spotify.shuffled, 20, "the next list, shuffled as well")
    bar(ipod, -2)
    ipod.wait(lambda: not spotify.shuffled, 10, "Off")


def test_smart_shuffle_of_a_phone_is_shown(ipod, stage, song):  # noqa: F811
    stage.sign_in()
    stage.set_up_soloist()
    song()
    spotify = stage.pair.hub.spotify
    ipod.wait(lambda: spotify.state.name == "PLAYING", 10, "the song")
    time.sleep(1)  # Soloist has told all there is of the start
    smart = {"shuffle": True, "repeat": "off", "modes": {"context_enhancement": "RECOMMENDATION"}}

    async def told():
        spotify._event({"type": "options_changed", "options": smart})

    stage.pair.call(told())
    ipod.wait(lambda: ipod.now.shuffle == ids.Shuffle.SMART, 5, "Smart Shuffle")


def test_the_quality_is_set_on_the_phone(ipod, stage):  # noqa: F811
    stage.sign_in()
    ipod.home()
    ipod.open_entry("Spotify")
    ipod.choose("Settings")
    ipod.wait(lambda: values(ipod).get("Sound Quality") == "Automatic", 10, "the settings")
    ipod.choose("Sound Quality")
    ipod.wait_screen("alert", 10)
    assert ipod.message[0] == "Set This on Your Phone" and "Spotify app" in ipod.message[1]


def test_the_volume_level_starts_soloist_anew(ipod, stage):  # noqa: F811
    stage.sign_in()
    stage.set_up_soloist()
    soloist = stage.pair.hub.spotify.soloist
    before = soloist.process.pid
    ipod.home()
    ipod.open_entry("Spotify")
    ipod.choose("Settings")
    setting(ipod, "Volume Level", "Quiet")
    ipod.wait(lambda: soloist.process and soloist.process.pid != before and soloist.logged_in, 15, "the new one")


@pytest.mark.parametrize("quality, first", [("best", "ldac"), ("standard", "aac")])
def test_what_headphones_are_offered(tmp_path, monkeypatch, quality, first):
    import asyncio

    from ipodlink import options

    asked = []

    async def run(*command):
        asked.append(command)

        class Done:
            async def wait(self):
                return 0

        return Done()

    monkeypatch.setattr(options.asyncio, "create_subprocess_exec", run)
    folder = tmp_path / "wireplumber/wireplumber.conf.d"
    folder.mkdir(parents=True)
    assert asyncio.run(options.set_codecs(quality, tmp_path)) is True
    assert f"[ {first} " in (folder / "60-bluetooth-quality.conf").read_text()
    assert asyncio.run(options.set_codecs(quality, tmp_path)) is False and len(asked) == 1
