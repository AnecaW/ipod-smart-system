# SPDX-License-Identifier: GPL-3.0-only
"""Every sentence the Raspberry Pi says has its Dutch, and only its own
sentences are translated."""

import re
from pathlib import Path

from ipodlink.language import DUTCH, Speaker, Text

FOLDER = Path(__file__).resolve().parents[1] / "ipodlink"


def test_nothing_is_missing():
    source = "\n".join(p.read_text("utf-8") for p in FOLDER.rglob("*.py") if p.name != "language.py")
    source = re.sub(r'"\s*\n\s*"', "", source)  # a sentence over two lines
    said = set(re.findall(r'\bT\("([^"]+)"', source))
    said |= set(re.findall(r'Problem\(\s*Result\.\w+,\s*"([^"]+)"\)', source))
    web_only = {"The sign-in was started somewhere else."}
    assert not said - set(DUTCH) - web_only
    assert len(said) > 60


def test_names_stay_as_they_are():
    dutch = Speaker("nl_NL")
    assert dutch.say("Songs") == "Songs", "an album may be called Songs"
    assert dutch.say(Text("Songs")) == "Nummers"
    assert dutch.say(Text.joined("nas.local", Text("Connected"), Text("%s Songs", 1200))) == (
        "nas.local, Verbonden, 1200 nummers")
    assert Speaker("ja_JP").say(Text("Songs")) == "Songs"
