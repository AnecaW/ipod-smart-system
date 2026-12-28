#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Compiles the extension's sources with sim.c into a shared object:
build.py SDK EXTENSIONS_REPOSITORY OUTPUT.so [--sanitize] [--arm64] [--dutch]

--arm64 builds it for a 64-bit Raspberry Pi with Zig (pip install ziglang)."""

import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
EXTENSION = HERE.parent / "extensions" / "wireless"
SOURCES = ["main.c", "link.c", "model.c", "browse.c", "lists.c", "wireless.c", "player.c", "flow.c",
           "typing.c", "glyphs.c", "sound.c", "code.c", "phone.c", "port.c", "platform.c"]
OWN = ["sim.c", "apple.c"]


def build(sdk, extensions, output, sanitize=False, arm64=False, dutch=False):
    sys.path.insert(0, str(Path(extensions) / "extensions" / "shared"))
    import testtext

    output = Path(output)
    work = output.parent / (output.stem + ".work")
    work.mkdir(parents=True, exist_ok=True)
    texts = EXTENSION
    if dutch:  # the texts of nl.toml in the place of the English ones
        texts = work / "dutch"
        shutil.copytree(EXTENSION, texts, dirs_exist_ok=True)
        words = (EXTENSION / "translations" / "nl.toml").read_text("utf-8")
        (texts / "translations" / "en.toml").write_text(words.split('["@manifest"]')[0], "utf-8")
    flags = ["-std=gnu11", "-g", "-O1", "-fPIC", "-fno-builtin", "-shared", "-Wall",
             "-Wno-pointer-to-int-cast", "-Wno-int-to-pointer-cast", "-Wno-unknown-pragmas",
             "-Wno-int-conversion", "-Wno-address", f"-I{sdk}", f"-I{HERE.parent / 'protocol'}", f"-I{EXTENSION}",
             *testtext.flags(sdk, texts, work)]
    if dutch:
        flags += ['-DSIM_LOCALE="nl_NL"']
    if sanitize:
        flags += ["-fsanitize=address,undefined", "-fno-sanitize=alignment"]
    # rv_libc's memcpy and friends would replace the C library's for the
    # whole process; the simulator gives them names of their own.
    renames = [f"-D{n}=sim_{n}" for n in ("memcpy", "memmove", "memset", "memcmp", "strlen", "strcmp")]
    cc = ["cc"]
    if arm64:
        cc = [sys.executable, "-m", "ziglang", "cc", "-target", "aarch64-linux-gnu.2.36"]
        flags += ["-fno-sanitize=all", "-D_FORTIFY_SOURCE=0", "-Wno-everything"]
    objects = []
    for source in [*(EXTENSION / s for s in SOURCES), Path(sdk) / "rv_canvas.c",
                   Path(sdk) / "rv_libc.c", *(HERE / s for s in OWN)]:
        target = work / (source.stem + ".o")
        extra = [] if source.name in OWN else renames
        command = [*cc, *[f for f in flags if f != "-shared"], *extra, "-c", str(source), "-o", str(target)]
        subprocess.run(command, check=True)
        objects.append(str(target))
    link = [*cc, "-shared", "-o", str(output), *objects]
    if sanitize:
        link += ["-fsanitize=address,undefined"]
    subprocess.run(link, check=True)
    return output


if __name__ == "__main__":
    arguments = [a for a in sys.argv[1:] if not a.startswith("-")]
    print(build(*arguments, sanitize="--sanitize" in sys.argv, arm64="--arm64" in sys.argv,
                dutch="--dutch" in sys.argv))
