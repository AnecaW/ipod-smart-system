# SPDX-License-Identifier: GPL-3.0-only
"""The OpenSubsonic client, for Navidrome, Subsonic and Mornye Link."""

import functools
import hashlib
import secrets

import aiohttp
from yarl import URL

from ..language import Text as T
from ..model import (Art, HeadedNode, OnceNode, PagedNode, Problem, Row, StaticNode, Track,
                     length)
from ..protocol_ids import Look, Result, RowFlag, RowKind, Service
from ..sorting import Sorted
from ..stream import CHUNK, Gone, Source

TIMEOUT = aiohttp.ClientTimeout(total=20, connect=6)
STREAM = aiohttp.ClientTimeout(total=None, connect=6, sock_read=20)
AUTH_ERRORS = {40, 41, 42, 43, 44, 50}


class SubsonicError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class Subsonic:
    """One server. `fingerprint` pins the certificate of a Mornye host."""

    def __init__(self, address, user="", secret="", auth="token", fingerprint=None):
        url = URL(address)
        if not url.scheme or not url.host:
            raise Problem(Result.NOT_FOUND, "The address is not complete.")
        path = url.path.rstrip("/")
        self.base = url.with_path(path if path.endswith("/rest") else path + "/rest")
        self.user, self.secret, self.auth = user, secret, auth
        self.ssl = aiohttp.Fingerprint(bytes.fromhex(fingerprint)) if fingerprint else True
        self.http = aiohttp.ClientSession(timeout=TIMEOUT)
        self.count = None
        self.limit = lambda: 0  # the most kbps of a song, 0 for the file itself

    async def close(self):
        await self.http.close()

    def url(self, method, **arguments):
        query = {"v": "1.16.1", "c": "iPod", "f": "json", **arguments}
        if self.auth == "apikey":
            query["apiKey"] = self.secret
        elif self.auth == "password":
            query |= {"u": self.user, "p": "enc:" + self.secret.encode().hex()}
        else:
            salt = secrets.token_hex(12)
            token = hashlib.md5((self.secret + salt).encode()).hexdigest()
            query |= {"u": self.user, "s": salt, "t": token}
        return (self.base / f"{method}.view").with_query({k: str(v) for k, v in query.items()})

    async def call(self, method, **arguments):
        async with self.http.get(self.url(method, **arguments), ssl=self.ssl) as response:
            if response.status != 200:
                raise SubsonicError(-response.status, f"server returned {response.status}")
            body = await response.json(content_type=None)
        answer = body.get("subsonic-response") if isinstance(body, dict) else None
        if not isinstance(answer, dict):
            raise SubsonicError(-1, "not a Subsonic server")
        if answer.get("status") != "ok":
            error = answer.get("error") or {}
            raise SubsonicError(int(error.get("code", 0)), error.get("message", ""))
        return answer

    async def connect(self):
        """Signs in; a server that takes no token gets the password form, as
        Mornye does for LDAP accounts (error 41)."""
        try:
            await self.call("ping")
        except SubsonicError as error:
            if error.code != 41 or self.auth != "token":
                raise
            self.auth = "password"
            await self.call("ping")
        try:
            self.count = (await self.call("getScanStatus"))["scanStatus"].get("count")
        except (SubsonicError, KeyError):
            self.count = None  # not every account may ask

    async def picture(self, cover, size=300):
        async with self.http.get(self.url("getCoverArt", id=cover, size=size),
                                 ssl=self.ssl) as response:
            if response.status != 200 or response.content_type.startswith(("text", "application")):
                return None
            return await response.read()

    async def scrobble(self, song, submission):
        try:
            await self.call("scrobble", id=song, submission=str(submission).lower())
        except (SubsonicError, aiohttp.ClientError, TimeoutError):
            pass  # the history of a server that is away can wait


class SongSource(Source):
    """The file as the server stores it: `format=raw` asks for no transcoding.
    With a limit under Streaming Quality, a file above it comes as MP3, but not
    when it is to be kept."""

    def __init__(self, server, song, kbps=0, original=False):
        self.server, self.song, self.kbps, self.original = server, song, kbps, original
        self.asked = None  # one song keeps the quality it began with

    def _wanted(self):
        limit = self.server.limit()
        if limit and not self.original and (not self.kbps or self.kbps > limit):
            return {"format": "mp3", "maxBitRate": limit}
        return {"format": "raw"}

    async def open(self, start):
        headers = {"Range": f"bytes={start}-"} if start else {}
        if not start or self.asked is None:
            self.asked = self._wanted()
        response = await self.server.http.get(
            self.server.url("stream", id=self.song, **self.asked), headers=headers,
            ssl=self.server.ssl, timeout=STREAM)
        if response.status in (401, 403, 404, 410) or response.content_type.startswith("text"):
            response.close()
            raise Gone()
        if response.status not in (200, 206):
            response.close()
            raise ConnectionError(f"server returned {response.status}")
        length = response.content_length
        size = length + start if length is not None and response.status == 206 else length
        skip = start if response.status == 200 else 0  # a server without ranges

        async def body():
            left = skip
            try:
                async for chunk in response.content.iter_chunked(CHUNK):
                    if left:
                        cut = min(left, len(chunk))
                        chunk, left = chunk[cut:], left - cut
                    if chunk:
                        yield chunk
            finally:
                response.close()

        return size, body()


def facts(entry):
    """What a list can be sorted by, beside its texts."""
    return {"added": entry.get("created") or "", "year": entry.get("year") or ""}


def quality(song):
    """"FLAC 24-bit 96 kHz", or a rate for lossy files."""
    name = (song.get("suffix") or "").upper()
    rate = song.get("samplingRate")
    if name in {"FLAC", "ALAC", "WAV", "AIFF", "WV", "APE", "DSF"} and rate:
        depth = f" {song['bitDepth']}-bit" if song.get("bitDepth") else ""
        return f"{name}{depth} {rate / 1000:g} kHz"
    return f"{name} {song['bitRate']} kbps" if song.get("bitRate") else name


class Library:
    """The lists of one server."""

    service = Service.MORNYE

    def __init__(self, server_id, name, client, options):
        self.id, self.name, self.client = server_id, name, client
        self.options, self.vault = options, options.vault
        client.limit = lambda: options.streaming

    def _key(self, *parts):
        return "/".join(("mornye", self.id, *map(str, parts)))

    def art(self, cover):
        if not cover:
            return None
        return Art(self._key("cover", cover), lambda: self.client.picture(cover))

    def track(self, song):
        return Track(
            key=self._key("song", song["id"]), title=song.get("title") or "Unknown",
            artist=song.get("displayArtist") or song.get("artist") or "",
            album=song.get("album") or "", duration_ms=int(song.get("duration") or 0) * 1000,
            art=self.art(song.get("coverArt")), quality=quality(song),
            source=SongSource(self.client, song["id"], int(song.get("bitRate") or 0)),
            suffix=song.get("suffix") or "", favourite=bool(song.get("starred")),
            like=lambda on: self.client.call("star" if on else "unstar", id=song["id"]),
            playlists=lambda: self.playlists_for(song["id"]),
            album_node=(lambda: AlbumNode(self, song["albumId"], song.get("album") or "Album"))
            if song.get("albumId") else None,
            artist_node=(lambda: ArtistNode(self, song["artistId"], song.get("artist") or "Artist"))
            if song.get("artistId") else None)

    def song_row(self, song):
        track = self.track(song)
        return Row(RowKind.TRACK, track.title, track.artist, track, track.art, facts=facts(song))

    def album_row(self, album):
        node = AlbumNode(self, album["id"], album.get("name") or album.get("title") or "Album")
        return Row(RowKind.NODE, node.title, album.get("artist") or "", node,
                   self.art(album.get("coverArt")), facts=facts(album))

    def artist_row(self, artist):
        count = artist.get("albumCount")
        node = ArtistNode(self, artist["id"], artist.get("name") or "Artist", count == 1)
        detail = "" if not count else T("1 Album") if count == 1 else T("%s Albums", count)
        return Row(RowKind.NODE, node.title, detail, node, flags=RowFlag.ARTIST)

    async def _album_rows(self, kind, offset, count):
        answer = await self.client.call("getAlbumList2", type=kind, size=count, offset=offset)
        return [self.album_row(a) for a in answer.get("albumList2", {}).get("album", [])]

    def albums(self, kind, title, cover_flow=False):
        def fetch(offset, count):
            return self._album_rows(kind, offset, count)

        suffix = "flow" if cover_flow else "list"
        node = PagedNode(self._key("albums", kind, suffix), title, fetch, look=Look.COVERS,
                         cover_flow=cover_flow)
        if cover_flow or kind != "alphabeticalByName":
            return node
        return Sorted(node, ("title", "artist", "added", "year"), self.vault)

    def all_albums(self):
        """As Music > Albums, which begins with All Songs."""
        songs = self.songs()
        count = T("%s Songs", self.client.count) if self.client.count else ""
        return HeadedNode(Row(RowKind.NODE, T("All Songs"), count, songs),
                          self.albums("alphabeticalByName", T("Albums")))

    def songs(self):
        async def fetch(offset, count):
            answer = await self.client.call("search3", query="", songCount=count,
                                            songOffset=offset, artistCount=0, albumCount=0)
            songs = answer.get("searchResult3", {}).get("song", [])
            return [self.song_row(s) for s in songs if not s.get("isVideo")]

        node = PagedNode(self._key("songs"), T("Songs"), fetch, total=self.client.count, look=Look.SONGS)
        node.plain = Look.LINES
        return Sorted(node, ("title", "artist", "album", "added", "year"), self.vault)

    def search_node(self, query):
        """In the order of Apple's Search: artists, albums, songs."""
        async def fetch():
            answer = await self.client.call("search3", query=query, artistCount=20, albumCount=30,
                                            songCount=100)
            found = answer.get("searchResult3", {})
            return [make(entry) for key, make in (("artist", self.artist_row),
                                                  ("album", self.album_row),
                                                  ("song", self.song_row))
                    for entry in found.get(key, [])]

        return OnceNode(self._key("search", query), query, fetch, Look.COVERS)

    def playlists(self):
        async def fetch():
            answer = await self.client.call("getPlaylists")
            return [Row(RowKind.NODE, p.get("name") or "Playlist",
                        T("1 Song") if p.get("songCount") == 1
                        else T("%s Songs", p.get("songCount", 0)), self.playlist(p),
                        self.art(p.get("coverArt")), facts=facts(p))
                    for p in answer.get("playlists", {}).get("playlist", [])]

        node = OnceNode(self._key("playlists"), T("Playlists"), fetch, Look.COVERS)
        node.plain = Look.ICONS
        return Sorted(node, ("title", "added"), self.vault)

    def playlist(self, playlist):
        node = PlaylistNode(self, playlist)
        return Sorted(node, ("title", "artist", "album", "added", "year"), self.vault, T("Playlist Order"))

    def playlists_for(self, song):
        """Where a song can go."""
        async def fetch():
            answer = await self.client.call("getPlaylists")
            return [Row(RowKind.ACTION, p.get("name") or "Playlist", "", functools.partial(self._add, p, song))
                    for p in answer.get("playlists", {}).get("playlist", []) if not p.get("readonly")]

        return OnceNode(self._key("add", song), T("Add to Playlist"), fetch)

    async def _add(self, playlist, song):
        await self.client.call("updatePlaylist", playlistId=playlist["id"], songIdToAdd=song)
        return T("Added to %s.", playlist.get("name") or "Playlist")

    def artists(self):
        """As Music > Artists, which begins with All Albums."""
        async def fetch():
            answer = await self.client.call("getArtists")
            return [self.artist_row(a) for index in answer.get("artists", {}).get("index", [])
                    for a in index.get("artist", [])]

        everything = Row(RowKind.NODE, T("All Albums"), "", self.albums("alphabeticalByName", T("Albums")))
        node = OnceNode(self._key("artists"), T("Artists"), fetch, Look.NAMES)
        return HeadedNode(everything, Sorted(node, ("title",), self.vault))

    def favourites(self):
        async def fetch():
            found = (await self.client.call("getStarred2")).get("starred2", {})
            return ([self.album_row(a) for a in found.get("album", [])]
                    + [self.song_row(s) for s in found.get("song", [])])

        return OnceNode(self._key("starred"), T("Favourites"), fetch, Look.COVERS)

    def home(self):
        nodes = [self.albums("newest", T("Recently Added")),
                 self.albums("recent", T("Recently Played")),
                 self.albums("frequent", T("Most Played")),
                 # Every request draws anew, so there is no second page.
                 OnceNode(self._key("random"), T("Something Different"),
                          lambda: self._album_rows("random", 0, 50), Look.COVERS),
                 self.favourites()]
        return StaticNode(self._key("home"), T("Home"),
                          [Row(RowKind.NODE, n.title, "", n) for n in nodes], Look.NAMES)

    def root(self):
        flow = self.albums("alphabeticalByName", T("Albums"), cover_flow=True)

        def node(n):
            return Row(RowKind.NODE, n.title, "", n)

        rows = [
            Row(RowKind.COVER_FLOW, "Cover Flow", "", flow),
            node(self.home()),
            Row(RowKind.SEARCH, T("Search"), "", int(self.service)),
            node(self.artists()),
            node(self.all_albums()),
            node(self.songs()),
            node(self.playlists()),
            node(self.albums("recent", T("Recently Played"))),
        ]
        settings = node(StaticNode(self._key("settings"), T("Settings"), self.options.mornye_rows, Look.VALUES))
        return StaticNode(self._key(), self.name,
                          lambda: [*rows, *self.options.downloads_row(), settings], Look.MENU)

    async def album_songs(self, album):
        """Their length is what Apple's Cover Flow has beside them."""
        answer = await self.client.call("getAlbum", id=album)
        tracks = [self.track(s) for s in answer["album"].get("song", []) if not s.get("isVideo")]
        return [Row(RowKind.TRACK, t.title, length(t.duration_ms), t, t.art) for t in tracks]


class AlbumNode(OnceNode):
    look = Look.TITLES
    downloadable = True

    def __init__(self, library, album, title):
        super().__init__(library._key("album", album), title, lambda: library.album_songs(album))


class PlaylistNode(OnceNode):
    look, plain = Look.SONGS, Look.LINES
    downloadable = True

    def __init__(self, library, playlist):
        async def fetch():
            answer = await library.client.call("getPlaylist", id=playlist["id"])
            return [library.song_row(s) for s in answer["playlist"].get("entry", [])]

        super().__init__(library._key("playlist", playlist["id"]),
                         playlist.get("name") or "Playlist", fetch)


class ArtistNode(OnceNode):
    """The albums, or the songs right away when there is a single one, as
    Music > Artists has it."""

    def __init__(self, library, artist, title, single=False):
        async def fetch():
            answer = await library.client.call("getArtist", id=artist)
            albums = answer["artist"].get("album", [])
            if single and len(albums) == 1:
                return await library.album_songs(albums[0]["id"])
            return [library.album_row(a) for a in albums]

        super().__init__(library._key("artist", artist), title, fetch,
                         Look.TITLES if single else Look.COVERS)


def explain(error):
    """A Problem for what a request raised."""
    if isinstance(error, Problem):
        return error
    if isinstance(error, SubsonicError):
        if error.code in AUTH_ERRORS or error.code in (-401, -403):
            return Problem(Result.BAD_SECRET, "Check the user name and password.")
        if error.code < 0:
            return Problem(Result.NOT_FOUND, "No music server answers there.")
        return Problem(Result.FAILED, str(error))
    if isinstance(error, aiohttp.ServerFingerprintMismatch):
        return Problem(Result.FAILED, "The server's certificate changed. Pair it again.")
    if isinstance(error, aiohttp.ClientConnectorCertificateError):
        return Problem(Result.FAILED, "The server's certificate is not trusted.")
    if isinstance(error, TimeoutError):
        return Problem(Result.TIMEOUT, "The server did not answer.")
    if isinstance(error, (aiohttp.ClientError, OSError)):
        return Problem(Result.OFFLINE, "The server is out of reach.")
    return None
