# SPDX-License-Identifier: GPL-3.0-only
"""The service and the extension's own code, over the message protocol. The
radios are pretended here; see virtual-machine/integration-tests for the ones
that are not."""

import asyncio
import shutil
import time

import pytest
import servers
from conftest import Loop, Pair
from ipod_sim import CENTER, LOOKS, MENU, NEXT, PLAY, PREVIOUS

from ipodlink import player as player_module
from ipodlink import protocol
from ipodlink import protocol_ids as ids


@pytest.fixture
def music():
    """A computer of its own: it does not stop when the service does."""
    server, computer = servers.MusicServer(), Loop()
    runner, port = computer.call(servers.serve(server.app()))
    server.address = f"http://127.0.0.1:{port}"
    yield server
    computer.call(runner.cleanup())
    computer.end()


PLAYER_COVERS = 2 * (128 * 128 * 2 + 32)  # bytes that stay with Apple's Now Playing


def add_server(pair, music, password=servers.PASSWORD):
    pair.call(pair.hub.servers.add(0, music.address, servers.USER, password))


# Wi-Fi

def test_wifi_join_with_a_wrong_then_the_right_password(ipod, pair):
    ipod.open_entry("Wireless")
    ipod.choose("Wi-Fi")
    ipod.choose("Thuis")
    ipod.type("wrong pass")
    ipod.accept()
    ipod.wait_screen("alert")
    assert ipod.message == ("Wrong Password", "Check the password and try again.")
    ipod.key(CENTER)
    ipod.choose("Thuis")
    ipod.type("correct horse")
    ipod.accept()
    ipod.wait(lambda: ("Wi-Fi: On", "Thuis") in ipod.rows(), 10, "Thuis connected")
    assert ("Thuis", "Connected, WPA2, Strong") in ipod.wait(
        lambda: [r for r in ipod.rows() if "Connected" in r[1]], 10, "a connected row")


def test_wifi_network_page_forgets(ipod, pair):
    pair.call(pair.hub.wifi.connect("Thuis", 2, "correct horse"))
    ipod.open_entry("Wireless")
    ipod.choose("Wi-Fi")
    ipod.wait(lambda: any("Connected" in r[1] for r in ipod.rows()), 10, "the network")
    ipod.choose("Thuis")
    ipod.wait_screen("network")
    pair.call(pair.hub.send_wifi())
    ipod.wait(lambda: ("IP Address", "192.168.1.23") in ipod.rows(), 5, "the address")
    ipod.choose("Forget This Network")
    ipod.wait(lambda: any(r[0] == "Thuis" and "Connected" not in r[1] for r in ipod.rows()), 10, "a forgotten network")
    assert "Thuis" not in pair.hub.wifi.known


def test_wifi_off_and_on_and_enterprise(ipod, pair):
    ipod.open_entry("Wireless")
    ipod.choose("Wi-Fi")
    ipod.choose("Kantoor")
    ipod.wait_screen("alert")
    ipod.key(CENTER)
    ipod.choose("Wi-Fi: On")
    ipod.wait(lambda: ipod.rows() == [("Wi-Fi: Off", "Select to turn on")], 5, "Wi-Fi off")


def test_a_menu_opened_before_the_state_is_known(ipod, pair):
    """The list once stayed empty when Wi-Fi was opened faster than the
    Raspberry Pi told that it is on."""
    pair.hub.wifi.on = False
    pair.call(pair.hub.send_wifi())
    ipod.open_entry("Wireless")
    ipod.choose("Wi-Fi")
    ipod.wait(lambda: ipod.rows() == [("Wi-Fi: Off", "Select to turn on")], 5, "Wi-Fi off")
    pair.hub.wifi.on = True
    pair.call(pair.hub.send_wifi())
    ipod.wait(lambda: any(r[0] == "Thuis" for r in ipod.rows()), 5, "the networks")


# Bluetooth

def test_the_status_bar_shows_the_connections(ipod, pair):
    wifi, bluetooth = pair.hub.wifi, pair.hub.bluetooth
    ipod.wait(lambda: ipod.status_icons == [], 5, "an empty bar")
    wifi.joined = "Thuis"
    pair.call(pair.hub.send_wifi())
    ipod.wait(lambda: ipod.status_icons == ["strong"], 5, "Wi-Fi")
    pair.call(bluetooth.power(True))
    pair.call(bluetooth.scan(True))
    pair.call(bluetooth.connect("AA:BB:CC:00:00:01"))
    pair.call(pair.hub.send_bluetooth())
    ipod.wait(lambda: ipod.status_icons == ["strong", "bluetooth"], 5, "the headphones beside it")
    wifi.cable = True
    pair.call(pair.hub.send_wifi())
    ipod.wait(lambda: ipod.status_icons == ["ethernet", "bluetooth"], 5, "the cable, which goes before Wi-Fi")
    wifi.cable, wifi.joined = False, ""
    pair.call(pair.hub.send_wifi())
    pair.call(bluetooth.disconnect("AA:BB:CC:00:00:01"))
    pair.call(pair.hub.send_bluetooth())
    ipod.wait(lambda: ipod.status_icons == [], 5, "nothing")
    wifi.cable = True
    pair.call(pair.hub.send_wifi())
    ipod.wait(lambda: ipod.status_icons == ["ethernet"], 5, "the cable")
    ipod.plug(False)
    ipod.wait(lambda: ipod.status_icons == [], 5, "nothing without the Raspberry Pi")


def test_bluetooth_pairs_headphones_and_moves_the_sound(ipod, pair):
    ipod.open_entry("Wireless")
    ipod.choose("Bluetooth")
    ipod.choose("Bluetooth: Off")
    ipod.choose("Scan Devices")
    ipod.choose("Koptelefoon")
    ipod.wait(lambda: ("Bluetooth: On", "Koptelefoon") in ipod.rows(), 10, "sound on the headphones")
    ipod.choose("Koptelefoon")
    ipod.wait(lambda: ("Battery", "70 %") in ipod.rows() or ("Battery", "70%") in ipod.rows(), 5, "the battery")


def test_the_sound_moves_when_pipewire_is_late(ipod, pair):
    pair.hub.sound.late = 3
    pair.call(pair.hub.bluetooth.power(True))
    pair.call(pair.hub.bluetooth.scan(True))
    ipod.open_entry("Wireless")
    ipod.choose("Bluetooth")
    ipod.choose("Koptelefoon")
    ipod.wait(lambda: ("Bluetooth: On", "Koptelefoon") in ipod.rows(), 10, "sound on the headphones")
    assert pair.hub.bluetooth.asked_for_sound == "AA:BB:CC:00:00:01"


def test_headphones_that_go_while_a_song_starts(ipod, pair, music):
    """It once came out of the jack as soon as it had loaded."""
    if not shutil.which("mpv"):
        pytest.skip("Mornye's player is mpv")
    add_server(pair, music)
    hub, headphones = pair.hub, "AA:BB:CC:00:00:01"
    pair.call(hub.bluetooth.power(True))
    pair.call(hub.bluetooth.scan(True))
    pair.call(hub.bluetooth.connect(headphones))
    pair.call(hub.send_bluetooth())
    ipod.wait(lambda: hub.sound.output == ids.Output.BLUETOOTH, 5, "sound on the headphones")
    music.slow = 2000  # bytes a second: the song cannot begin
    ipod.open_library()
    ipod.choose("Albums")
    ipod.choose("Album 0004")
    ipod.wait(lambda: ipod.screen == "titles" and ipod.count == 4, 10, "the album")
    ipod.choose("Song 1 of 0004")
    ipod.wait(lambda: music.streams and hub.player.state == ids.PlayState.BUFFERING, 15, "a song that starts")
    pair.call(hub.bluetooth.disconnect(headphones))
    ipod.wait(lambda: hub.sound.output == ids.Output.IPOD, 5, "the iPod as the output")
    music.slow = None
    ipod.wait(lambda: hub.player.state == ids.PlayState.PAUSED, 5, "the pause")
    time.sleep(2)
    assert hub.player.state == ids.PlayState.PAUSED and not ipod.now.playing
    assert hub.player.position.now() < 1000
    ipod.key(PLAY)
    ipod.wait(lambda: ipod.now.playing and hub.player.position.now() > 1500, 20, "the song when it is asked for")
    pair.call(hub.player.stop())


KOPTELEFOON = "AA:BB:CC:00:00:01"


def wear_headphones(ipod, pair):
    hub = pair.hub
    pair.call(hub.bluetooth.power(True))
    pair.call(hub.bluetooth.scan(True))
    pair.call(hub.bluetooth.connect(KOPTELEFOON))
    pair.call(hub.send_bluetooth())
    ipod.wait(lambda: hub.sound.output == ids.Output.BLUETOOTH and hub.sound.back, 5, "sound on the headphones")
    return hub.sound.back


def equaliser(ipod, on):
    import ctypes

    ctypes.c_int.in_dll(ipod.lib, "simulated_equaliser").value = on


def ipods_song(ipod, play=None):
    import ctypes

    playing = ctypes.c_int.in_dll(ipod.lib, "simulated_player_playing")
    if play is not None:
        playing.value = play
    return playing.value


def test_the_ipods_own_songs_go_to_the_headphones(ipod, pair):
    """With the iPod's sound settings, and the jack silent. When the headphones
    go, the song pauses."""
    headphones = wear_headphones(ipod, pair)
    try:
        ipods_song(ipod, 1)
        ipod.wait(lambda: len(headphones.blocks) > 30, 10, "a second of the song")
        samples, rate = headphones.heard()
        assert rate == 44100 and abs(samples).max() == 16000
        numbers = [int.from_bytes(b[2:4], "little") for b in headphones.blocks]
        assert numbers == list(range(numbers[0], numbers[0] + len(numbers))), "nothing is lost on the way"
        assert all(b[:2] == b"\x69\x50" and len(b) == ids.SOUND_BACK for b in headphones.blocks)
        ipod.heard.clear()
        equaliser(ipod, 1)
        time.sleep(1.5)
        assert abs(headphones.heard()[0]).max() == 8000, "the equaliser counts here too"
        assert not ipod.heard, "the jack is silent"
        pair.call(pair.hub.bluetooth.disconnect(KOPTELEFOON))
        ipod.wait(lambda: not ipods_song(ipod), 5, "the song paused")
        time.sleep(0.5)
        assert not ipod.heard, "and nothing came from the jack"
        ipods_song(ipod, 1)
        ipod.wait(lambda: ipod.heard, 5, "the jack when it is asked for")
    finally:
        equaliser(ipod, 0)
        ipods_song(ipod, 0)


def test_the_wheel_turns_the_headphones_for_the_ipods_own_songs(ipod, pair):
    wear_headphones(ipod, pair)
    ipod.wait(lambda: ipod.lib.sim_now_volume() == 50, 5, "their volume")
    pair.call(pair.hub.bluetooth.disconnect(KOPTELEFOON))
    ipod.wait(lambda: ipod.lib.sim_now_volume() == -1, 5, "the iPod's own volume again")


def test_a_silent_ipod_sends_nothing(ipod, pair):
    headphones = wear_headphones(ipod, pair)
    ipods_song(ipod, 1)
    ipod.wait(lambda: len(headphones.blocks) > 10, 10, "the song")
    ipods_song(ipod, 0)
    time.sleep(4)
    count = len(headphones.blocks)
    time.sleep(1)
    assert len(headphones.blocks) == count
    ipods_song(ipod, 1)
    ipod.wait(lambda: len(headphones.blocks) > count + 5, 5, "and again when it plays")
    ipods_song(ipod, 0)


def test_bluetooth_compares_a_code(ipod, pair):
    pair.call(pair.hub.bluetooth.power(True))
    pair.call(pair.hub.bluetooth.scan(True))
    ipod.open_entry("Wireless")
    ipod.choose("Bluetooth")
    ipod.choose("Telefoon")
    ipod.wait_screen("pair")
    assert ipod.message == ("Pair This Device?", "Telefoon shows the code 123456.")
    ipod.wheel(1)
    ipod.key(CENTER)
    ipod.wait_screen("alert")
    assert ipod.message[1] == "Pairing was refused."


def test_the_code_while_waiting_leaves_no_screen_behind(ipod, pair):
    """The code comes over the waiting screen, and the answer after it: each
    must close its own."""
    pair.call(pair.hub.bluetooth.power(True))
    pair.call(pair.hub.bluetooth.scan(True))
    for pressed in (0, 1):
        ipod.open_entry("Wireless")
        ipod.choose("Bluetooth")
        depth = ipod.lib.sim_depth()
        ipod.choose("Telefoon")
        ipod.wait_screen("pair")
        ipod.wheel(1 - pressed)
        ipod.key(CENTER)
        if not pressed:
            ipod.wait_screen("alert")
            ipod.key(CENTER)
        ipod.wait(lambda: ipod.screen == "bluetooth" and ipod.lib.sim_depth() == depth, 5, "the menu again")
        ipod.home()


def test_an_alert_while_waiting(ipod, pair):
    pair.hub.wifi.pace = 0.8
    ipod.open_entry("Wireless")
    ipod.choose("Wi-Fi")
    ipod.choose("Cafe")
    ipod.wait_screen("wait")
    pair.loop.call_soon_threadsafe(pair.hub.link.send, ids.Evt.ALERT, protocol.Writer().text("Something else"))
    ipod.wait_screen("alert", 5)
    time.sleep(1.5)
    ipod.key(CENTER)
    ipod.wait(lambda: ipod.screen == "wifi", 5, "no waiting screen left")


def test_bluetooth_device_disappears(ipod, pair):
    pair.call(pair.hub.bluetooth.power(True))
    pair.call(pair.hub.bluetooth.scan(True))
    ipod.open_entry("Wireless")
    ipod.choose("Bluetooth")
    ipod.wait(lambda: any(r[0] == "Koptelefoon" for r in ipod.rows()), 5, "the device")
    pair.hub.bluetooth.air = []
    ipod.choose("Koptelefoon")
    ipod.wait_screen("alert")
    assert ipod.message == ("Not Found", "The device is out of reach.")


# Mornye

def test_add_a_server_by_hand(ipod, pair, music):
    ipod.open_entry("Mornye")
    ipod.wait_screen("covers")
    ipod.choose("Add Server")
    ipod.wait_screen("kinds")
    assert [r[0] for r in ipod.rows()] == ["Mornye", "Subsonic or Navidrome", "WebDAV", "Windows Share"]
    ipod.choose("Subsonic")
    ipod.wait_screen("server")
    ipod.choose("Address")
    ipod.wait_screen("typing")
    assert (ipod.title, ipod.typed) == ("Address", "http://")
    ipod.clear()
    ipod.type(music.address)
    ipod.accept()
    ipod.wait_screen("server")
    ipod.choose("User Name")
    ipod.type(servers.USER)
    ipod.accept()
    ipod.wait_screen("server")
    ipod.choose("Password")
    ipod.type("nope")
    ipod.accept()
    ipod.wait_screen("server")
    ipod.choose("Connect")
    ipod.wait_screen("alert")
    assert ipod.message[0] == "Wrong Password"
    ipod.key(CENTER)
    ipod.choose("Password")
    ipod.type(servers.PASSWORD)
    ipod.accept()
    ipod.wait_screen("server")
    ipod.choose("Connect")
    ipod.wait_screen("menu")
    assert ipod.wait(lambda: len(ipod.rows()) == 9, 5, "the library")
    text = (pair.hub.vault.path).read_text()
    assert servers.PASSWORD not in text and servers.USER in text
    ipod.key(MENU)
    assert ipod.screen == "covers" and ipod.row(0)[0] == "127.0.0.1", "Menu leads to the servers, not to the form"


def test_an_address_begins_on_the_network_at_home(ipod, pair):
    pair.hub.wifi.joined = "Thuis"
    pair.call(pair.hub.send_wifi())
    ipod.open_entry("Mornye")
    ipod.choose("Add Server")
    ipod.choose("Mornye")
    ipod.wait_screen("typing")
    assert ipod.typed == "192.168.1." and ipod.strip()[2:5] == ["0", "1", "2"]


def test_the_servers_are_a_list(ipod, pair, music):
    """Mornye opens the list of servers, and a server its library. Cover Flow
    is for the albums."""
    add_server(pair, music)
    pair.call(pair.hub.servers.add(0, music.address, servers.USER, servers.PASSWORD, name="Zolder"))
    ipod.open_entry("Mornye")
    ipod.wait_screen("covers")
    assert ipod.title == "Mornye"
    ipod.wait(lambda: [r[0] for r in ipod.rows()] == ["127.0.0.1", "Zolder", "Add Server", "Remove Server"],
              5, "the servers")
    ipod.wait(lambda: ipod.row_picture(1)[0], 10, "the picture of a server")
    ipod.choose("Zolder")
    ipod.wait(lambda: ipod.screen == "menu" and ipod.title == "Zolder" and ipod.count == 9, 10, "its library")
    assert [r[0] for r in ipod.rows()] == ["Cover Flow", "Home", "Search", "Artists", "Albums", "Songs",
                                           "Playlists", "Recently Played", "Settings"]
    ipod.choose("Cover Flow")
    ipod.wait(lambda: ipod.screen == "flow" and ipod.count == 300 and not ipod.changing, 10, "the albums")
    time.sleep(1)
    assert not ipod.turned, "a cover turns when it is chosen, not by itself"
    ipod.wheel(3)
    ipod.key(CENTER)
    ipod.wait(lambda: ipod.turned and ipod.count == 4, 10, "the songs on the back")
    assert ipod.rows()[1] == ("Song 2 of 0003", "0:08")
    ipod.key(MENU)
    assert not ipod.turned and ipod.screen == "flow"
    ipod.key(MENU)
    assert ipod.screen == "menu" and ipod.title == "Zolder"
    ipod.key(MENU)
    assert ipod.screen == "covers"
    ipod.key(MENU)
    assert ipod.screen == ""


def test_servers_can_be_removed(ipod, pair, music):
    add_server(pair, music)
    pair.call(pair.hub.servers.add(0, music.address, servers.USER, servers.PASSWORD, name="Zolder"))
    ipod.open_entry("Mornye")
    ipod.choose("Remove Server")
    ipod.wait(lambda: ipod.title == "Remove Server" and ipod.count == 2, 5, "the servers to choose from")
    ipod.choose("Zolder")
    ipod.wait_screen("forget")
    assert ipod.message == ("Remove This Server?", "Zolder")
    ipod.choose("Cancel")
    time.sleep(0.3)
    assert len(pair.hub.servers.saved) == 2, "nothing goes without a yes"
    ipod.choose("Zolder")
    ipod.choose("Remove")
    ipod.wait(lambda: [r[0] for r in ipod.rows()] == ["127.0.0.1"], 5, "one server left")
    ipod.key(MENU)
    ipod.wait(lambda: [r[0] for r in ipod.rows()] == ["127.0.0.1", "Add Server", "Remove Server"], 5, "the list")
    ipod.wheel(-9)
    ipod.choose_context("Remove")
    ipod.wait(lambda: [r[0] for r in ipod.rows()] == ["Add Server"], 5, "and the last one, with a long press")
    assert not pair.hub.servers.saved and "server" not in pair.hub.vault.path.read_text().split('"servers"')[1][:12]


def test_the_lists_look_like_apples(ipod, pair, music):
    """Albums with covers and All Songs on top, artists with a picture, an
    album as bare titles, songs with the artist below."""
    add_server(pair, music)
    ipod.open_library()
    looks, rows = {}, {}
    for name in ("Home", "Artists", "Albums", "Songs", "Playlists"):
        ipod.choose(name)
        ipod.wait(lambda: ipod.title == name and ipod.row(0)[0] != "Loading...", 10, name)
        looks[name], rows[name] = LOOKS[ipod.lib.sim_look()], ipod.rows()
        assert ipod.screen == looks[name]
        ipod.key(MENU)
    assert looks == {"Home": "names", "Artists": "names", "Albums": "covers", "Songs": "songs", "Playlists": "covers"}
    assert rows["Artists"][0][0] == "All Albums" and rows["Artists"][1][0] == "Aurora Field"
    assert rows["Albums"][:2] == [("All Songs", "1200 Songs"), ("Album 0000", "Aurora Field")]
    assert rows["Playlists"] == [("Onderweg", "6 Songs")]
    ipod.choose("Albums")
    ipod.wait(lambda: ipod.row_picture(1)[0], 10, "the cover beside a row")
    assert [ipod.row_picture(i)[1] for i in (0, 1)] == ["all songs", "album"]
    ipod.choose("Album 0000")
    ipod.wait(lambda: ipod.screen == "titles" and ipod.count == 4, 10, "the album")
    assert ipod.rows()[0] == ("Song 1 of 0000", "")


def test_a_long_list_is_fetched_as_it_scrolls(ipod, pair, music):
    add_server(pair, music)
    ipod.open_library()
    ipod.choose("Songs")
    ipod.wait(lambda: ipod.title == "Songs" and ipod.count == 1200, 10, "1200 songs")
    music.calls.clear()
    held = ipod.lib.sim_held()
    for _ in range(12):
        ipod.wheel(100)
        ipod.wait(lambda: ipod.row(ipod.selected)[0].startswith("Song"), 10, "the row in view")
    assert ipod.row(1199)[0] == "Song 4 of 0299"
    assert ipod.lib.sim_held() <= held, "a longer list costs no more memory"
    assert len(music.calls) <= 20


def test_search_finds_while_it_is_typed(ipod, pair, music):
    """Apple's Search: artists, albums, songs, and no button to begin."""
    add_server(pair, music)
    ipod.open_library()
    ipod.choose("Search")
    ipod.type("blauwe")
    ipod.wait(lambda: ipod.count == 1 + 1 + 100, 10, "the artist and his songs")
    assert ipod.rows()[:3] == [("Search", "blauwe"), ("Blauwe Maandag", ""), ("Song 1 of 0001", "Blauwe Maandag")]
    ipod.choose("Blauwe Maandag")
    ipod.wait(lambda: ipod.screen == "covers" and ipod.title == "Blauwe Maandag" and ipod.count == 50, 10, "his albums")
    ipod.key(MENU)
    assert ipod.screen == "typing" and ipod.typed == "blauwe", "the search is as it was left"
    ipod.choose("Search")
    ipod.clear()
    ipod.type("zzz")
    time.sleep(1.5)
    assert ipod.screen == "typing" and ipod.count == 1, "nothing found is no alert"
    ipod.clear()
    ipod.type("album")
    ipod.choose("Album 0002")
    ipod.wait(lambda: ipod.screen == "titles" and ipod.count == 4, 10, "the album")


def test_artwork_arrives_whole(ipod, pair, music):
    from PIL import Image

    add_server(pair, music)
    ipod.open_library()
    ipod.choose("Cover Flow")
    ipod.wait(lambda: ipod.count == 300 and not ipod.changing, 10, "the albums")
    library = pair.hub.servers.current
    for index in (0, 7):
        ipod.wheel(index - ipod.selected)
        wanted = pair.call(pair.hub.art.get(library.art(f"al-{index}"), ids.ArtSize.COVER))
        expected = Image.frombytes("RGB", (128, 128), ipod._rgb(wanted)).tobytes()
        ipod.wait(lambda: ipod.cover(index) and ipod.cover(index).tobytes() == expected, 15,
                  "the cover, pixel for pixel")


def test_a_server_that_is_away(ipod, pair, music):
    add_server(pair, music)
    music.offline = True
    pair.call(pair.hub.servers.libraries.popitem()[1].client.close())
    ipod.open_entry("Mornye")
    ipod.wait_screen("covers")
    ipod.choose("127.0.0.1")
    ipod.wait_screen("alert", 30)
    assert ipod.message[0] == "No Internet Connection"
    music.offline = False
    ipod.key(CENTER)
    ipod.wait(lambda: ipod.screen == "covers" and "Offline" in ipod.row(0)[1], 5, "the row that says so")
    ipod.key(CENTER)
    ipod.wait_screen("menu", 20)


def test_token_refused_falls_back_to_the_password(pair):
    server = servers.MusicServer(albums=2, token_auth=False)
    runner, port = pair.call(servers.serve(server.app()))
    library = pair.call(pair.hub.servers.add(0, f"127.0.0.1:{port}", servers.USER, servers.PASSWORD))
    assert library.client.auth == "password"
    pair.call(runner.cleanup())


def test_webdav_folders(ipod, pair):
    server = servers.WebDavServer()
    runner, port = pair.call(servers.serve(server.app()))
    library = pair.call(pair.hub.servers.add(1, f"http://127.0.0.1:{port}/dav/", servers.USER, servers.PASSWORD))
    total, rows = pair.call(library.root().rows(0, 10))
    assert [r.title for r in rows] == ["Live", "Losse track"]
    _, songs = pair.call(rows[0].item.rows(0, 10))
    assert [s.title for s in songs] == ["Opening", "Tweede"] and songs[0].art
    pair.call(runner.cleanup())


def test_remove_a_server_from_its_menu(ipod, pair, music):
    add_server(pair, music)
    assert len(pair.hub.servers.saved) == 1
    pair.call(pair.hub.servers.remove(next(iter(pair.hub.servers.saved))))
    assert not pair.hub.servers.saved and len(pair.hub.servers.rows()) == 1


# The connection

def test_the_cable_comes_out_and_in_again(ipod, pair):
    ipod.plug(False)
    ipod.wait(lambda: not pair.hub.link.connected, 10, "a disconnect")
    ipod.open_entry("Wireless")
    ipod.choose("Wi-Fi")
    assert ipod.rows() == []
    ipod.home()
    ipod.wait(lambda: ipod.lib.sim_held() <= PLAYER_COVERS, 3, "all other memory back")
    pair.call(pair._end())
    pair.connect()


def test_the_service_restarts_under_the_ipod(ipod, pair, tmp_path):
    pair.close()
    again = Pair(ipod, tmp_path)
    again.connect()
    ipod.open_entry("Wireless")
    ipod.choose("Wi-Fi")
    ipod.wait(lambda: any(r[0] == "Thuis" for r in ipod.rows()), 10, "networks after the restart")
    pair.hub, pair.loop, pair.running, pair.close = again.hub, again.loop, again.running, again.close


def fill_the_inbox(ipod):
    before = ipod.control(0xA1, ids.REQUEST_INFO, 0, 0, 8)[1]
    with ipod.lock:  # the UI task stands still
        sent = 0
        message = protocol.encode(ids.Evt.LIST_CHANGED, protocol.Writer().u32(999).raw(bytes(900)).data)
        while True:
            results = [ipod.control(0x21, ids.REQUEST_SEND, v, 0, len(d), d)[0]
                       for v, d in protocol.segments(message)]
            if results[-1] < 0:
                break
            assert not any(results)
            sent += 1
    assert sent == 8
    last = list(protocol.segments(message))[-1]
    ipod.wait(lambda: ipod.control(0x21, ids.REQUEST_SEND, last[0], 0, len(last[1]), last[1])[0] >= 0,
              5, "room again")
    after = ipod.control(0xA1, ids.REQUEST_INFO, 0, 0, 8)[1]
    assert before[4:] == after[4:], "a stall for room is no error"


def test_a_full_inbox_stalls_and_nothing_is_lost(ipod, pair):
    with pair.hub.link.device.lock:  # the service keeps quiet meanwhile
        fill_the_inbox(ipod)


def test_nonsense_does_not_crash_the_ipod(ipod, pair):
    import random

    chance = random.Random(7)
    for _ in range(3000):
        kind = chance.choice([*map(int, ids.Evt), chance.randrange(256)])
        payload = chance.randbytes(chance.randrange(0, 200))
        for value, data in protocol.segments(protocol.encode(kind, payload)):
            ipod.control(0x21, ids.REQUEST_SEND, value, 0, len(data), data)
    for _ in range(500):
        ipod.control(chance.choice([0x21, 0xA1]), chance.randrange(6), chance.randrange(65536),
                     chance.choice([0, 1, 2, 0x101, 0x201]), chance.randrange(65), chance.randbytes(64))
    ipod.home()
    ipod.open_entry("Wireless")
    assert ipod.screen in ("wireless", "alert")
    ipod.home()


def test_the_strip_of_letters_edits(ipod, pair):
    ipod.open_entry("Wireless")
    ipod.choose("Wi-Fi")
    ipod.choose("Other Network")
    ipod.type("Mijn-Net_5G {x}")
    assert ipod.typed == "Mijn-Net_5G {x}"
    for _ in range(4):
        ipod.key(PREVIOUS)
    assert ipod.typed == "Mijn-Net_5G"
    ipod.accept()
    ipod.wait(lambda: ipod.screen == "typing" and ipod.title == "Password", 5, "the password field")
    ipod.type("Ab1")
    assert ipod.typed == "\u2022\u20221", "a password shows its last character for a moment"
    ipod.wait(lambda: ipod.typed == "\u2022" * 3, 3, "a hidden password")
    ipod.choose("Show Password")
    assert ipod.typed == "Ab1"
    ipod.choose("Done")
    ipod.wait_screen("alert")
    assert ipod.message[0] == "Not Found"


def test_every_character_can_be_typed(ipod, pair):
    import string

    everything = "".join(sorted(set(string.printable) - set(string.whitespace))) + " "
    ipod.open_entry("Wireless")
    ipod.choose("Wi-Fi")
    ipod.choose("Other Network")
    steps, presses = ipod.type(everything)
    assert ipod.typed == everything
    print(f"{len(everything)} characters, {steps} steps of the wheel, {presses} presses")


def test_the_covers_follow_the_wheel(ipod, pair, music):
    """Only what the wheel rests on is fetched, and it is the right one."""
    add_server(pair, music)
    ipod.open_library()
    ipod.choose("Cover Flow")
    ipod.wait(lambda: ipod.count == 300 and not ipod.changing, 10, "the albums")
    ipod.wait(lambda: ipod.cover(0), 10, "the first picture")
    library = pair.hub.servers.current
    time.sleep(1)
    music.calls.clear()
    for steps in (1, 3, -2, 40, -5, 200, -100):
        ipod.wheel(steps)
        time.sleep(0.05)
    index = ipod.selected
    wanted = pair.call(pair.hub.art.get(library.art(f"al-{index}"), ids.ArtSize.COVER))
    ipod.wait(lambda: ipod.cover(index), 10, "the cover in the middle")
    from PIL import Image

    assert ipod.cover(index).tobytes() == Image.frombytes("RGB", (128, 128), ipod._rgb(wanted)).tobytes()
    assert music.calls.count("getCoverArt") <= 12, "the covers that flew by were left alone"


def test_leaving_everything_gives_all_memory_back(ipod, pair, music):
    add_server(pair, music)
    time.sleep(2)

    def visit():
        ipod.open_library()
        ipod.choose("Albums")
        ipod.wait(lambda: ipod.row_picture(1)[0], 10, "a cover beside a row")
        ipod.key(MENU)
        ipod.choose("Search")
        ipod.type("aurora")
        ipod.wait(lambda: ipod.count > 2, 10, "results")
        ipod.key(MENU)
        ipod.key(MENU)
        ipod.wait(lambda: ipod.screen == "menu", 5, "the library")
        ipod.choose("Cover Flow")
        ipod.wait(lambda: ipod.count == 300 and not ipod.changing, 10, "the albums")
        ipod.wheel(20)
        time.sleep(0.3)
        ipod.wait(lambda: ipod.turned or (ipod.key(CENTER), time.sleep(0.2))[1], 15, "an album")
        ipod.home()
        time.sleep(1.7)
        return ipod.lib.sim_held(), ipod.lib.sim_allocations()

    held, count = ipod.lib.sim_held(), ipod.lib.sim_allocations()
    for _ in range(3):
        assert visit() == (held, count)


def test_no_memory_is_no_crash(ipod, pair, music):
    add_server(pair, music)
    try:
        for n in range(16):
            ipod.lib.sim_fail_after(n)
            ipod.open_entry("Mornye")
            for _ in range(8):
                if ipod.screen:
                    ipod.picture()
                    ipod.key(CENTER)
                time.sleep(0.05)
            ipod.home()
    finally:
        ipod.lib.sim_fail_after(-1)


def test_an_impatient_double_press_leaves_one_screen(ipod, pair, music):
    add_server(pair, music)
    ipod.open_library()
    ipod.choose("Songs")
    ipod.wait(lambda: ipod.row(0)[0] == "Song 1 of 0000", 10, "the songs")
    music.delay = 0.6
    with ipod.lock:
        depth = ipod.lib.sim_depth()
        ipod.choose_context("Browse Artist")
        ipod.choose_context("Browse Artist")
    ipod.wait(lambda: ipod.title == "Aurora Field", 10, "the artist")
    time.sleep(1)
    assert ipod.lib.sim_depth() == depth + 1


# Now Playing

@pytest.fixture
def playing(ipod, pair, music):
    """The third album, its first song chosen in Albums."""
    if not shutil.which("mpv"):
        pytest.skip("Mornye's player is mpv")
    add_server(pair, music)
    ipod.open_library()
    ipod.choose("Albums")
    ipod.choose("Album 0002")
    ipod.wait(lambda: ipod.screen == "titles" and ipod.count == 4, 10, "the album")
    ipod.choose("Song 1 of 0002")
    ipod.wait_screen("now")
    yield pair.hub.player
    pair.call(pair.hub.player.stop())


def test_now_playing_is_told_of_the_song(ipod, pair, playing):
    assert ipod.now.title == "Song 1 of 0002", "at once, before the server has answered"
    ipod.wait(lambda: ipod.now.playing and ipod.now.length == 8000, 15, "the song")
    assert ipod.now[1:4] == ("Copper Lake", "Album 0002", "1 of 4")
    ipod.wait(lambda: ipod.cover(), 10, "its cover")
    ipod.wait(lambda: ipod.now.position > 1000, 10, "the time")
    ipod.key(NEXT)
    ipod.wait(lambda: ipod.now.title == "Song 2 of 0002" and ipod.now.place == "2 of 4", 10, "the next song")
    ipod.key(PLAY)
    assert not ipod.now.playing, "shown at once"
    ipod.wait(lambda: playing.state.name == "PAUSED", 5, "the pause")
    ipod.key(PLAY)
    ipod.wait(lambda: playing.state.name == "PLAYING", 5, "the song again")
    ipod.key(MENU)
    assert ipod.screen == "titles"
    ipod.wait(lambda: ipod.row(1)[2], 5, "the speaker beside the song that plays")
    assert not ipod.row(0)[2]
    ipods_song(ipod, 1)
    try:
        ipod.wait(lambda: not ipod.row(1)[2], 10, "no speaker while a song of the iPod's own plays")
    finally:
        ipods_song(ipod, 0)


def test_a_cover_comes_back(ipod, playing):
    """Two are kept. The one not shown may be the one a song wants."""
    def cover_of(album):
        if ipod.screen != "now":
            ipod.choose(f"Album {album}")
            ipod.wait(lambda: ipod.screen == "titles" and ipod.count == 4, 10, "the album")
            ipod.choose(f"Song 1 of {album}")
        ipod.wait(lambda: ipod.now.title == f"Song 1 of {album}" and ipod.cover(), 10, f"the cover of {album}")
        picture = ipod.cover().tobytes()
        ipod.key(MENU)
        ipod.key(MENU)
        return picture

    first, second = cover_of("0002"), cover_of("0003")
    assert first != second
    assert cover_of("0002") == first
    assert cover_of("0003") == second


def test_the_wheel_moves_the_song_and_shuffles(ipod, pair, playing):
    ipod.wait(lambda: ipod.now.playing and ipod.now.length == 8000, 15, "the song")
    ipod.key(CENTER)
    ipod.wheel(38)  # of the sixty steps of the bar
    ipod.key(CENTER)
    ipod.wait(lambda: playing.position.now() > 4500, 5, "the place in the song")
    ipod.wheel(1)
    ipod.wait(lambda: playing.shuffle == ids.Shuffle.SONGS and ipod.now.shuffle == ids.Shuffle.SONGS, 5, "Shuffle: Songs")
    ipod.wheel(-1)
    ipod.wait(lambda: playing.shuffle == ids.Shuffle.OFF, 5, "Shuffle: Off")
    assert [t.title for t in playing.queue] == [f"Song {n} of 0002" for n in range(1, 5)]


def test_choosing_the_song_that_plays_does_not_begin_it_again(ipod, pair, playing):
    """As in Apple's lists."""
    ipod.wait(lambda: ipod.now.playing and ipod.now.position > 2000, 15, "two seconds of the song")
    ipod.key(MENU)
    ipod.choose("Song 1 of 0002")
    ipod.wait_screen("now")
    time.sleep(1)
    assert ipod.now.position > 2900


def test_up_next_and_a_jump(ipod, pair, playing):
    ipod.wait(lambda: ipod.now.playing, 15, "the song")
    ipod.open_entry("Up Next")
    ipod.wait(lambda: ipod.count == 4 and ipod.row(3)[0] == "Song 4 of 0002", 10, "the queue")
    ipod.choose("Song 3 of 0002")
    ipod.wait_screen("now")
    ipod.wait(lambda: playing.track.title == "Song 3 of 0002" and ipod.now.place == "3 of 4", 10, "the third song")
    ipod.key(MENU)
    ipod.wait(lambda: ipod.count == 2 and ipod.row(0)[0] == "Song 3 of 0002", 10, "what is left")


def test_a_long_list_is_queued_whole(ipod, pair, music, playing):
    """The song begins with those around it; the others follow it in."""
    ipod.home()
    ipod.open_library()
    ipod.choose("Songs")
    ipod.wait(lambda: ipod.count == 1200, 10, "1200 songs")
    ipod.wheel(500)
    ipod.wait(lambda: ipod.row(500)[0] == "Song 1 of 0125", 10, "the row")
    ipod.key(CENTER)
    ipod.wait(lambda: ipod.now.place == "501 of 1200", 10, "the whole list")
    ipod.wait(lambda: len(playing.queue) == 1200 and playing.index == 500, 10, "the whole queue")
    assert playing.track.title == "Song 1 of 0125"


def test_the_ipods_shuffle_counts_for_the_next_song(ipod, pair, playing):
    import ctypes

    shuffle = ctypes.c_uint32.in_dll(ipod.lib, "simulated_shuffle")
    shuffle.value = ids.Shuffle.SONGS
    try:
        ipod.key(MENU)
        ipod.choose("Song 2 of 0002")
        ipod.wait(lambda: playing.shuffle == ids.Shuffle.SONGS and playing.track.title == "Song 2 of 0002", 10, "Shuffle")
        ipod.wait(lambda: ipod.now.place == "1 of 4", 5, "its place")
    finally:
        shuffle.value = 0


def test_a_song_that_does_not_play_says_why(ipod, pair, music, playing):
    ipod.wait(lambda: ipod.now.playing, 15, "the song")
    ipod.home()
    ipod.open_library()
    ipod.choose("Playlists")
    ipod.choose("Onderweg")
    ipod.wait(lambda: ipod.row(1)[0] == "Song 1 of 0001", 10, "the playlist")
    music.offline = True
    ipod.choose("Song 1 of 0001")
    ipod.wait_screen("alert", 30)
    music.offline = False


def test_buttons_pressed_faster_than_a_song_can_start(ipod, pair, playing):
    """Next went astray while the song was still being found, and Play after a
    pause became another pause."""
    ipod.key(NEXT)
    ipod.key(NEXT)
    ipod.wait(lambda: ipod.now.title == "Song 3 of 0002" and playing.state.name == "PLAYING", 10, "the third song")
    for _ in range(4):
        ipod.key(PLAY)
        time.sleep(0.05)
    time.sleep(1.5)
    assert playing.state.name == "PLAYING" and ipod.now.playing
    ipod.key(PLAY)
    ipod.wait(lambda: playing.state.name == "PAUSED", 5, "the pause")
    time.sleep(1.6)
    assert not ipod.now.playing


def test_a_long_pause_keeps_the_place(ipod, pair, playing):
    ipod.wait(lambda: playing.position.now() > 3000, 15, "some seconds of the song")
    ipod.key(PLAY)
    ipod.wait(lambda: playing.paused, 5, "the pause")
    at_pause = playing.position.now()
    pair.call(playing.close())  # as after two minutes
    time.sleep(1)
    ipod.key(PLAY)
    ipod.wait(lambda: playing.playing and not playing.paused, 10, "the music again")
    assert at_pause - 500 < playing.position.now() < at_pause + 2500


def test_a_long_pause_far_into_a_long_song(ipod, pair, music):
    """The next mpv numbers its files from one again: it once took the song
    for one that had sounded already, and began it anew."""
    if not shutil.which("mpv"):
        pytest.skip("Mornye's player is mpv")
    music.seconds = 60
    add_server(pair, music)
    player = pair.hub.player
    node = pair.hub.servers.current.songs()
    tracks = [row.item for row in pair.call(node.rows(0, 2))[1]]
    pair.hub.active = player
    pair.call(player.play(tracks, 0))
    ipod.wait(lambda: player.position.now() > 500, 15, "the song")
    pair.call(player.seek(40000))
    ipod.wait(lambda: player.position.now() > 40000, 10, "its last part")
    pair.call(player.pause(True))
    ipod.wait(lambda: player.paused, 5, "the pause")
    pair.call(player.close())
    pair.call(player.pause(False))
    ipod.wait(lambda: player.playing and not player.paused, 15, "the music again")
    time.sleep(1.5)
    assert 40500 < player.position.now() < 45000
    pair.call(player.stop())


def test_a_player_that_starts_slowly(ipod, pair, music, monkeypatch):
    """From a slow card it takes longer than the iPod waits. It was then told
    that nothing plays, and closed Now Playing just before the song began."""
    if not shutil.which("mpv"):
        pytest.skip("Mornye's player is mpv")
    player, start = pair.hub.player, player_module.Mpv.start

    async def slowly(mpv):
        await asyncio.sleep(12)
        await start(mpv)

    monkeypatch.setattr(player_module.Mpv, "start", slowly)
    add_server(pair, music)
    ipod.open_library()
    ipod.choose("Albums")
    ipod.choose("Album 0002")
    ipod.choose("Song 1 of 0002")
    ipod.wait_screen("now")
    ipod.wait(lambda: player.position.now() > 1000, 25, "the song")
    assert ipod.screen == "now" and ipod.now.playing
    pair.call(player.stop())


def test_another_song_after_a_long_pause(ipod, pair, playing):
    """mpv has quit by then. The next one is idle when it starts, and that
    once emptied the queue of the song that was just chosen."""
    ipod.wait(lambda: playing.state.name == "PLAYING", 15, "the song")
    ipod.key(PLAY)
    ipod.wait(lambda: playing.state.name == "PAUSED", 5, "the pause")
    pair.call(playing.close())
    ipod.key(MENU)
    ipod.choose("Song 3 of 0002")
    ipod.wait(lambda: playing.state.name == "PLAYING" and ipod.now.title == "Song 3 of 0002", 15, "the other song")


def test_a_container_has_a_name_too():
    from ipodlink.mornye.servers import readable

    assert readable("abd1fe492793") == "Mornye" and readable("PC-van-Ann") == "PC-van-Ann"


def test_what_stands_under_the_pictures(ipod, pair, music):
    """The server and the account, and not the name of the Raspberry Pi."""
    ipod.open_entry("Music Services")
    ipod.wait(lambda: ipod.caption == "Not Signed In", 5, "no account")
    ipod.wheel(1)
    assert ipod.caption == "Add a Server"
    ipod.home()
    add_server(pair, music)
    ipod.open_entry("Music Services")
    ipod.wheel(1)
    ipod.wait(lambda: ipod.caption == "127.0.0.1", 5, "the server")
    ipod.home()
    ipod.open_library()
    ipod.wait(lambda: ipod.caption.endswith(" Songs"), 5, "how much is in it")


def test_nothing_left_to_play_closes_now_playing(ipod, pair, music, playing):
    ipod.wait(lambda: ipod.now.playing, 15, "the song")
    for _ in range(3):
        title = ipod.now.title
        ipod.key(NEXT)
        ipod.wait(lambda: ipod.now.title != title and ipod.now.playing, 10, "the next")
    ipod.key(NEXT)
    ipod.wait(lambda: ipod.screen == "titles" and not ipod.lib.sim_now_ours(), 15, "the end of the album")


# What the Raspberry Pi numbers

def test_a_service_that_starts_afresh_leads_back_to_the_main_menu(ipod, pair, music, tmp_path):
    """The numbers of the lists that are open mean nothing to the new one."""
    add_server(pair, music)
    ipod.open_library()
    ipod.choose("Albums")
    ipod.wait(lambda: ipod.row(1)[0] == "Album 0000", 10, "the albums")
    pair.close()
    again = Pair(ipod, tmp_path)
    again.running = again.call(again._begin())
    ipod.wait(lambda: ipod.screen == "", 20, "the Main Menu")
    ipod.open_library()
    assert ipod.count == 9
    pair.hub, pair.loop, pair.running, pair.close = again.hub, again.loop, again.running, again.close


def test_characters_that_apple_has_not_made_yet(ipod, pair, music):
    """Apple's fonts hold the characters of the iPod's own songs. Others are
    asked for when a title brings them."""
    title = "\u591c\u306e\u97f3\u697d"
    music.albums[0]["name"] = title
    add_server(pair, music)
    ipod.open_library()
    ipod.choose("Albums")
    ipod.wait(lambda: ipod.row(1)[0] == title, 10, "the album")
    ipod.wait(lambda: set(title) <= set(ipod.lib.sim_glyphs().decode(errors="replace")), 5, "its characters")
