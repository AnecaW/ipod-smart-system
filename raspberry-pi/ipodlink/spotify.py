# SPDX-License-Identifier: GPL-3.0-only
"""Spotify by its official ways alone, which are three separate things:

- metadata and lists: the Web API, with the listener's own client id;
- the account: OAuth with PKCE for the Web API, and Spotify Connect for
  Soloist, each approved by the listener on a phone;
- sound: Soloist, Spotify's own headless player for personal use. It is not
  part of this project and may not be passed on: the listener downloads it
  and makes a key. It needs Premium.

A song plays on this iPod, or on another Connect device when the listener
chose that one under Play On. Without Soloist the lists still work, and a song
says what is missing instead of starting in another room. No stream is read,
decoded or kept by this code."""

import asyncio
import base64
import functools
import hashlib
import json
import logging
import platform
import secrets
import shutil
import tarfile
import time
from pathlib import Path
from urllib.parse import quote, urlencode

import aiohttp

from .language import Text as T
from .model import Art, Node, OnceNode, PagedNode, Problem, Row, StaticNode, Track, length
from .options import Options
from .player import Position
from .protocol_ids import Look, PlayState, Repeat, Result, RowFlag, RowKind, Service, Shuffle
from .sorting import Sorted

log = logging.getLogger("ipodlink.spotify")
API = "https://api.spotify.com/v1"
ACCOUNTS = "https://accounts.spotify.com"
SCOPES = ("user-read-playback-state user-modify-playback-state user-read-recently-played "
          "user-top-read user-library-read user-follow-read playlist-read-private "
          "playlist-read-collaborative user-library-modify playlist-modify-private "
          "playlist-modify-public")
SEARCH_MAX = 10  # the Personal tier's limit since February 2026
AT_ONCE = 100  # songs given to Spotify when there is no album or playlist to name
IDLE_S = 600  # so long Soloist runs on without an iPod
READY_S = 12  # its start, with the session of last time
MODES_S = 5  # after a start, until Shuffle and Repeat are those of the new list
BUILDS = {"aarch64": "soloist_release_arm64.tar.gz", "x86_64": "soloist_release_x86_64.tar.gz"}
RENEW_S = 86400  # between two tries for a newer build of it
WAIT_MAX_S = 7 * 86400  # Spotify may ask for so long a pause; a clock that was wrong may not
DEVICE_S = 6  # until Spotify's servers know the iPod as a device


class Kept:
    """Spotify's last answers about lists. It counts how often a personal app
    asks and then refuses for hours: a list that was just open is not asked for
    again, and an old one stands in while Spotify refuses or is out of reach."""

    FRESH_S, PLAYLISTS_S, FILES = 600, 3600, 500  # Spotify counts the list of playlists most strictly
    LISTS = ("/me/tracks", "/me/playlists", "/me/albums", "/me/following", "/me/top/", "/playlists/", "/albums/",
             "/artists/")
    LEFT_OUT = {"available_markets", "external_urls", "external_ids", "href", "preview_url", "followers",
                "added_by", "copyrights", "popularity", "genres", "video_thumbnail", "primary_color"}

    def __init__(self, folder):
        self.folder, self.changed = folder and Path(folder), 0.0

    def _file(self, path, query):
        if not self.folder or not path.startswith(self.LISTS):
            return None
        return self.folder / hashlib.sha256(json.dumps([path, sorted(query.items())]).encode()).hexdigest()[:32]

    def _plain(self, value):
        if isinstance(value, dict):
            return {k: self._plain(v) for k, v in value.items() if k not in self.LEFT_OUT}
        return [self._plain(v) for v in value] if isinstance(value, list) else value

    def get(self, path, query, old=False):
        file = self._file(path, query)
        try:
            made = file.stat().st_mtime if file else 0
            fresh = self.PLAYLISTS_S if path == "/me/playlists" else self.FRESH_S
            if made and (old or made > max(self.changed, time.time() - fresh)):
                return json.loads(file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        return None

    def put(self, path, query, answer):
        file = self._file(path, query)
        if not file or not answer:
            return
        self.folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        file.write_text(json.dumps(self._plain(answer), separators=(",", ":")), encoding="utf-8")
        files = list(self.folder.iterdir())
        for one in sorted(files, key=lambda f: f.stat().st_mtime)[: len(files) - self.FILES]:
            one.unlink(missing_ok=True)

    def touched(self):
        """The listener changed a list: ask again, all the same."""
        self.changed = time.time()

    def clear(self):
        if self.folder:
            shutil.rmtree(self.folder, ignore_errors=True)


class WebApi:
    def __init__(self, vault, api=API, accounts=ACCOUNTS, kept=None):
        self.vault, self.api, self.accounts = vault, api, accounts
        self.kept = Kept(kept)
        self.http, self.token, self.expires = None, None, 0
        self.verifier = self.state = None
        self.lock = asyncio.Lock()

    @property
    def client_id(self):
        return self.vault.get("spotify_client", "")

    @property
    def signed_in(self):
        return bool(self.client_id and self.vault.get("spotify_refresh"))

    def _session(self):
        if not self.http:
            self.http = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15, connect=6))
        return self.http

    async def close(self):
        if self.http:
            await self.http.close()
            self.http = None

    def authorize_url(self, redirect):
        self.verifier, self.state = secrets.token_urlsafe(64), secrets.token_urlsafe(16)
        digest = hashlib.sha256(self.verifier.encode()).digest()
        # Spaces as %20, as in Spotify's documentation, and not as a plus.
        return f"{self.accounts}/authorize?" + urlencode({
            "client_id": self.client_id, "response_type": "code", "redirect_uri": redirect,
            "scope": SCOPES, "state": self.state, "code_challenge_method": "S256",
            "code_challenge": base64.urlsafe_b64encode(digest).rstrip(b"=").decode()}, quote_via=quote)

    async def finish(self, code, state, redirect):
        if not self.state or not secrets.compare_digest(state, self.state):
            raise Problem(Result.FAILED, "The sign-in was started somewhere else.")
        verifier, self.verifier, self.state = self.verifier, None, None
        await self._tokens({"grant_type": "authorization_code", "code": code,
                            "redirect_uri": redirect, "code_verifier": verifier})

    async def meet(self):
        """Whose account it is, right after the sign-in. One that may not use
        the app is told so then, and not at the first list."""
        try:
            account = await self.call("GET", "/me")
        except Problem as problem:
            if problem.code == Result.UNSUPPORTED:
                self.sign_out()
                raise
            return  # it is signed in; the name can wait
        self.vault.set("spotify_user", str(account.get("display_name") or account.get("id") or ""))
        self.vault.set("spotify_id", str(account.get("id") or ""))

    @property
    def may_change(self):
        """Whether the listener's permission is for changes to the library too:
        versions before 0.6 did not ask for it."""
        return "user-library-modify" in self.vault.get("spotify_scope", "")

    async def _tokens(self, form):
        form["client_id"] = self.client_id
        async with self._session().post(f"{self.accounts}/api/token", data=form) as response:
            body = await response.json(content_type=None)
            if response.status != 200:
                if body.get("error") == "invalid_grant":
                    self.sign_out()
                    raise Problem(Result.LOGIN_REQUIRED, "Spotify asks you to sign in again.")
                raise Problem(Result.FAILED, "Spotify refused the sign-in.")
        self.token, self.expires = body["access_token"], time.monotonic() + body["expires_in"] - 60
        if body.get("scope"):
            self.vault.set("spotify_scope", body["scope"])
        if body.get("refresh_token"):
            self.vault.set("spotify_refresh", self.vault.seal(body["refresh_token"]))

    def sign_out(self):
        self.token = None
        for name in ("spotify_refresh", "spotify_user", "spotify_id", "spotify_scope"):
            self.vault.data.pop(name, None)
        self.vault.save()

    async def call(self, method, path, body=None, **query):
        if not self.signed_in:
            raise Problem(Result.LOGIN_REQUIRED, "Open Spotify and choose Sign In.")
        query = {k: str(v) for k, v in query.items() if v is not None}
        if method != "GET":
            answer = await self._call(method, path, body, query)
            if not path.startswith("/me/player"):
                self.kept.touched()
            return answer
        if (answer := self.kept.get(path, query)) is not None:
            return answer
        try:
            answer = await self._call(method, path, body, query)
        except (Problem, aiohttp.ClientError, asyncio.TimeoutError, OSError) as error:
            old = self.kept.get(path, query, old=True)
            if old is None or isinstance(error, Problem) and error.code != Result.BUSY:
                raise
            log.info("%s as it was: %s", path, error)
            return old
        self.kept.put(path, query, answer)
        return answer

    @staticmethod
    def _bucket(path):
        """The kind of request, without whose playlist or which song."""
        return "/".join(part for part in path.split("/") if len(part) < 20)

    def _refused(self, path):
        """Spotify counts per kind of request. After too many it names a time and
        wants none until then; it stays known over a restart."""
        waits, now = self.vault.get("spotify_waits", {}), time.time()
        left = waits.get(self._bucket(path), 0) - now
        if not 0 < left < WAIT_MAX_S:
            return None
        said = "Spotify's limit for personal apps is reached. Try again in %s hours."
        hours = round(left / 3600)
        if hours < 2:
            said, hours = "Spotify's limit for personal apps is reached. Try again in %s minutes.", max(1, round(left / 60))
        return Problem(Result.BUSY, T(said, hours))

    def _wait(self, path, seconds):
        now = time.time()
        waits = {k: t for k, t in self.vault.get("spotify_waits", {}).items() if now < t < now + WAIT_MAX_S}
        waits[self._bucket(path)] = round(now + min(seconds, WAIT_MAX_S - 1))
        self.vault.set("spotify_waits", waits)
        log.warning("Spotify's quota for %s is used up; it asks to wait %d s", self._bucket(path), seconds)

    async def _call(self, method, path, body, query):
        if refused := self._refused(path):
            raise refused
        async with self.lock:
            if not self.token or time.monotonic() > self.expires:
                await self._tokens({"grant_type": "refresh_token",
                                    "refresh_token": self.vault.unseal(self.vault.get("spotify_refresh"))})
        for attempt in range(3):
            async with self._session().request(
                    method, self.api + path, params=query, json=body,
                    headers={"Authorization": f"Bearer {self.token}"}) as response:
                if response.status in (200, 201):
                    return await response.json(content_type=None)
                if response.status in (202, 204):
                    return None
                said = await response.text()
                try:
                    answer = json.loads(said).get("error", {})
                except (ValueError, AttributeError):
                    answer = {"message": said}  # some refusals are one plain line
                if response.status == 429 and answer.get("reason") != "QUOTA_EXCEEDED":
                    wait = int(response.headers.get("Retry-After", 1))
                    if attempt < 2 and wait <= 5:
                        await asyncio.sleep(wait)
                        continue
                    raise Problem(Result.BUSY, "Spotify asks to wait a moment.")
                if answer.get("reason") == "QUOTA_EXCEEDED":
                    wait = response.headers.get("Retry-After", "")
                    self._wait(path, int(wait) if wait.isdigit() else 60)
                    raise self._refused(path)
                raise self._problem(response.status, answer, path)

    @staticmethod
    def _problem(status, answer, path):
        reason = answer.get("reason", "")
        if status == 403 and "registered" in str(answer.get("message", "")):
            return Problem(Result.UNSUPPORTED,
                           "This account may not use your Spotify app. Add it under User Management.")
        if status == 403 and "scope" in str(answer.get("message", "")).lower():
            return Problem(Result.LOGIN_REQUIRED, "Choose Sign In Again in the Settings of Spotify.")
        if reason == "PREMIUM_REQUIRED" or status == 403:
            return Problem(Result.UNSUPPORTED, "Spotify Premium is needed for this.")
        if reason == "NO_ACTIVE_DEVICE" or status == 404 and path.startswith("/me/player"):
            return Problem(Result.NOT_FOUND, "No Spotify player is active.")
        if status == 404:
            return Problem(Result.NOT_FOUND, "Spotify has it no longer.")
        if status == 401:
            return Problem(Result.LOGIN_REQUIRED, "Spotify asks you to sign in again.")
        return Problem(Result.FAILED, "Spotify did not answer as expected.")


CACHE_MB = 2000  # what Soloist may keep of songs that were heard, for itself alone


class Soloist:
    """Spotify Soloist as a child process, driven over its WebSocket API."""

    def __init__(self, directory, cache, name, command=None):
        self.directory, self.cache, self.name = directory, cache, name
        self.own = directory.parent / "player" / "soloist"  # one that was fetched from the iPod
        self.command = command or (str(self.own) if self.own.exists() else shutil.which("soloist"))
        self.renewing, self.renewed_at = None, -RENEW_S
        self.builds = "https://soloist-builds.spotifycdn.com/"
        self.process = self.socket = self.task = self.http = None
        self.logged_in = self.active = False
        self.on_event = lambda event: None
        self.on_login = lambda: None
        self.expired = False
        self.failed = False  # it ended by itself, as with a key that is not right
        self.level = lambda: ""  # of its loudness normalization, "" for its own choice
        self.starting = asyncio.Lock()

    @property
    def installed(self):
        return self.command is not None

    async def install(self):
        """Fetches Soloist from Spotify, once the listener asks for it. It is
        Spotify's software under Spotify's terms, and may not be passed on: that
        is why it does not come with this project. A build works for 90 days."""
        archive = BUILDS.get(platform.machine())
        if not archive:
            raise Problem(Result.UNSUPPORTED, "Spotify has no player for this Raspberry Pi.")
        self.own.parent.mkdir(parents=True, exist_ok=True)
        packed, fresh = self.own.with_suffix(".tar.gz"), self.own.with_suffix(".new")
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=300)) as http:
                async with http.get(self.builds + archive) as answer:
                    answer.raise_for_status()
                    with packed.open("wb") as file:
                        async for part in answer.content.iter_chunked(1 << 16):
                            file.write(part)
            await asyncio.to_thread(self._unpack, packed, fresh)
            check = await asyncio.create_subprocess_exec(
                fresh, "--version", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            version = (await check.communicate())[0].decode(errors="replace").strip()
            if check.returncode:
                raise Problem(Result.FAILED, "Spotify's player does not run here.")
            await self.stop()
            fresh.replace(self.own)
            self.command, self.expired, self.failed = str(self.own), False, False
            log.info("fetched Spotify's player: %s", version)
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError, tarfile.TarError) as error:
            log.warning("Spotify's player was not fetched: %s", error)
            raise Problem(Result.OFFLINE, "Spotify's player could not be downloaded.") from error
        finally:
            packed.unlink(missing_ok=True)
            fresh.unlink(missing_ok=True)

    @staticmethod
    def _unpack(packed, place):
        with tarfile.open(packed) as archive:
            member = next((m for m in archive if m.isfile() and Path(m.name).name == "soloist"), None)
            if member is None:
                raise tarfile.TarError("no soloist in it")
            with archive.extractfile(member) as source, place.open("wb") as file:
                shutil.copyfileobj(source, file)
        place.chmod(0o755)

    async def _renew(self):
        """The listener asked for it once; a build that is too old is followed
        by the next one."""
        try:
            await self.install()
            await self.start()
        except Problem:
            pass
        self.on_login()

    @property
    def has_key(self):
        return (self.directory / "key-saved").exists()

    async def save_key(self, key):
        """Hands the key to Soloist, which keeps it; it is not stored here."""
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        await self.stop()
        process = await asyncio.create_subprocess_exec(
            self.command, "setup-api-key", "--data-dir", str(self.directory),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.DEVNULL)
        await process.communicate(key.strip().encode() + b"\n")
        if process.returncode:
            raise Problem(Result.FAILED, "Soloist did not take the key.")
        (self.directory / "key-saved").touch()

    @property
    def was_chosen(self):
        """The listener chose this iPod in the Spotify app before."""
        return (self.directory / "chosen-once").exists()

    async def ready(self, seconds):
        """Whether it is signed in, after a moment to start."""
        await self.start()
        until = time.monotonic() + seconds
        while not self.logged_in and self.running and time.monotonic() < until:
            await asyncio.sleep(0.1)
        return self.logged_in

    def _signed_in(self, logged_in):
        if logged_in and not self.was_chosen:
            (self.directory / "chosen-once").touch()
        if logged_in != self.logged_in:
            self.logged_in = logged_in
            self.on_login()

    @property
    def running(self):
        return self.process is not None and self.process.returncode is None

    async def start(self):
        async with self.starting:
            await self._start()

    async def _start(self):
        if self.running or not self.installed or not self.has_key:
            return
        self.failed = False
        for name in ("ws.port", "ws.addr"):
            (self.directory / name).unlink(missing_ok=True)
        self.process = await asyncio.create_subprocess_exec(
            self.command, "--device-name", self.name, "--data-dir", str(self.directory),
            "--cache-dir", str(self.cache / "soloist"), "--cache-size", str(CACHE_MB),
            "--ws", "127.0.0.1:0", "--volume-passthrough", "--initial-volume", "100",
            *(("--volume-normalization", self.level()) if self.level() else ()),
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL)
        self.task = asyncio.create_task(self._follow())

    async def _follow(self):
        port = self.directory / "ws.port"
        for _ in range(100):
            if port.exists() and port.read_text().strip():
                break
            if self.process.returncode is not None:
                self.expired = self.process.returncode == 10
                self.failed = self.process.returncode > 0 and not self.expired
                self.on_login()
                log.warning("Soloist ended with code %s", self.process.returncode)
                if self.expired and self.own.exists() and time.monotonic() - self.renewed_at > RENEW_S:
                    self.renewed_at = time.monotonic()
                    self.renewing = asyncio.create_task(self._renew())
                return
            await asyncio.sleep(0.1)
        self.http = aiohttp.ClientSession()
        try:
            url = f"ws://127.0.0.1:{port.read_text().strip()}"
            async with self.http.ws_connect(url, heartbeat=None) as self.socket:
                async for message in self.socket:
                    if message.type == aiohttp.WSMsgType.TEXT:
                        event = message.json()
                        if event.get("type") == "auth_state":
                            self._signed_in(bool(event.get("logged_in")))
                            self.active = bool(event.get("is_active"))
                        elif event.get("type") == "device_changed":
                            self.active = bool(event.get("is_active"))
                        self.on_event(event)
        except (aiohttp.ClientError, OSError) as error:
            log.warning("Soloist's socket: %s", error)
        finally:
            self.socket, self.active = None, False
            self._signed_in(False)
            await self.http.close()
            self.on_event({"type": "gone"})

    async def send(self, command, **fields):
        if not self.socket:
            raise Problem(Result.UNAVAILABLE, "Soloist is not running.")
        await self.socket.send_json({"type": "command", "command": command, **fields})

    async def stop(self):
        if self.running:
            self.process.terminate()
            await self.process.wait()
        if self.task:
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None
        self.process = None


def _name(entity):
    entity = entity.get("entity") or entity  # Soloist packs its creators once more
    return ((entity.get("decorations") or {}).get("identity") or {}).get("name", "")


class Spotify:
    service = Service.SPOTIFY

    def __init__(self, vault, state_directory, cache, name="iPod", api=API, accounts=ACCOUNTS,
                 soloist=None, options=None):
        self.options = options or Options(vault)
        self.options.on_change["spotify_level"] = self._relevel
        self.web = WebApi(vault, api, accounts, cache / "lists")
        self.soloist = Soloist(state_directory / "soloist", cache, name, soloist)
        self.soloist.on_event = self._event
        self.soloist.level = lambda: self.options.level
        self.liked, self.asking = {}, None  # whether a song is, by its URI
        self.on_told = lambda: None
        self.releveling = None
        self.body = None  # what was started last, to go on with it
        self.name = name
        self.began = 0  # when a list was last started here
        self.on_change = lambda track_changed: None
        self.on_taken = lambda: None  # playback began from a phone
        self.on_menu = lambda: None  # the top menu reads otherwise
        self.needed = lambda: False  # whether an iPod is there
        self.soloist.on_login = lambda: self.on_menu()
        self.target = None  # (id, name) of another device the listener chose
        self.device_id = None  # what Spotify calls this iPod
        self._clear()
        self.idle = self.watch = None

    def _clear(self):
        self.track, self.state, self.position = None, PlayState.STOPPED, Position()
        self.duration_ms, self.shuffled, self.smart, self.repeat = 0, False, False, Repeat.OFF
        self.elsewhere = ""
        self.coming = self.coming_after = None

    @property
    def shuffle(self):
        return Shuffle.SMART if self.smart else Shuffle.SONGS if self.shuffled else Shuffle.OFF

    async def close(self):
        for task in (self.idle, self.watch, self.asking, self.releveling):
            if task:
                task.cancel()
        await self.soloist.stop()
        await self.web.close()

    async def wake(self):
        """Soloist runs while the iPod is there, so that a phone finds it in
        its list of devices too, and ten minutes longer."""
        await self.soloist.start()
        if self.idle:
            self.idle.cancel()

        async def sleep():
            while True:
                await asyncio.sleep(IDLE_S)
                if self.state != PlayState.PLAYING and not self.needed():
                    await self.soloist.stop()
                    return

        self.idle = asyncio.create_task(sleep())

    # What Soloist reports

    def _event(self, event):
        kind = event.get("type")
        if self.elsewhere and not (event.get("item") or {}).get("uri"):
            return  # Soloist is idle, and another device plays
        song = (event.get("item") or {}).get("uri")
        if song and not self.soloist.active and self.track and song != self.track.key:
            return  # of a device that has it now; coming here is told first
        if kind == "playback_state":
            told = self._options(event.get("options") or {})
            quality = event.get("audio_quality") or {}
            tier = (quality.get("tier") or "").replace("_", " ")
            before = self.track
            self._item(event.get("item") or {}, tier if tier != "unknown" else "")
            self._status(event.get("status"), event.get("position"))
            if before and self.track and before.key == self.track.key and (
                    told or before.quality != self.track.quality):
                self.on_told()  # a song begins before its quality is known
        elif kind == "options_changed":
            if self._options(event.get("options") or {}):
                self.on_told()
        elif kind == "track_changed":
            self._item(event.get("item") or {}, self.track.quality if self.track else "")
            if self.track and self.state == PlayState.STOPPED:
                self.state = PlayState.BUFFERING  # what it does is told next
            self.on_change(True)
        elif kind == "playback_changed":
            self._status(event.get("status"), None)
        elif kind == "position_sync":
            self._status(None, event.get("position"))
        elif kind == "gone" and self.track and not self.elsewhere:
            self._clear()
            self.on_change(True)

    def _options(self, options):
        """Shuffle and Repeat, from here or from a phone. True when changed."""
        before = self.shuffled, self.smart, self.repeat
        self.shuffled = bool(options.get("shuffle"))
        self.smart = (options.get("modes") or {}).get("context_enhancement") == "RECOMMENDATION"
        self.repeat = {"track": Repeat.ONE, "context": Repeat.ALL}.get(options.get("repeat"), Repeat.OFF)
        if self.track and time.monotonic() - self.began > MODES_S:
            self._keep_modes()
        return before != (self.shuffled, self.smart, self.repeat)

    def _keep_modes(self):
        """For the next song, also after Soloist or the Raspberry Pi restarted."""
        self.web.vault.set("spotify_modes", [self.shuffled, int(self.repeat)])

    async def _bring_modes(self):
        """A list starts as the last one played: shuffled, or repeated."""
        shuffled, repeat = self.web.vault.get("spotify_modes", [False, 0])
        if (shuffled, repeat) != (self.shuffled, self.repeat):
            await self.set_mode(Shuffle.SONGS if shuffled else Shuffle.OFF, Repeat(repeat))

    def _item(self, item, quality=""):
        uri = item.get("uri")
        if not uri:
            self.track = None
            return
        extra = item.get("decorations") or {}
        covers = (extra.get("visual_identity") or {}).get("cover") or []
        cover = next((c["url"] for size in ("large", "default", "xlarge", "small")
                      for c in covers if c.get("size") == size), None)
        parent = (extra.get("parent") or {}).get("entity") or {}
        new = not self.track or self.track.key != uri
        self.duration_ms = int((extra.get("playback") or {}).get("duration_ms") or 0)
        self.track = Track(uri, _name(item), ", ".join(filter(None, map(_name, extra.get("creators") or []))),
                           _name(parent), self.duration_ms, self._art(cover),
                           f"Spotify {quality.title()}".strip(), uri,
                           album_node=lambda: self._look_up(uri, "album"),
                           artist_node=lambda: self._look_up(uri, "artist"), **self._liking(uri))
        self.elsewhere = ""
        if new:
            self.on_taken()
            self._ask_liking(uri)

    def _status(self, status, position):
        if status:
            self.state = {"playing": PlayState.PLAYING, "paused": PlayState.PAUSED,
                          "buffering": PlayState.BUFFERING}.get(status, PlayState.STOPPED)
        if position:
            running = float(position.get("speed") or 0) > 0
            # `timestamp_ms` is this machine's own clock.
            age = max(0, time.time() * 1000 - position.get("timestamp_ms", time.time() * 1000))
            at = int(position.get("position_ms", 0) + (age if running and age < 60000 else 0))
            self.position = Position(at, time.monotonic(), running)
        elif status:
            self.position = Position(self.position.now(), time.monotonic(),
                                     self.state == PlayState.PLAYING)
        self.on_change(False)

    # Playing

    async def play(self, track, context=None, songs=()):
        """Starts a track in its album or playlist, or in the list `songs`, on
        this iPod or on the device chosen under Play On."""
        self.began = time.monotonic()
        await self._start(track, context, songs)
        self.began = time.monotonic()
        await self._bring_modes()

    async def _start(self, track, context, songs=()):
        self.body = {"uris": [song.key for song in songs] or [track.key], "offset": {"uri": track.key}}
        if context:
            self.body = {"context_uri": context, "offset": {"uri": track.key}}
        if self.target:
            try:
                await self.web.call("PUT", "/me/player/play", self.body, device_id=self.target[0])
            except Problem as problem:
                if problem.code != Result.NOT_FOUND:
                    raise
                raise Problem(Result.NOT_FOUND, T("%s is gone. Choose another under Play On.",
                                                  self.target[1])) from None
            self._watch_elsewhere()
            return
        await self._play_here(self.body, track.key)

    async def _play_here(self, body, uri):
        await self._ready()
        self._come_home()
        if self.device_id:
            try:
                await self.web.call("PUT", "/me/player/play", body, device_id=self.device_id)
                return
            except Problem as problem:
                if problem.code != Result.NOT_FOUND:
                    raise
                self.device_id = None  # it has a new one
        if await self._find_myself():
            await self.web.call("PUT", "/me/player/play", body, device_id=self.device_id)
        else:
            await self.soloist.send("play", uri=uri)

    async def _go_on(self):
        """The song on the iPod's screen, from where it stopped, on the iPod:
        a phone may have taken over since, or Soloist may have started anew."""
        body = dict(self.body or {"uris": [self.track.key]})
        body |= {"offset": {"uri": self.track.key}, "position_ms": self.position.now()}
        if "uris" in body and self.track.key not in body["uris"]:
            body["uris"] = [self.track.key]
        await self._play_here(body, self.track.key)

    async def _relevel(self):
        """Soloist learns of another volume level when it starts. The listener
        may pass several on the way to the one he wants."""
        if self.releveling:
            self.releveling.cancel()

        async def settle():
            await asyncio.sleep(2)
            if not self.soloist.running:
                return
            here = self.track if not self.elsewhere else None
            playing, position = self.state == PlayState.PLAYING, self.position.now()
            await self.soloist.stop()
            await self.soloist.start()
            if here and playing:
                self.track, self.position = here, Position(position, time.monotonic(), False)
                await self._go_on()

        self.releveling = asyncio.create_task(settle())

    # Songs the listener likes

    def _liking(self, uri):
        return {"favourite": self.liked.get(uri), "like": functools.partial(self._like, uri),
                "playlists": functools.partial(self._playlists_for, uri)}

    async def _like(self, uri, on):
        await self.web.call("PUT" if on else "DELETE", "/me/library", uris=uri)
        self.liked[uri] = on

    def _ask_liking(self, uri):
        """The song that plays: its menu says whether it is liked."""
        async def ask():
            if uri not in self.liked:
                answer = await self.web.call("GET", "/me/library/contains", uris=uri)
                self.liked[uri] = bool(answer and answer[0])
            if self.track and self.track.key == uri:
                self.track.favourite = self.liked[uri]
                self.on_told()

        async def quietly():
            try:
                await ask()
            except (Problem, aiohttp.ClientError, asyncio.TimeoutError) as error:
                log.info("whether the song is liked: %s", error)

        self.asking = asyncio.ensure_future(quietly())

    def _playlists_for(self, uri):
        """The listener's own playlists, which a song can go to."""
        async def fetch():
            if not self.web.vault.get("spotify_id"):
                await self.web.meet()
            me, rows, at = self.web.vault.get("spotify_id"), [], 0
            while True:
                answer = await self.web.call("GET", "/me/playlists", limit=50, offset=at)
                found = answer.get("items", [])
                rows += [Row(RowKind.ACTION, p["name"], "", functools.partial(self._add_to, p, uri))
                         for p in found if p and (p.get("owner") or {}).get("id") == me]
                at += 50
                if at >= (answer.get("total") or 0) or not found:
                    return rows

        return OnceNode(f"spotify/add/{uri}", T("Add to Playlist"), fetch)

    async def _add_to(self, playlist, uri):
        await self.web.call("POST", f"/playlists/{playlist['id']}/items", {"uris": [uri]})
        return T("Added to %s.", playlist["name"])

    async def _ready(self):
        """Nothing plays elsewhere because it cannot play here: what is
        missing is told instead."""
        soloist = self.soloist
        if not soloist.installed:
            raise Problem(Result.UNAVAILABLE, "Choose Get Spotify's Player in the Spotify menu first.")
        if not soloist.has_key:
            raise Problem(Result.UNAVAILABLE, "Choose Play on iPod in the Spotify menu first.")
        if not await soloist.ready(READY_S if soloist.was_chosen else 2):
            if soloist.expired:
                raise Problem(Result.UNAVAILABLE, "Spotify's player is too old. Choose Get Spotify's Player "
                                                  "in the Spotify menu.")
            if soloist.failed:
                raise Problem(Result.UNAVAILABLE, "Choose Play on iPod in the Spotify menu first.")
            raise Problem(Result.UNAVAILABLE, "Open Spotify on your phone, start a song and choose the "
                                              "device iPod. Once is enough.")

    async def _devices(self):
        answer = await self.web.call("GET", "/me/player/devices")
        return (answer or {}).get("devices", [])

    async def _find_myself(self):
        """Spotify's servers hear of Soloist some moments after it starts."""
        if not self.soloist.active:
            await self.soloist.send("activate")
        until = time.monotonic() + DEVICE_S
        while True:
            self.device_id = next((d["id"] for d in await self._devices()
                                   if d.get("name") == self.name and d.get("id")), None)
            if self.device_id or time.monotonic() > until:
                return self.device_id
            await asyncio.sleep(1)

    def _come_home(self):
        """What another device plays is no longer this iPod's to show."""
        if self.watch:
            self.watch.cancel()
        if self.elsewhere:
            self._clear()

    # Play On: this iPod, and Spotify's other devices

    def devices_node(self):
        return PlayOn(self)

    async def device_rows(self):
        here = T("Selected") if not self.target else ""
        missing = "" if self.soloist.logged_in else self._missing()
        rows = [Row(RowKind.ACTION, T("This iPod"), missing or here, self._choose_here)]
        for device in await self._devices():
            if not device.get("id") or device.get("is_restricted") or device.get("name") == self.name:
                continue
            chosen = self.target and self.target[0] == device["id"]
            rows.append(Row(RowKind.ACTION, device.get("name", ""), T("Selected") if chosen else "",
                            lambda device=device: self._choose(device)))
        return rows

    async def _move(self, device_id, playing):
        """The song goes along to another device."""
        await self.web.call("PUT", "/me/player", {"device_ids": [device_id], "play": playing})

    async def _choose_here(self):
        await self._ready()
        song, playing = self.elsewhere and self.track, self.state == PlayState.PLAYING
        self.target = None
        if song and await self._find_myself():
            await self._move(self.device_id, playing)
        self._come_home()
        self.on_menu()

    async def _choose(self, device):
        if self.track:
            await self._move(device["id"], self.state in (PlayState.PLAYING, PlayState.BUFFERING))
        self.target = device["id"], device.get("name", "")
        if self.track:
            self.elsewhere = self.target[1]
            self._watch_elsewhere()
        self.on_menu()

    def _watch_elsewhere(self):
        """Another device plays: the Web API has no events, so its state is
        read every five seconds while it plays."""
        if self.watch and not self.watch.done():
            return

        async def look():
            await asyncio.sleep(1)
            while True:
                answer = await self.web.call("GET", "/me/player")
                if not answer or not answer.get("item"):
                    break
                new = not self.track or self.track.key != answer["item"]["uri"]
                self.track = self.track_of(answer["item"])
                self.elsewhere = (answer.get("device") or {}).get("name", "Spotify")
                smart = {"context_enhancement": "RECOMMENDATION"} if answer.get("smart_shuffle") else {}
                self._options({"shuffle": answer.get("shuffle_state"), "repeat": answer.get("repeat_state"),
                               "modes": smart})
                self.track.quality = f"On {self.elsewhere}"
                self.duration_ms = self.track.duration_ms
                playing = bool(answer.get("is_playing"))
                self.state = PlayState.PLAYING if playing else PlayState.PAUSED
                self.position = Position(answer.get("progress_ms") or 0, time.monotonic(), playing)
                self.on_change(new)
                if new:
                    self._ask_liking(self.track.key)
                if not playing:
                    break
                await asyncio.sleep(5)

        self.watch = asyncio.create_task(look())

    @property
    def _here(self):
        return self.soloist.socket and not self.elsewhere

    async def _command(self, name, method, path, **query):
        if self._here:
            await self.soloist.send(name)
        else:
            await self.web.call(method, path, **query)
            self._watch_elsewhere()

    async def pause(self, paused):
        if not paused and self.track and not self.target and (
                self.elsewhere or self.soloist.logged_in and not self.soloist.active):
            await self._go_on()
            return
        await self._command("pause" if paused else "play", "PUT",
                            "/me/player/pause" if paused else "/me/player/play")

    async def toggle(self):
        await self.pause(self.state == PlayState.PLAYING)

    async def next(self):
        await self._command("skip_next", "POST", "/me/player/next")

    async def previous(self):
        await self._command("skip_prev", "POST", "/me/player/previous")

    async def stop(self):
        """Something else plays from here on. The song stays, to go on with, but
        this iPod is no longer the device that Spotify plays on: a phone or
        another speaker can have it. A pause alone does not do that."""
        if self.elsewhere:
            if self.state == PlayState.PLAYING:
                await self.pause(True)
        elif self.soloist.socket and self.soloist.active:
            await self.soloist.send("deactivate")

    async def seek(self, ms):
        if self._here:
            await self.soloist.send("seek", position_ms=ms)
        else:
            await self.web.call("PUT", "/me/player/seek", position_ms=ms)

    async def set_mode(self, shuffle, repeat):
        shuffled = shuffle != Shuffle.OFF
        self.web.vault.set("spotify_modes", [shuffled, int(repeat)])
        if self._here:
            await self.soloist.send("set_shuffle", enabled=shuffled)
            await self.soloist.send("set_repeat_track", enabled=repeat == Repeat.ONE)
            await self.soloist.send("set_repeat_context", enabled=repeat == Repeat.ALL)
        else:
            await self.web.call("PUT", "/me/player/shuffle", state=str(shuffled).lower())
            await self.web.call("PUT", "/me/player/repeat",
                                state={Repeat.ONE: "track", Repeat.ALL: "context"}.get(repeat, "off"))

    async def add(self, track, next_up):
        if self._here:
            await self.soloist.send("add_to_queue", uri=track.key)
        else:
            await self.web.call("POST", "/me/player/queue", uri=track.key)

    # What comes next: Spotify tells of twenty songs

    def queue_node(self):
        async def fetch():
            answer = await self.web.call("GET", "/me/player/queue") or {}
            songs = [answer.get("currently_playing"), *(answer.get("queue") or [])]
            return [self.track_row(song) for song in songs
                    if song and song.get("type", "track") == "track"]

        if not self.coming or self.coming_after is not self.track:
            self.coming, self.coming_after = OnceNode("spotify/queue", T("Up Next"), fetch, Look.SONGS), self.track
        return self.coming

    async def jump(self, track):
        """There is no way to one of them but over those before it."""
        rows = self.coming.loaded or [] if self.coming else []
        place = next((i for i, row in enumerate(rows) if row.item is track), 0)
        for _ in range(place):
            await self.next()

    # Lists

    def _art(self, url):
        if not url:
            return None

        async def load():
            async with self.web._session().get(url) as response:
                return await response.read() if response.status == 200 else None

        return Art(url, load)

    @staticmethod
    def _image(images):
        """The smallest picture that still fills the iPod's cover."""
        fits = [i for i in images or [] if (i.get("width") or 300) >= 132]
        return (min(fits, key=lambda i: i.get("width") or 300) if fits else (images or [{}])[0]).get("url")

    def track_of(self, item, album=None):
        album = item.get("album") or album or {}
        artists = item.get("artists") or []
        return Track(item["uri"], item.get("name", ""),
                     ", ".join(a["name"] for a in artists), album.get("name", ""),
                     item.get("duration_ms", 0), self._art(self._image(album.get("images"))),
                     "Spotify", item["uri"],
                     album_node=(lambda: self.album_node(album)) if album.get("id") else None,
                     artist_node=(lambda: self.artist_node(artists[0]))
                     if artists and artists[0].get("id") else None, **self._liking(item["uri"]))

    def track_row(self, item, context=None, album=None, added=None):
        track = self.track_of(item, album)
        track.source = context
        playable = item.get("is_playable", True) and not item.get("is_local")
        detail = f"E  {track.artist}" if item.get("explicit") else track.artist
        facts = {"added": added, "year": (item.get("album") or {}).get("release_date")}
        return Row(RowKind.TRACK, track.title, detail, track, track.art,
                   0 if playable else RowFlag.UNAVAILABLE, facts)

    def _songs(self, key, title, path, make, **query):
        """A list of songs, each with its cover."""
        node = self._paged(key, title, path, make, look=Look.SONGS, **query)
        node.plain = Look.LINES
        return node

    def _sorted(self, node, *orders, own=T("Automatic")):
        return Sorted(node, orders, self.web.vault, own)

    def _paged(self, key, title, path, make, find=lambda a: a, look=None, **query):
        async def fetch(offset, count):
            answer = find(await self.web.call("GET", path, limit=count, offset=offset, **query))
            node.total = answer.get("total")
            return [(make(i) if i else None) or Row(RowKind.HEADER, T("Not Available"))
                    for i in answer.get("items", [])]

        node = PagedNode(f"spotify/{key}", title, fetch, look=look)
        node.block = node.most = 50
        return node

    def album_node(self, album):
        def make(item):
            row = self.track_row(item, album["uri"], album)
            mark = "E  " if item.get("explicit") else ""
            row.detail = mark + length(row.item.duration_ms)
            return row

        return self._paged(f"album/{album['id']}", album["name"],
                           f"/albums/{album['id']}/tracks", make, look=Look.TITLES)

    async def _look_up(self, uri, kind):
        """The album or artist of a song Soloist plays: it names both, but
        gives no number for them."""
        song = self.track_of(await self.web.call("GET", f"/tracks/{uri.rsplit(':', 1)[1]}"))
        make = song.album_node if kind == "album" else song.artist_node
        return make() if make else None

    def artist_node(self, artist):
        node = self._paged(f"artist/{artist['id']}", artist["name"],
                           f"/artists/{artist['id']}/albums", self.album_row, look=Look.COVERS,
                           include_groups="album,single")
        node.block = 10
        return node

    def album_row(self, album, added=None):
        artists = ", ".join(a["name"] for a in album.get("artists", []))
        return Row(RowKind.NODE, album["name"], artists, self.album_node(album),
                   self._art(self._image(album.get("images"))),
                   facts={"added": added, "year": album.get("release_date")})

    def artist_row(self, artist):
        return Row(RowKind.NODE, artist["name"], "", self.artist_node(artist),
                   flags=RowFlag.ARTIST)

    def playlist_row(self, playlist):
        """Spotify gives the contents of the listener's own playlists only."""
        def make(entry):
            song = entry.get("item") or entry.get("track")
            return self.track_row(song, playlist["uri"], added=entry.get("added_at")) if song else None

        node = self._sorted(self._songs(f"playlist/{playlist['id']}", playlist["name"],
                                        f"/playlists/{playlist['id']}/items", make),
                            "added", "title", "artist", "album", own=T("Playlist Order"))
        count = (playlist.get("items") or playlist.get("tracks") or {}).get("total")
        detail = (playlist.get("owner") or {}).get("display_name") or ""
        if count is not None:
            detail = T("1 Song") if count == 1 else T("%s Songs", count)
        return Row(RowKind.NODE, playlist["name"], detail, node, self._art(self._image(playlist.get("images"))))

    def search_node(self, query):
        async def fetch():
            answer = await self.web.call("GET", "/search", q=query, limit=SEARCH_MAX,
                                         type="track,artist,album,playlist")
            return [make(item) for key, make in (("artists", self.artist_row),
                                                 ("albums", self.album_row),
                                                 ("tracks", self.track_row),
                                                 ("playlists", self.playlist_row))
                    for item in (answer.get(key) or {}).get("items", []) if item]

        return OnceNode(f"spotify/search/{query}", query, fetch, Look.COVERS)

    def _recent(self):
        async def fetch():
            answer = await self.web.call("GET", "/me/player/recently-played", limit=50)
            seen, rows = set(), []
            for entry in answer.get("items", []):
                if entry["track"]["uri"] not in seen:
                    seen.add(entry["track"]["uri"])
                    rows.append(self.track_row(entry["track"]))
            return rows

        node = OnceNode("spotify/recent", T("Recently Played"), fetch, Look.SONGS)
        node.plain = Look.LINES
        return node

    def _following(self):
        async def fetch():
            rows, after = [], None
            while True:
                answer = (await self.web.call("GET", "/me/following", type="artist", limit=50,
                                              after=after))["artists"]
                rows += [self.artist_row(a) for a in answer["items"]]
                after = (answer.get("cursors") or {}).get("after")
                if not after or len(rows) >= 500:
                    return sorted(rows, key=lambda r: r.title.lower())

        return self._sorted(OnceNode("spotify/artists", T("Artists"), fetch, Look.NAMES), "title")

    def root(self):
        return SpotifyRoot(self)

    def root_rows(self):
        if not self.web.signed_in:
            return [Row(RowKind.LOGIN, T("Sign In"), T("Use your phone's camera"), "account")]

        def node(n):
            return Row(RowKind.NODE, n.title, "", n)

        def liked_song(entry):
            self.liked[entry["track"]["uri"]] = True
            return self.track_row(entry["track"], added=entry.get("added_at"))

        liked = self._sorted(self._songs("liked", T("Liked Songs"), "/me/tracks", liked_song),
                             "added", "title", "artist", "album", "year")
        playlists = self._paged("playlists", T("Playlists"), "/me/playlists", self.playlist_row,
                                look=Look.COVERS)
        playlists.plain = Look.ICONS
        playlists = self._sorted(playlists, "title")
        albums = self._sorted(
            self._paged("albums", T("Albums"), "/me/albums",
                        lambda i: self.album_row(i["album"], i.get("added_at")), look=Look.COVERS),
            "added", "title", "artist", "year")
        home = StaticNode("spotify/home", T("Home"), [
            node(self._songs("top/tracks", T("Top Songs"), "/me/top/tracks", self.track_row)),
            node(self._paged("top/artists", T("Top Artists"), "/me/top/artists", self.artist_row,
                             look=Look.NAMES)),
            node(self._recent())], Look.NAMES)
        library = StaticNode("spotify/library", T("Your Library"), [
            node(liked), node(playlists), node(albums), node(self._following())], Look.NAMES)
        rows = [Row(RowKind.SEARCH, T("Search"), "", int(self.service)), node(home), node(library),
                node(playlists), node(albums), node(self._following()), node(self._recent())]
        if self.soloist.logged_in or self.target:
            where = self.target[1] if self.target else T("This iPod")
            rows.append(Row(RowKind.NODE, T("Play On"), where, self.devices_node()))
        elif not self.soloist.installed or self.soloist.expired:
            rows.insert(0, Row(RowKind.ACTION, T("Get Spotify's Player"), T("From Spotify, on its terms"),
                               self._get_player))
        else:
            rows.insert(0, Row(RowKind.LOGIN, T("Play on iPod"), self._missing(), "playback"))
        rows.append(node(StaticNode("spotify/settings", T("Settings"), self.settings_rows, Look.VALUES)))
        return rows

    async def _explain_quality(self):
        """Spotify keeps the quality for each device at its own side, and only
        its app can set it: Soloist has no option, and passes over what its
        preferences say (DECISIONS.md, 48)."""
        raise Problem(Result.IN_THE_APP, "In the Spotify app: the list of devices, iPod, then the quality. "
                                         "The next song has it.")

    def settings_rows(self):
        rows = self.options.spotify_rows()
        playing = self.track.quality.removeprefix("Spotify").strip() if self.track and not self.elsewhere else ""
        rows.insert(0, Row(RowKind.ACTION, T("Sound Quality"), playing or T("Automatic"), self._explain_quality))
        if not self.web.may_change:
            rows.append(Row(RowKind.LOGIN, T("Sign In Again"), T("To like songs"), "again"))
        return [*rows, Row(RowKind.ACTION, T("Sign Out"), "", self._sign_out)]

    @property
    def waits_for_choice(self):
        """All is there; the listener has yet to choose the iPod in the app."""
        soloist = self.soloist
        return soloist.installed and soloist.has_key and not (
            soloist.expired or soloist.failed or soloist.logged_in)

    def _missing(self):
        """A line for the pane beside the menu, which has room for two dozen letters."""
        if not self.soloist.has_key or self.soloist.failed:
            return T("Set up with your phone")
        return T("Choose iPod in Spotify")

    async def _get_player(self):
        await self.soloist.install()
        if self.soloist.has_key:
            await self.soloist.start()
        self.on_menu()
        return T("Now choose Play on iPod.") if not self.soloist.has_key else ""

    async def _sign_out(self):
        await self.soloist.stop()
        self.web.sign_out()
        shutil.rmtree(self.soloist.directory, ignore_errors=True)
        self.target = self.device_id = None
        self.web.kept.clear()
        self._clear()
        self.on_change(True)
        return T("You are signed out of Spotify.")


class PlayOn(Node):
    """Asked anew each time it opens: devices come and go."""

    def __init__(self, spotify):
        super().__init__("spotify/devices", T("Play On"))
        self.spotify, self.known = spotify, []

    async def rows(self, offset, count):
        if not offset or not self.known:
            self.known = await self.spotify.device_rows()
        return len(self.known), self.known[offset : offset + count]


class SpotifyRoot(Node):
    def __init__(self, spotify):
        super().__init__("spotify", "Spotify", Look.MENU)
        self.spotify = spotify

    async def rows(self, offset, count):
        rows = self.spotify.root_rows()
        return len(rows), rows[offset : offset + count]
