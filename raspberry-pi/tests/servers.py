# SPDX-License-Identifier: GPL-3.0-only
"""Servers for the tests: OpenSubsonic, WebDAV, Spotify's Web API and
Soloist, as their documentation describes them, with switches for the things
that go wrong. The songs are made here: sine tones, so nothing is copied."""

import asyncio
import hashlib
import io
import json
import re
import time
from urllib.parse import unquote

from aiohttp import web

USER, PASSWORD = "ann", "s3cret! Pass"
RATE = 44100
ARTISTS = ["Aurora Field", "Blauwe Maandag", "Copper Lake", "Dorothea", "\u00c9toile", "Fjord"]


def tone(frequency, seconds, rate=RATE, form="FLAC"):
    """A stereo file: `frequency` left, a fifth above it right."""
    import numpy as np
    import soundfile

    t = np.arange(int(seconds * rate)) / rate
    left, right = np.sin(2 * np.pi * frequency * t), np.sin(3 * np.pi * frequency * t)
    fade = np.minimum(1, np.minimum(t, t[::-1]) * 50)
    out = io.BytesIO()
    soundfile.write(out, np.stack([left, right], 1) * 0.4 * fade[:, None], rate, format=form,
                    subtype="PCM_16")
    return out.getvalue()


def cover(number):
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (600, 600), ((number * 53) % 200 + 30, (number * 97) % 200 + 30,
                                          (number * 31) % 200 + 30))
    draw = ImageDraw.Draw(image)
    for i in range(6):
        box = 60 + 40 * i
        draw.ellipse((box, box, 600 - box, 600 - box), outline="white", width=6)
    out = io.BytesIO()
    image.save(out, "JPEG", quality=88)
    return out.getvalue()


class MusicServer:
    """OpenSubsonic with `albums` albums of `songs` songs."""

    def __init__(self, albums=300, songs=4, seconds=8, token_auth=True):
        self.token_auth, self.seconds = token_auth, seconds
        self.albums = [self._album(i, songs) for i in range(albums)]
        self.by_song = {s["id"]: s for a in self.albums for s in a["song"]}
        self.audio, self.covers = {}, {}
        self.calls, self.scrobbles, self.streams = [], [], []
        self.offline = False
        self.delay = 0.0
        self.cut = {}  # song: bytes after which its next download breaks
        self.slow = None  # bytes a second
        self.starred, self.added, self.asked = {"so-1-1"}, [], []

    def _known(self, song):
        """A song as the lists have it: when it came, and whether it is a favourite."""
        number = int(song["id"].split("-")[1])
        extra = {"created": f"2026-01-01T{number // 60:02}:{number % 60:02}:00Z", "year": 1980 + number % 45}
        return song | extra | ({"starred": "2026-01-01T00:00:00Z"} if song["id"] in self.starred else {})

    def _star(self, q):
        self.starred.add(q["id"])
        return {}

    def _unstar(self, q):
        self.starred.discard(q["id"])
        return {}

    def _updatePlaylist(self, q):
        self.added.append((q["playlistId"], q["songIdToAdd"]))
        return {}

    def _album(self, i, songs):
        artist = ARTISTS[i % len(ARTISTS)]
        name = f"Album {i:04d}"
        return {"id": f"al-{i}", "name": name, "artist": artist, "artistId": f"ar-{i % len(ARTISTS)}",
                "coverArt": f"al-{i}", "year": 1980 + i % 45, "songCount": songs, "song": [
                    {"id": f"so-{i}-{n}", "title": f"Song {n + 1} of {i:04d}", "artist": artist,
                     "artistId": f"ar-{i % len(ARTISTS)}", "album": name, "albumId": f"al-{i}", "coverArt": f"al-{i}", "track": n + 1,
                     "duration": self.seconds, "suffix": "flac", "contentType": "audio/flac",
                     "samplingRate": 48000 if n == 3 else RATE, "bitDepth": 16, "bitRate": 700}
                    for n in range(songs)]}

    def app(self):
        app = web.Application()
        app.router.add_get("/rest/{method}", self._call)
        return app

    def _refuse(self, code, message):
        return self._answer({"status": "failed", "error": {"code": code, "message": message}})

    def _answer(self, body):
        return web.json_response({"subsonic-response": {
            "status": "ok", "version": "1.16.1", "type": "test", "openSubsonic": True, **body}})

    def _auth(self, q):
        if q.get("u") != USER:
            return 40
        if "t" in q:
            if not self.token_auth:
                return 41
            wanted = hashlib.md5((PASSWORD + q["s"]).encode()).hexdigest()
            return 0 if q["t"] == wanted else 40
        return 0 if q.get("p") == "enc:" + PASSWORD.encode().hex() else 40

    async def _call(self, request):
        method = request.match_info["method"].removesuffix(".view")
        q = request.query
        self.calls.append(method)
        if self.offline:
            request.transport.abort()
            raise web.HTTPServiceUnavailable()
        if self.delay:
            await asyncio.sleep(self.delay)
        if code := self._auth(q):
            return self._refuse(code, "Wrong username or password")
        if method == "stream":
            self.asked.append((q.get("format"), q.get("maxBitRate")))
            return await self._stream(request, q["id"])
        if method == "getCoverArt":
            number = int(q["id"].split("-")[1])
            if number not in self.covers:
                self.covers[number] = await asyncio.to_thread(cover, number)
            return web.Response(body=self.covers[number], content_type="image/jpeg")
        return self._answer(getattr(self, f"_{method}", lambda q: {})(q))

    def _brief(self, album):
        return {k: v for k, v in album.items() if k != "song"}

    def _getScanStatus(self, q):
        return {"scanStatus": {"scanning": False, "count": len(self.by_song)}}

    def _getAlbumList2(self, q):
        at, size = int(q.get("offset", 0)), int(q.get("size", 10))
        return {"albumList2": {"album": [self._brief(a) for a in self.albums[at : at + size]]}}

    def _getArtists(self, q):
        return {"artists": {"index": [{"name": a[0], "artist": [
            {"id": f"ar-{i}", "name": a, "albumCount": len(self.albums[i :: len(ARTISTS)])}]}
            for i, a in enumerate(ARTISTS)]}}

    def _getArtist(self, q):
        i = int(q["id"].split("-")[1])
        return {"artist": {"id": q["id"], "name": ARTISTS[i],
                           "album": [self._brief(a) for a in self.albums[i :: len(ARTISTS)]]}}

    def _getAlbum(self, q):
        return {"album": self.albums[int(q["id"].split("-")[1])]}

    def _getPlaylists(self, q):
        return {"playlists": {"playlist": [{"id": "pl-1", "name": "Onderweg", "songCount": 6}]}}

    def _getPlaylist(self, q):
        return {"playlist": {"id": "pl-1", "name": "Onderweg", "songCount": 6,
                             "entry": [a["song"][0] for a in self.albums[:6]]}}

    def _search3(self, q):
        text = q.get("query", "").lower()
        at, size = int(q.get("songOffset", 0)), int(q.get("songCount", 20))
        songs = [s for s in self.by_song.values() if text in f"{s['title']} {s['artist']}".lower()]
        found = {"song": [self._known(s) for s in songs[at : at + size]]}
        if text:
            found["album"] = [self._brief(a) for a in self.albums if text in a["name"].lower()][: int(q["albumCount"])]
            found["artist"] = [{"id": f"ar-{i}", "name": a} for i, a in enumerate(ARTISTS) if text in a.lower()]
        return {"searchResult3": found}

    def _getStarred2(self, q):
        return {"starred2": {"song": [self.by_song[s] for s in sorted(self.starred)]}}

    def _scrobble(self, q):
        self.scrobbles.append((q["id"], q.get("submission")))
        return {}

    async def _stream(self, request, song):
        if song not in self.by_song:
            raise web.HTTPNotFound()
        if song not in self.audio:
            number = int(song.split("-")[1]) * 4 + int(song.split("-")[2])
            self.audio[song] = await asyncio.to_thread(
                tone, 220 * 2 ** (number % 24 / 12), self.seconds, self.by_song[song]["samplingRate"])
        data = self.audio[song]
        match = re.match(r"bytes=(\d+)-", request.headers.get("Range", ""))
        start = int(match[1]) if match else 0
        self.streams.append((song, start))
        response = web.StreamResponse(status=206 if match else 200)
        response.content_type = "audio/flac"
        response.content_length = len(data) - start
        if match:
            response.headers["Content-Range"] = f"bytes {start}-{len(data) - 1}/{len(data)}"
        await response.prepare(request)
        cut = self.cut.pop(song, None)
        for at in range(start, len(data), 16384):
            if cut is not None and at - start >= cut or self.offline:
                request.transport.abort()
                return response
            try:
                await response.write(data[at : at + 16384])
            except ConnectionError:
                return response  # the player went to another song
            if self.slow:
                await asyncio.sleep(16384 / self.slow)
        return response


class WebDavServer:
    def __init__(self):
        self.files = {"Live/01 - Opening.flac": tone(330, 4), "Live/02 - Tweede.flac": tone(392, 4),
                      "Live/cover.jpg": cover(7), "Losse track.flac": tone(262, 3)}

    def app(self):
        app = web.Application()
        app.router.add_route("*", "/dav/{path:.*}", self._handle)
        return app

    async def _handle(self, request):
        import base64

        wanted = "Basic " + base64.b64encode(f"{USER}:{PASSWORD}".encode()).decode()
        if request.headers.get("Authorization") != wanted:
            raise web.HTTPUnauthorized()
        path = unquote(request.match_info["path"])
        if request.method != "PROPFIND":
            if path not in self.files:
                raise web.HTTPNotFound()
            data = self.files[path]
            match = re.match(r"bytes=(\d+)-", request.headers.get("Range", ""))
            start = int(match[1]) if match else 0
            headers = {"Content-Range": f"bytes {start}-{len(data) - 1}/{len(data)}"} if match else {}
            return web.Response(status=206 if match else 200, body=data[start:], headers=headers)
        from urllib.parse import quote

        names = {}
        for name, data in self.files.items():
            if name.startswith(path):
                first, _, rest = name[len(path) :].partition("/")
                names[first + ("/" if rest else "")] = 0 if rest else len(data)
        body = '<?xml version="1.0"?><d:multistatus xmlns:d="DAV:">'
        for name, size in {"": 0, **names}.items():
            kind = "<d:collection/>" if not name or name.endswith("/") else ""
            body += (f"<d:response><d:href>/dav/{quote(path + name)}</d:href><d:propstat><d:prop>"
                     f"<d:resourcetype>{kind}</d:resourcetype><d:getcontentlength>{size}"
                     f"</d:getcontentlength></d:prop></d:propstat></d:response>")
        return web.Response(status=207, text=body + "</d:multistatus>", content_type="application/xml")


class SpotifyServer:
    """The Web API as the February 2026 changelog leaves it, and the accounts
    service with PKCE."""

    def __init__(self):
        self.refresh, self.codes, self.calls = "refresh-1", {}, []
        self.issued = 0
        self.plays, self.devices = [], [{"id": "dev-ipod", "name": "iPod", "is_active": False}]
        self.moves = []  # devices the music went to
        self.limit = 0  # answers this many calls with 429 first
        self.used_up = False  # the quota of a personal app
        self.url = ""
        self.liked, self.added = {"spotify:track:t3"}, []
        self.scope = "user-library-read user-library-modify playlist-modify-private"

    def app(self):
        app = web.Application()
        app.router.add_get("/authorize", self._authorize)
        app.router.add_post("/api/token", self._token)
        app.router.add_get("/cover/{n}", self._cover)
        app.router.add_route("*", "/v1/{path:.*}", self._api)
        return app

    async def _cover(self, request):
        return web.Response(body=cover(int(request.match_info["n"])), content_type="image/jpeg")

    async def _authorize(self, request):
        q = request.query
        assert q["code_challenge_method"] == "S256"
        self.codes["code-1"] = q["code_challenge"], q["redirect_uri"]
        raise web.HTTPFound(f"{q['redirect_uri']}?code=code-1&state={q['state']}")

    async def _token(self, request):
        import base64

        form = await request.post()
        if form["grant_type"] == "authorization_code":
            challenge, redirect = self.codes.pop(form["code"], (None, None))
            digest = hashlib.sha256(form["code_verifier"].encode()).digest()
            good = challenge == base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
            if not good or redirect != form["redirect_uri"]:
                return web.json_response({"error": "invalid_grant"}, status=400)
        elif form["refresh_token"] != self.refresh:
            return web.json_response({"error": "invalid_grant"}, status=400)
        self.issued += 1
        return web.json_response({"access_token": f"token-{self.issued}", "expires_in": 3600,
                                  "refresh_token": self.refresh, "token_type": "Bearer", "scope": self.scope})

    def track(self, n):
        return {"uri": f"spotify:track:t{n}", "id": f"t{n}", "name": f"Spotify Song {n}", "type": "track",
                "duration_ms": 180000 + n * 1000, "explicit": n % 5 == 0,
                "artists": [{"name": "Test Artist", "id": "a1", "uri": "spotify:artist:a1"}],
                "album": self.album(n % 7)}

    def album(self, n):
        return {"id": f"b{n}", "uri": f"spotify:album:b{n}", "name": f"Spotify Album {n}",
                "artists": [{"name": "Test Artist"}],
                "images": [{"url": f"{self.url}/cover/{n}", "width": w} for w in (640, 300, 64)]}

    async def _api(self, request):
        path, q = request.match_info["path"], request.query
        self.calls.append((request.method, path))
        if request.headers.get("Authorization") != f"Bearer token-{self.issued}":
            return web.json_response({"error": {"status": 401}}, status=401)
        if self.used_up:
            return web.json_response({"error": {"status": 429, "reason": "QUOTA_EXCEEDED"}}, status=429,
                                     headers={"Retry-After": "18000"})
        if self.limit:
            self.limit -= 1
            return web.json_response({"error": {"status": 429}}, status=429, headers={"Retry-After": "1"})
        at, size = int(q.get("offset", 0)), int(q.get("limit", 20))

        def page(items):
            return web.json_response({"items": items[at : at + size], "total": len(items)})

        if path == "search":
            assert size <= 10, "the Personal tier allows ten"
            return web.json_response({
                "tracks": {"items": [self.track(n) for n in range(size)]},
                "albums": {"items": [self.album(n) for n in range(3)]},
                "artists": {"items": [{"id": "a1", "name": "Test Artist", "images": []}]},
                "playlists": {"items": [None, {"id": "p1", "uri": "spotify:playlist:p1", "name": "Mix", "images": None}]}})
        if path == "me":
            return web.json_response({"id": "ann", "display_name": "Ann"})
        if path in ("me/library", "me/library/contains"):
            uris = q["uris"].split(",")
            if request.method == "GET":
                return web.json_response([uri in self.liked for uri in uris])
            if "user-library-modify" not in self.scope:
                return web.json_response({"error": {"status": 403, "message": "Insufficient client scope"}}, status=403)
            self.liked = self.liked | set(uris) if request.method == "PUT" else self.liked - set(uris)
            return web.Response(status=200)
        if path == "playlists/p1/items" and request.method == "POST":
            self.added += (await request.json())["uris"]
            return web.json_response({"snapshot_id": "s"}, status=201)
        if path == "me/tracks":
            return page([{"track": self.track(n), "added_at": f"2026-01-{28 - n // 5:02}T00:00:{59 - n % 5:02}Z"}
                         for n in range(120)])
        if path == "me/playlists":
            return page([{"id": "p1", "uri": "spotify:playlist:p1", "name": "Mijn Mix",
                          "images": [{"url": f"{self.url}/cover/5", "width": None}],
                          "owner": {"display_name": "Ann", "id": "ann"}},
                         {"id": "p2", "uri": "spotify:playlist:p2", "name": "Van een ander", "images": None,
                          "owner": {"display_name": "Spotify", "id": "spotify"}}])
        if path == "playlists/p1/items":
            return page([{"item": self.track(n)} for n in range(30)] + [{"item": None}])
        if path == "me/albums":
            return page([{"album": self.album(n)} for n in range(7)])
        if path.startswith("albums/"):
            return page([{k: v for k, v in self.track(n).items() if k != "album"} for n in range(9)])
        if path == "me/following":
            return web.json_response({"artists": {"items": [
                {"id": f"a{n}", "name": name} for n, name in enumerate(ARTISTS)], "cursors": {"after": None}}})
        if path == "me/top/artists":
            return page([{"id": f"a{n}", "name": name} for n, name in enumerate(ARTISTS[:3])])
        if path == "me/top/tracks":
            return page([self.track(n) for n in range(20)])
        if path == "me/player/recently-played":
            return web.json_response({"items": [{"track": self.track(n)} for n in (4, 2, 4, 9)]})
        if path.startswith("artists/"):
            return page([self.album(n) for n in range(4)])
        if path == "me/player/devices":
            return web.json_response({"devices": self.devices})
        if path == "me/player/queue":
            return web.json_response({"currently_playing": self.track(3),
                                      "queue": [self.track(n) for n in range(4, 8)]})
        if path == "me/player" and request.method == "PUT":
            self.moves += (await request.json())["device_ids"]
            if self.moves[-1] == "dev-ipod" and self.plays:
                await self.soloist.begin(self.plays[-1][1])
            return web.Response(status=204)
        if path == "me/player" and self.plays:
            device, body = self.plays[-1]
            name = next((d["name"] for d in self.devices if d["id"] == device), "")
            number = int(body["offset"]["uri"].rsplit("t", 1)[1])
            self.position = body.get("position_ms", 0)
            return web.json_response({"item": self.track(number), "is_playing": True, "progress_ms": 1000,
                                      "device": {"name": name}})
        if path == "me/player/play" and request.method == "PUT":
            self.plays.append((q.get("device_id"), await request.json()))
            if not self.soloist and self.no_device:
                return web.json_response({"error": {"status": 404, "reason": "NO_ACTIVE_DEVICE"}}, status=404)
            if self.soloist and q.get("device_id") == "dev-ipod":
                await self.soloist.begin(self.plays[-1][1])
            return web.Response(status=204)
        return web.json_response({"error": {"status": 404, "reason": "NOT_FOUND"}}, status=404)

    soloist = None
    no_device = False


class SoloistServer:
    """Soloist's WebSocket API over a pretended session. fake_soloist.py
    runs one as the `soloist` program."""

    def __init__(self, logged_in=True):
        self.logged_in, self.clients, self.commands = logged_in, set(), []
        self.item, self.status, self.at, self.since = None, "idle", 0, time.time()
        self.active = False

    def app(self):
        app = web.Application()
        app.router.add_get("/", self._socket)
        return app

    def _auth(self):
        return {"type": "auth_state", "logged_in": self.logged_in, "is_active": self.active,
                "device_name": "iPod"}

    def _position(self):
        at = self.at + (time.time() - self.since) * 1000 * (self.status == "playing")
        return {"position_ms": int(at), "timestamp_ms": int(time.time() * 1000),
                "speed": 1.0 if self.status == "playing" else 0.0}

    def _state(self):
        return {"type": "playback_state", "status": self.status, "item": self.item or {},
                "audio_quality": {"tier": "very_high", "source_bit_depth": None},
                "position": self._position(), "options": self.options()}

    shuffled, repeat, smart = False, "off", False

    def options(self):
        return {"shuffle": self.shuffled, "repeat": self.repeat, "playback_speed": 1.0,
                "modes": {"context_enhancement": "RECOMMENDATION" if self.smart else "NONE"}}

    def entity(self, uri):
        return {"uri": uri, "entity_type": "track", "decorations": {
            "identity": {"name": f"Soloist plays {uri.rsplit(':', 1)[1]}"},
            "visual_identity": {"cover": []},
            "parent": {"entity": {"decorations": {"identity": {"name": "An Album"}}}},
            "creators": [{"entity": {"uri": "spotify:artist:a1", "decorations": {"identity": {"name": "Test Artist"}}}}],
            "playback": {"duration_ms": 200000}}}

    async def _socket(self, request):
        socket = web.WebSocketResponse()
        await socket.prepare(request)
        self.clients.add(socket)
        await socket.send_json(self._auth())
        async for message in socket:
            body = json.loads(message.data)
            assert body["type"] == "command"
            self.commands.append(body["command"])
            await self.command(body)
            await socket.send_json({"type": "command_result", "command": body["command"]})
        self.clients.discard(socket)
        return socket

    async def tell(self, event):
        for client in list(self.clients):
            await client.send_json(event)

    async def begin(self, body):
        uri = (body.get("offset") or {}).get("uri") or body["uris"][0]
        await self.command({"command": "play", "uri": uri})

    async def command(self, body):
        name = body["command"]
        self.at = self._position()["position_ms"]
        self.since = time.time()
        if name in ("play", "activate", "deactivate") and self.active != (name != "deactivate"):
            self.active = name != "deactivate"
            await self.tell({"type": "device_changed", "is_active": self.active, "device_name": "iPod"})
        if name == "deactivate" and self.item:
            self.status = "paused"
        if name == "play":
            if body.get("uri"):
                self.item, self.at = self.entity(body["uri"]), 0
                await self.tell({"type": "track_changed", "item": self.item})
            self.status = "playing"
        elif name == "pause":
            self.status = "paused"
        elif name in ("set_shuffle", "set_repeat_track", "set_repeat_context"):
            if name == "set_shuffle":
                self.shuffled = body["enabled"]
            elif body["enabled"]:
                self.repeat = name.removeprefix("set_repeat_")
            elif self.repeat == name.removeprefix("set_repeat_"):
                self.repeat = "off"
            await self.tell({"type": "options_changed", "options": self.options()})
        elif name == "seek":
            self.at = body["position_ms"]
            await self.tell({"type": "position_sync", "position": self._position()})
        elif name in ("skip_next", "skip_prev"):
            self.item, self.at = self.entity(f"spotify:track:{name}"), 0
            await self.tell({"type": "track_changed", "item": self.item})
        await self.tell(self._state())


async def serve(app, host="127.0.0.1", port=0, context=None):
    """(runner, port)"""
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, host, port, ssl_context=context)
    await site.start()
    return runner, site._server.sockets[0].getsockname()[1]
