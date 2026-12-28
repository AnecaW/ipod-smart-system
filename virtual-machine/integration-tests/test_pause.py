# SPDX-License-Identifier: GPL-3.0-only
"""A pause so long that mpv has left."""

import time

from conftest import vm
from ipod_sim import PLAY
from test_music import album, expected, heard, open_album, pitch, wait_for_song  # noqa: F401


def test_music_goes_on_where_it_was_paused(album, music):  # noqa: F811
    """The song is its own clock here: 20 seconds long, so a start from the
    top would leave the next song more than 16 seconds away."""
    ipod = album.ipod
    open_album(ipod, "Album 0007")
    ipod.choose("Song 1 of 0007")
    wait_for_song(ipod, "so-7-0")
    time.sleep(9)
    ipod.key(PLAY)
    time.sleep(2)
    vm("pkill -u ipodlink mpv")
    time.sleep(2)
    ipod.key(PLAY)
    wait_for_song(ipod, "so-7-0", 30)
    took = wait_for_song(ipod, "so-7-1", 20)
    print(f"the next song came {took:.1f} s later")
    assert took < 14


def test_music_goes_on_when_mpv_fails(album, music):  # noqa: F811
    ipod = album.ipod
    open_album(ipod, "Album 0008")
    ipod.choose("Song 1 of 0008")
    wait_for_song(ipod, "so-8-0")
    time.sleep(8)
    vm("pkill -KILL -u ipodlink mpv")
    time.sleep(2)
    wait_for_song(ipod, "so-8-0", 30)
    assert wait_for_song(ipod, "so-8-1", 20) < 15, "it did not start again from the top"
