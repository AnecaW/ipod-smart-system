# SPDX-License-Identifier: GPL-3.0-only
"""The page a phone opens from the QR code on the iPod: a client id and a
Soloist key are too long for a clickwheel. It exists for ten minutes, on a
random address, over HTTPS with the Raspberry Pi's own certificate."""

import asyncio
import datetime
import html
import logging
import secrets
import socket
import ssl

from aiohttp import web

from .model import Problem

log = logging.getLogger("ipodlink.signin")
PORT, OPEN_S = 8443, 600
REFUSALS = {  # what Spotify's documentation says its answers mean
    "access_denied": "Spotify says the request was declined: Cancel was chosen, or the page was closed. Try "
                     "again and choose <b>Agree</b>, signed in with the account that made the app.",
    "invalid_scope": "Spotify does not know one of the permissions this iPod asks for. Update the software "
                     "on the Raspberry Pi.",
    # Its documentation only says "an internal error". Developers get it for this:
    "server_error": "Spotify gives this answer when the account you signed in with is not on your app's list. "
                    "In the <a href='https://developer.spotify.com/dashboard'>dashboard</a>, open your app, then "
                    "<b>Settings &gt; User Management</b>, and add the name and e-mail address of your Spotify "
                    "account, also when the app is your own. Check there too that <b>Web API</b> is ticked and "
                    "that the app's owner has Premium. Wait a minute and try again.",
}
STYLE = """body{font:17px -apple-system,system-ui,sans-serif;max-width:30em;margin:2em auto;
padding:0 1.2em;color:#1d1d1f}input{font:inherit;width:100%;box-sizing:border-box;padding:.6em;
border:1px solid #b5b5ba;border-radius:.6em;margin:.4em 0 1em}button{font:inherit;color:#fff;
background:#0a66d8;border:0;border-radius:.6em;padding:.7em 1.4em}code{background:#f0f0f3;
padding:.1em .3em;border-radius:.3em;word-break:break-all}p{line-height:1.45}"""


def certificate(directory, host):
    """A certificate for `host`, made once."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    path = directory / "signin.pem"
    if not path.exists():
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, host)])
        now = datetime.datetime.now(datetime.timezone.utc)
        made = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
                .public_key(key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(now - datetime.timedelta(days=2))
                .not_valid_after(now + datetime.timedelta(days=3650))
                .add_extension(x509.SubjectAlternativeName([x509.DNSName(host)]), False)
                .sign(key, hashes.SHA256()))
        path.touch(mode=0o600)
        path.write_bytes(
            key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                              serialization.NoEncryption())
            + made.public_bytes(serialization.Encoding.PEM))
    return path


class SignIn:
    def __init__(self, spotify, directory, host=None, port=PORT):
        self.spotify, self.directory, self.port = spotify, directory, port
        self.host = host or f"{socket.gethostname()}.local"
        self.runner = self.closing = None
        self.path = ""
        self.on_done = lambda: None

    @property
    def redirect(self):
        return f"https://{self.host}:{self.port}/callback"

    async def open(self):
        """The address for the QR code."""
        self.path = secrets.token_urlsafe(9)
        if not self.runner:
            app = web.Application()
            app.router.add_get("/callback", self._callback)
            app.router.add_get("/{path}", self._page)
            app.router.add_post("/{path}", self._save)
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(certificate(self.directory, self.host))
            self.runner = web.AppRunner(app, access_log=None)
            await self.runner.setup()
            await web.TCPSite(self.runner, port=self.port, ssl_context=context).start()
        if self.closing:
            self.closing.cancel()
        self.closing = asyncio.create_task(self._close_later())
        return f"https://{self.host}:{self.port}/{self.path}"

    async def _close_later(self):
        await asyncio.sleep(OPEN_S)
        self.closing = None
        await self.close()

    async def close(self):
        if self.closing:
            self.closing.cancel()
            self.closing = None
        if self.runner:
            runner, self.runner = self.runner, None
            await runner.cleanup()

    def _answer(self, title, body):
        page = (f"<!doctype html><meta name=viewport content='width=device-width'>"
                f"<title>iPod</title><style>{STYLE}</style><h2>{title}</h2>{body}")
        return web.Response(text=page, content_type="text/html", headers={
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self' https://accounts.spotify.com",
            "Referrer-Policy": "no-referrer", "Cache-Control": "no-store"})

    def _check(self, request):
        if not self.path or not secrets.compare_digest(request.match_info["path"], self.path):
            raise web.HTTPNotFound()

    async def _page(self, request):
        self._check(request)
        client = html.escape(self.spotify.web.client_id)
        account = f"""<p>1. In the <a href="https://developer.spotify.com/dashboard">Spotify
dashboard</a>, create an app for the Web API and give it this redirect address:</p>
<p><code>{html.escape(self.redirect)}</code></p><p>2. Paste its Client ID here.</p>
<form method=post><input name=client value="{client}" autocomplete=off required
pattern="[0-9a-f]{{32}}" placeholder="Client ID"><button>Sign in with Spotify</button></form>"""
        if self.spotify.soloist.installed:
            playback = """<h3>Play on the iPod</h3><p>Make a Spotify Soloist API key in the same
dashboard (Premium) and paste it here. Then choose <b>iPod</b> in the Spotify app's device list.</p>
<form method=post><input name=key type=password autocomplete=off required placeholder="Soloist API key">
<button>Save</button></form>"""
        else:
            playback = """<h3>Play on the iPod</h3><p>This takes Spotify Soloist, Spotify's own player
for personal use with Premium. It comes from Spotify, under Spotify's terms.</p>
<form method=post><button name=player value=1>Get Spotify's player</button></form>"""
        return self._answer("Spotify on your iPod", account + playback)

    async def _save(self, request):
        self._check(request)
        form = await request.post()
        if client := str(form.get("client", "")).strip():
            if len(client) != 32 or not client.isalnum():
                return self._answer("That is not a Client ID", "<p>Go back and try again.</p>")
            self.spotify.web.vault.set("spotify_client", client)
            raise web.HTTPSeeOther(self.spotify.web.authorize_url(self.redirect))
        if form.get("player"):
            try:
                await self.spotify.soloist.install()
            except Problem as problem:
                return self._answer("Not there yet", f"<p>{html.escape(problem.text)}</p>")
            self.spotify.on_menu()
            raise web.HTTPSeeOther(request.path)
        if key := str(form.get("key", "")).strip():
            try:
                await self.spotify.soloist.save_key(key)
                await self.spotify.wake()
            except Problem as problem:
                return self._answer("Not saved", f"<p>{html.escape(problem.text)}</p>")
            self.on_done()
            return self._answer("Saved", "<p>Now open the Spotify app and choose <b>iPod</b> "
                                         "as the device.</p>")
        raise web.HTTPBadRequest()

    async def _callback(self, request):
        try:
            if "code" not in request.query:
                return self._refused(request.query)
            await self.spotify.web.finish(request.query["code"], request.query.get("state", ""),
                                          self.redirect)
            await self.spotify.web.meet()
        except Problem as problem:
            log.warning("Spotify's sign-in: %s", problem.text)
            return self._answer("Not signed in", f"<p>{html.escape(problem.text)}</p>{self._again()}")
        self.on_done()
        return self._answer("You are signed in", "<p>Spotify is ready on your iPod.</p>")

    def _again(self):
        return f"<p><a href='/{self.path}'>Try again</a></p>" if self.path else ""

    def _refused(self, query):
        """Spotify sent the phone back without a code, and says why."""
        error, detail = query.get("error", ""), query.get("error_description", "")
        log.warning("Spotify's sign-in: error %r %s", error, detail)
        reason = REFUSALS.get(error, "Spotify sent no permission along.")
        said = html.escape(" ".join(filter(None, (error or "no reason given", detail))))
        return self._answer("Not signed in", f"<p>{reason}</p><p>Spotify's own word for it: "
                                             f"<code>{said}</code></p>{self._again()}")
