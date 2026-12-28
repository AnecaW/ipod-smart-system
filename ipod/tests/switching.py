#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Changes between the sources of an iPod over and over by its own menus, and
looks each time whether Now Playing shows the one that plays:

    switching.py ROUNDS NAME~TEXT=ROW/ROW/...  NAME~TEXT=ROW/ROW/...

A source is the way to a song from the main menu, "_" for a space, "#2" for the
second row of a list without a name to go by. --stay=600 lets every song play
on for ten minutes and looks once more: Spotify counts how often it is asked.
--do=pause does the same thing in every round instead of one by chance. TEXT is
what Now Playing shows for every song of that source and for none of the others.
A reading without a word leaves a picture, empty-N.png. The iPod needs USB Debug.
Runs as root beside ipod_remote.py; a rehearsal can hand over a socket with
--thumb."""

import random
import sys
import time
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parents[2] / "scripts"), str(Path(__file__).resolve().parent)]


def playing(ipod):
    """The texts of Now Playing: title, artist, album and what is under them. A
    redraw of the bar alone brings none of them."""
    for _ in range(10):
        texts = [text for top, left, _, text in ipod.text() if top > 15 and left >= 150]
        if texts:
            return texts
        time.sleep(0.5)
    return []


def go(ipod, way):
    ipod.press("menu", 1.0)
    time.sleep(1.2)
    for row in way.split("/"):
        if row.startswith("#"):
            ipod.scroll(4 * (int(row[1:]) - 1)) if row != "#1" else None
            time.sleep(0.3)
            ipod.press("select")
        else:
            ipod.to(row.replace("_", " "))
        time.sleep(2.5)
        for _ in range(12):  # a list from the network takes its time
            texts = [text for *_, text in ipod.text()]
            if texts and not any(text.startswith(("Loading", "Laden")) for text in texts):
                break
            time.sleep(1)


def soak(ipod, rounds, sources, say=print, seed=1, stay=0, only=None):
    chance = random.Random(seed)
    names, bad, last = list(sources), 0, None
    for count in range(1, rounds + 1):
        source = chance.choice([n for n in names if n != last])
        last = source
        name, _, sign = source.partition("~")
        go(ipod, sources[source])
        time.sleep(4)
        shown = playing(ipod)
        did = only or chance.choice(["nothing", "pause", "next", "leave"])
        if did == "pause":
            ipod.press("play")
            time.sleep(1)
            ipod.press("play")
        elif did == "next":
            ipod.press("next")
        elif did == "leave":
            time.sleep(1)
            ipod.press("menu", 1.0)
            time.sleep(1.5)
            ipod.to("Now Playing")
        time.sleep(3)
        again = playing(ipod)
        seen = [shown, again]
        if stay:
            time.sleep(stay)
            for _ in range(2):  # the first only wakes the screen
                ipod.press("menu", 1.0)
                time.sleep(1.5)
            ipod.to("Now Playing")
            time.sleep(2)
            seen.append(playing(ipod))
            again = seen[-1]
        if not all(seen):
            ipod.picture().save(f"empty-{count}.png")
            later = playing(ipod)
            say(f"    nothing to read; then {later}", flush=True)
        right = all(any(sign.replace("_", " ") in text for text in texts) for texts in seen)
        bad += not right
        say(f"{count:3} {name:8} {did:8} {'ok ' if right else 'BAD'} {shown[:2]} -> {again}", flush=True)
    say(f"{rounds} changes, {bad} wrong", flush=True)
    return bad


if __name__ == "__main__":
    from ipod_remote import Ipod

    given = [part for part in sys.argv[1:] if not part.startswith("--")]
    options = dict(part[2:].split("=", 1) for part in sys.argv[1:] if part.startswith("--"))
    sys.exit(soak(Ipod(), int(given[0]), dict(part.split("=", 1) for part in given[1:]),
                  stay=int(options.get("stay", 0)), only=options.get("do")) > 0)
