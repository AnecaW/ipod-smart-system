# SPDX-License-Identifier: GPL-3.0-only
"""An mpv that does not come up: slow cards make it late, and a broken one
never answers. Neither may stay behind."""

import asyncio
import os
import shutil
import time
import wave
from types import SimpleNamespace

import pytest

from ipodlink import player
from ipodlink.model import Track
from ipodlink.protocol_ids import PlayState


def replace_mpv(tmp_path, monkeypatch, script):
    program = tmp_path / "mpv"
    program.write_text(f"#!/bin/sh\n{script}\n")
    program.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")


def start(tmp_path, monkeypatch, script, patience):
    replace_mpv(tmp_path, monkeypatch, script)
    monkeypatch.setattr(player, "START_S", patience)

    async def run():
        mpv = player.Mpv(str(tmp_path / "socket"), [])
        with pytest.raises(RuntimeError):
            await mpv.start()
        return mpv.process.returncode

    begin = time.monotonic()
    return asyncio.run(run()), time.monotonic() - begin


def test_one_that_never_answers_is_stopped(tmp_path, monkeypatch):
    left, seconds = start(tmp_path, monkeypatch, "exec sleep 60", 0.5)
    assert left is not None
    assert 0.5 <= seconds < 5


def test_one_that_ends_is_not_waited_for(tmp_path, monkeypatch):
    left, seconds = start(tmp_path, monkeypatch, "exit 3", 30)
    assert left == 3
    assert seconds < 5


def test_a_pause_counts_while_it_starts(tmp_path, monkeypatch):
    """The headphones may go while mpv still comes from the card."""
    real = shutil.which("mpv")
    if not real:
        pytest.skip("Mornye's player is mpv")
    song = tmp_path / "song.wav"
    with wave.open(str(song), "wb") as file:
        file.setnchannels(2)
        file.setsampwidth(2)
        file.setframerate(44100)
        file.writeframes(bytes(4 * 44100 * 5))
    replace_mpv(tmp_path, monkeypatch, f'sleep 1\nexec {real} "$@"')
    monkeypatch.setattr(player.Player, "_url", lambda self, track: str(song))

    async def run():
        ours = player.Player(SimpleNamespace(prefetch=lambda *_: None), tmp_path, ["--ao=null"])
        playing = asyncio.ensure_future(ours.play([Track("one", "One", "", "", 5000)], 0))
        await asyncio.sleep(0.2)
        assert not ours.mpv
        await ours.pause(True)
        await playing
        await asyncio.sleep(1)
        paused = ours.state, ours.position.now()
        await ours.pause(False)
        await asyncio.sleep(1)
        resumed = ours.state
        await ours.close()
        return paused, resumed

    (state, position), resumed = asyncio.run(run())
    assert state == PlayState.PAUSED and position < 200
    assert resumed == PlayState.PLAYING
