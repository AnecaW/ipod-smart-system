# SPDX-License-Identifier: GPL-3.0-only
"""Songs of a server that are kept on the Raspberry Pi."""

import json
import shutil
import time

import pytest
import servers
from ipod_sim import CENTER, MENU
from ipodlink import downloads as downloads_module
from ipodlink import protocol_ids as ids
from ipodlink.downloads import Downloads
from test_lists import offered
from test_together import add_server, music  # noqa: F401


@pytest.fixture
def album(ipod, pair, music):  # noqa: F811
    add_server(pair, music)
    ipod.open_library()
    ipod.choose("Albums")
    ipod.wait(lambda: ipod.row(3)[0] == "Album 0002", 10, "the albums")
    return pair.hub.downloads


def titles(ipod):
    return [row[0] for row in ipod.rows()]


def files(downloads):
    return [f for f in downloads.directory.iterdir() if not f.suffix]


def context(ipod, name):
    ipod.choose_context(name)
    ipod.wait_screen("alert")
    said = ipod.message[1]
    ipod.key(CENTER)
    return said


def select_row(ipod, name):
    ipod.wait(lambda: name in titles(ipod), 10, name)
    ipod.wheel(-30)
    ipod.wheel(titles(ipod).index(name))


def test_an_album_is_kept_and_plays_without_the_server(ipod, pair, music, album):  # noqa: F811
    if not shutil.which("mpv"):
        pytest.skip("Mornye's player is mpv")
    select_row(ipod, "Album 0002")
    assert context(ipod, "Download") == "Downloading 4 songs."
    ipod.wait(lambda: album.count == 4 and not album.task, 20, "the songs")
    assert len(files(album)) == 4 and album.bytes == sum(f.stat().st_size for f in files(album))
    ipod.key(MENU)
    ipod.wait(lambda: "Downloads" in titles(ipod), 10, "the way to them, in the library")
    ipod.key(MENU)
    ipod.wait(lambda: ("Downloads", "4 Songs") in ipod.rows(), 10, "and in the list of servers")
    music.offline = True
    music.streams.clear()
    ipod.choose("Downloads")
    ipod.wait(lambda: titles(ipod) == ["All Songs", "Album 0002"], 10, "the downloads")
    assert ipod.rows() == [("All Songs", "4 Songs"), ("Album 0002", "Copper Lake")]
    ipod.wait(lambda: ipod.row_picture(1)[0], 10, "its cover, from here")
    ipod.choose("Album 0002")
    ipod.wait(lambda: ipod.screen == "titles" and ipod.count == 4, 10, "its songs")
    ipod.choose("Song 3 of 0002")
    ipod.wait_screen("now")
    ipod.wait(lambda: ipod.now.playing and ipod.now.position > 1500, 15, "the third song")
    assert ipod.now.length == 8000 and ipod.now.place == "3 of 4"
    ipod.wait(lambda: ipod.now.title == "Song 4 of 0002", 15, "the fourth behind it")
    assert not music.streams, "nothing was asked of the server"
    pair.call(pair.hub.player.stop())


def test_a_kept_song_plays_from_here_in_any_list(ipod, pair, music, album):  # noqa: F811
    if not shutil.which("mpv"):
        pytest.skip("Mornye's player is mpv")
    ipod.choose("Album 0002")
    ipod.wait(lambda: ipod.screen == "titles" and ipod.count == 4, 10, "the album")
    ipod.choose("Song 1 of 0002")
    ipod.wait_screen("now")
    ipod.wait(lambda: ipod.now.playing, 15, "the song")
    ipod.wait(lambda: offered(ipod, "Download"), 5, "the row in its menu")
    assert not offered(ipod, "Remove Download")
    ipod.open_entry("Download")
    ipod.wait_screen("alert")
    ipod.key(CENTER)
    ipod.wait(lambda: album.count == 1, 10, "the song that plays")
    ipod.wait(lambda: offered(ipod, "Remove Download") and not offered(ipod, "Download"), 5, "the other half")
    pair.call(pair.hub.player.stop())
    ipod.wait(lambda: ipod.screen == "titles", 10, "the album again")
    music.streams.clear()
    ipod.choose("Song 1 of 0002")
    ipod.wait(lambda: ipod.now.playing and ipod.now.position > 1000, 15, "the song")
    assert "so-2-0" not in str(music.streams)
    pair.call(pair.hub.player.stop())


def test_removing(ipod, pair, music, album):  # noqa: F811
    select_row(ipod, "Album 0002")
    context(ipod, "Download")
    ipod.wait(lambda: album.count == 4 and not album.task, 20, "the songs")
    ipod.wait(lambda: album.lists, 5, "the list")
    time.sleep(1)
    ipod.choose_context("Remove Download")
    ipod.wait(lambda: not album.songs and not files(album), 10, "it goes")
    assert not list(album.directory.glob("*.cover"))
    ipod.wait(lambda: ipod.screen == "covers", 5, "the albums")
    time.sleep(0.5)
    context(ipod, "Download")
    ipod.wait(lambda: album.count == 4 and not album.task, 20, "it can come back")
    ipod.key(MENU)
    ipod.choose("Settings")
    ipod.wait(lambda: "Remove Downloads" in titles(ipod), 10, "the settings")
    assert dict(ipod.rows())["Remove Downloads"].endswith(" MB")
    ipod.choose("Remove Downloads")
    ipod.wait_screen("clear")
    assert ipod.message[0] == "Remove All Downloads?"
    ipod.choose("Cancel")
    time.sleep(0.3)
    assert album.count == 4, "nothing goes without a yes"
    ipod.choose("Remove Downloads")
    ipod.choose("Remove")
    ipod.wait(lambda: "Remove Downloads" not in titles(ipod), 10, "all of them")
    assert not album.songs and not files(album)
    ipod.key(MENU)
    ipod.wait(lambda: "Downloads" not in titles(ipod), 10, "and the way to them")


def songs_of(pair, node):
    _, rows = pair.call(node.rows(0, 500))
    return rows


def test_a_download_outlives_a_restart_and_a_network_that_goes(ipod, pair, music, monkeypatch):  # noqa: F811
    monkeypatch.setattr(downloads_module, "AGAIN_S", (0.2, 0.2))
    add_server(pair, music)
    library, kept = pair.hub.servers.current, pair.hub.downloads
    node = next(row.item for row in songs_of(pair, library.playlists()))
    music.cut["so-1-0"] = 20000
    music.slow = 400000
    pair.call(kept.add(node))
    ipod.wait(lambda: kept.count == 1, 20, "the first song")

    async def restart():
        kept.stop()
        again = Downloads(kept.directory, pair.hub.servers)
        assert again.count == 1 and len(again.songs) == 6
        again.begin()
        return again

    again = pair.call(restart())
    music.slow = None
    ipod.wait(lambda: again.count == 6 and not again.task, 20, "all of them")
    for song in again.songs:
        path, name = again._file(song), song.rsplit("/", 1)[1]
        assert path.read_bytes() == music.audio[name], "as the server has it"
    assert not list(again.directory.glob("*.part"))
    path.write_bytes(b"half")  # the power went while it was written
    assert Downloads(kept.directory, pair.hub.servers).count == 5


def test_the_original_is_kept(ipod, pair, music):  # noqa: F811
    add_server(pair, music)
    pair.hub.vault.set("streaming", 128)
    track = songs_of(pair, pair.hub.servers.current.songs())[0].item
    pair.call(pair.hub.downloads.add(track))
    ipod.wait(lambda: pair.hub.downloads.count == 1, 10, "the song")
    assert track.source._wanted()["format"] == "mp3"
    assert pair.hub.downloads._file(track.key).read_bytes()[:4] == b"fLaC"


def test_what_cannot_be_kept_says_so(ipod, pair, music, monkeypatch):  # noqa: F811
    add_server(pair, music)
    kept, told = pair.hub.downloads, []
    kept.on_problem = told.append
    rows = songs_of(pair, pair.hub.servers.current.songs())
    gone, room = rows[0].item, rows[1].item
    lost = music.by_song.pop(gone.key.rsplit("/", 1)[1])
    pair.call(kept.add(gone))
    ipod.wait(lambda: told, 10, "that it is not there")
    assert told == [f"{lost['title']} could not be downloaded."] and not kept.songs
    monkeypatch.setattr(downloads_module, "SPARE", 1 << 60)
    pair.call(kept.add(room))
    ipod.wait(lambda: len(told) == 2, 10, "that the disk is full")
    assert "no room" in told[1] and kept.mark(room) == ids.RowMark.DOWNLOADED and not kept.count


def test_spotify_is_not_downloaded(ipod, pair):
    from ipodlink.model import Problem, Track

    track = Track("spotify:track:1", "Song", source="spotify:track:1")
    assert pair.hub.downloads.mark(track) == 0
    with pytest.raises(Problem):
        pair.call(pair.hub.downloads.add(track))


def test_a_list_goes_without_the_songs_of_another(ipod, pair, music):  # noqa: F811
    add_server(pair, music)
    library, kept = pair.hub.servers.current, pair.hub.downloads
    playlist = songs_of(pair, library.playlists())[0].item
    first = songs_of(pair, playlist)[0].item
    pair.call(kept.add(first.album_node()))
    pair.call(kept.add(playlist))
    ipod.wait(lambda: kept.count == len(kept.songs) and not kept.task, 20, "both")

    async def remove():
        kept.remove("downloads/" + playlist.key)

    pair.call(remove())
    assert kept.has(first.key) and len(kept.songs) == 4
    saved = json.loads(kept.index.read_text())
    assert list(saved["lists"]) == [first.album_node().key]


def test_folders(ipod, pair):
    server = servers.WebDavServer()
    runner, port = pair.call(servers.serve(server.app()))
    pair.call(pair.hub.servers.add(1, f"http://127.0.0.1:{port}/dav/", servers.USER, servers.PASSWORD))
    kept, found = pair.hub.downloads, []

    def walk(node):
        rows = songs_of(pair, node)
        if any(row.kind == ids.RowKind.TRACK for row in rows):
            found.append(node)
        for row in rows:
            if row.kind == ids.RowKind.NODE:
                walk(row.item)

    walk(pair.hub.servers.current.root())
    pair.call(kept.add(found[0]))
    ipod.wait(lambda: kept.count and not kept.task, 20, "the songs of a folder")
    assert kept.count == len(kept.songs)
    pair.call(runner.cleanup())
