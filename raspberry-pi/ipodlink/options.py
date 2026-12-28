# SPDX-License-Identifier: GPL-3.0-only
"""The settings the iPod shows for the music services. Like Apple's: a name
with its value beside it, and Select goes to the next value."""

import asyncio
import logging
import os
from pathlib import Path

from .language import Text as T
from .model import Row
from .protocol_ids import RowKind

log = logging.getLogger("ipodlink.options")
COVERS = ((True, T("On")), (False, T("Off")))
STREAMING = ((0, T("Original")), (320, "320 kbps"), (192, "192 kbps"), (128, "128 kbps"))
# Off is the song as it was made, at full scale. The others turn loud songs down.
LEVELS = (("off", T("Off")), ("quiet", T("Quiet")), ("normal", T("Normal")), ("loud", T("Loud")),
          ("", T("Automatic")))
BLUETOOTH = (("standard", T("Standard")), ("best", T("Best")))
# What WirePlumber may agree on with headphones, the first they know wins.
CODECS = {"standard": "aac aptx sbc", "best": "ldac aptx_hd aac aptx sbc_xq sbc"}
FRAGMENT = """# SPDX-License-Identifier: GPL-3.0-only
# Written by ipodlink: Bluetooth Quality on the iPod.
monitor.bluez.properties = {
  bluez5.codecs = [ %s ]
}
"""


class Options:
    def __init__(self, vault):
        self.vault = vault
        self.on_change = {}  # a coroutine function by the name of a setting
        self.downloads = None  # what is kept here, a downloads.Downloads

    def value(self, name, choices):
        value = self.vault.get(name, choices[0][0])
        return value if value in dict(choices) else choices[0][0]

    @property
    def covers(self):
        return self.value("covers", COVERS)

    @property
    def streaming(self):
        """The most kbps of a song from a server; 0 is the file as it is."""
        return self.value("streaming", STREAMING)

    @property
    def level(self):
        return self.value("spotify_level", LEVELS)

    @property
    def bluetooth(self):
        return self.value("bluetooth_quality", BLUETOOTH)

    def _row(self, title, name, choices):
        async def next_one():
            values = [value for value, _ in choices]
            new = values[(values.index(self.value(name, choices)) + 1) % len(values)]
            self.vault.set(name, new)
            if name in self.on_change:
                await self.on_change[name]()

        return Row(RowKind.SETTING, title, dict(choices)[self.value(name, choices)], next_one)

    def shared_rows(self):
        return [self._row(T("Bluetooth Quality"), "bluetooth_quality", BLUETOOTH),
                self._row(T("Artwork in Lists"), "covers", COVERS)]

    def mornye_rows(self):
        rows = [self._row(T("Streaming Quality"), "streaming", STREAMING), *self.shared_rows()]
        if self.downloads and self.downloads.songs:
            rows.append(Row(RowKind.CLEAR, T("Remove Downloads"), self.downloads.size(), ("downloads",)))
        return rows

    def downloads_row(self):
        """The way to what is kept here, once there is something."""
        if not self.downloads or not self.downloads.songs:
            return []
        return [Row(RowKind.NODE, T("Downloads"), self.downloads.summary(), self.downloads.node())]

    def spotify_rows(self):
        return [self._row(T("Volume Level"), "spotify_level", LEVELS), *self.shared_rows()]


async def set_codecs(quality, folder=None):
    """True when headphones have to be connected anew. WirePlumber reads which
    codecs it may offer when it starts."""
    folder = folder or Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    path = Path(folder, "wireplumber/wireplumber.conf.d/60-bluetooth-quality.conf")
    wanted = FRAGMENT % CODECS[quality]
    if path.exists() and path.read_text(encoding="utf-8") == wanted:
        return False
    if not path.parent.exists():
        return False  # not a Raspberry Pi that install.sh prepared
    path.write_text(wanted, encoding="utf-8")
    process = await asyncio.create_subprocess_exec("systemctl", "--user", "restart", "wireplumber")
    if await process.wait():
        log.warning("WirePlumber did not restart")
    return True
