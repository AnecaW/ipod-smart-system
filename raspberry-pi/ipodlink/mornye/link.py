# SPDX-License-Identifier: GPL-3.0-only
"""Mornye Link: pairing with Mornye on a computer the way the mobile app
does, in either of its two ways. With a PIN: the six digits on the computer's
screen and the certificate it shows go into a SPAKE2 exchange
(rust_backend/crates/link/src/pake.rs), so nobody in between learns the PIN or
can stand in for the computer. Without one: the computer asks its owner to
allow the iPod, and both screens show the same six digits (compare.rs and
pair_requests.rs). What comes out is an API key for the computer's own
OpenSubsonic server."""

import asyncio
import base64
import hashlib
import hmac
import re
import secrets
import ssl

import aiohttp
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from yarl import URL

from ..language import Text as T
from ..model import Problem
from ..protocol_ids import Result

API = "/mornye/v1"
VERSION = "mornye-link-pair-v2"
COMPARE_VERSION = "mornye-link-compare-v1"
TIMEOUT = aiohttp.ClientTimeout(total=15, connect=6)
WAIT_TIMEOUT = aiohttp.ClientTimeout(total=35, connect=6)  # pair/wait holds on for 25
PAIR_FEATURE, COMPARE_FEATURE = "pair.pake", "pair.compare"
PORTS = range(47710, 47730)  # Mornye takes the first that is free


def _encode(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _decode(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class PhoneExchange:
    """The phone's half, which here is the Raspberry Pi's."""

    def __init__(self, pin, device_id, server_id, fingerprint, method="pin"):
        from spake2 import SPAKE2_A

        self.fields = [VERSION, method, device_id, server_id, fingerprint.lower()]
        self.spake = SPAKE2_A(
            f"{method}:{pin}".encode(),
            idA=f"{VERSION}:phone:{device_id}".encode(),
            idB=f"{VERSION}:computer:{server_id}:{fingerprint.lower()}".encode())
        self.message = self.spake.start()

    def finish(self, answer):
        key = self.spake.finish(answer)
        transcript = hashlib.sha256()
        for value in [*(f.encode() for f in self.fields), self.message, answer]:
            transcript.update(len(value).to_bytes(8, "big") + value)
        self.transcript = transcript.digest()
        self.confirmations = {side: self._confirm(key, side) for side in ("phone", "computer")}
        return self.confirmations["phone"]

    def _confirm(self, key, side):
        derived = HKDF(hashes.SHA256(), 32, self.transcript,
                       f"{VERSION} {side} confirms".encode()).derive(key)
        return hmac.new(derived, self.transcript, hashlib.sha256).digest()

    def verify(self, confirmation):
        return hmac.compare_digest(self.confirmations["computer"], confirmation)


async def _json(response):
    try:
        return await response.json(content_type=None)
    except ValueError:
        return {}


async def _certificate(address):
    """The SHA-256 of the certificate shown there, whoever signed it."""
    url = URL(address)
    context = ssl.create_default_context()
    context.check_hostname, context.verify_mode = False, ssl.CERT_NONE
    async with asyncio.timeout(6):
        _, writer = await asyncio.open_connection(url.host, url.port, ssl=context)
    try:
        return hashlib.sha256(writer.get_extra_info("ssl_object").getpeercert(True)).hexdigest()
    finally:
        writer.close()


async def probe(address, advertised=None):
    """The host's info, once its certificate is the one it claims."""
    seen = await _certificate(address)
    async with aiohttp.ClientSession(timeout=TIMEOUT) as http:
        async with http.get(f"{address}{API}/info",
                            ssl=aiohttp.Fingerprint(bytes.fromhex(seen))) as response:
            info = await _json(response)
            if response.status != 200 or not isinstance(info, dict) or "serverId" not in info:
                raise Problem(Result.NOT_FOUND, "Mornye does not answer there.")
    claims = {info.get("fingerprint", "").lower(), (advertised or seen).lower()}
    if claims != {seen}:
        raise Problem(Result.FAILED, "The computer's certificate does not match.")
    if info.get("protocol") != 1 or PAIR_FEATURE not in (info.get("features") or []):
        raise Problem(Result.UNSUPPORTED, "Update Mornye on the computer.")
    return info


async def locate(host, port=None):
    """(address, info) of Mornye on a computer of which only the name or the
    IP address is known."""
    ports = [port] if port else PORTS

    async def look(number):
        async with asyncio.timeout(2.5):  # most of them are closed
            _, writer = await asyncio.open_connection(host, number)
            writer.close()
        address = str(URL.build(scheme="https", host=host, port=number)).rstrip("/")
        return address, await probe(address)

    answers = await asyncio.gather(*map(look, ports), return_exceptions=True)
    for answer in answers:
        if isinstance(answer, tuple):
            return answer
    for answer in answers:
        if isinstance(answer, Problem) and answer.code != Result.NOT_FOUND:
            raise answer
    raise Problem(Result.NOT_FOUND, T("No Mornye answers at %s. Is Mornye open there, with sharing on?", host))


def _refusal(status, body):
    error = body.get("error") if isinstance(body, dict) else None
    if status == 429:
        return Problem(Result.BUSY, "Too many attempts. Wait a moment.")
    if error == "bad_proof":
        return Problem(Result.BAD_SECRET, "The PIN is not right.")
    if error == "pairing_closed":
        return Problem(Result.UNAVAILABLE, "Open pairing in Mornye on the computer first.")
    return Problem(Result.FAILED, "The computer refused to pair.")


async def pair(address, info, pin, device_id, name="iPod"):
    """The API key for this iPod."""
    if not re.fullmatch(r"\d{6}", pin):
        raise Problem(Result.BAD_SECRET, "The PIN has six digits.")
    fingerprint = info["fingerprint"].lower()
    pinned = aiohttp.Fingerprint(bytes.fromhex(fingerprint))
    exchange = PhoneExchange(pin, device_id, info["serverId"], fingerprint)
    async with aiohttp.ClientSession(timeout=TIMEOUT) as http:

        async def post(path, body):
            async with http.post(f"{address}{API}/pair/{path}", json=body, ssl=pinned) as r:
                answer = await _json(r)
                if r.status != 200 or not isinstance(answer, dict):
                    raise _refusal(r.status, answer)
                return answer

        started = await post("start", {"deviceId": device_id, "method": "pin",
                                       "message": _encode(exchange.message)})
        try:
            confirm = exchange.finish(_decode(started["message"]))
        except Exception as error:
            raise Problem(Result.FAILED, "The computer's answer makes no sense.") from error
        finished = await post("finish", {"session": started["session"], "name": name,
                                         "platform": "linux", "confirm": _encode(confirm)})
    # Nothing in the reply counts before this: anyone can answer 200.
    if not exchange.verify(_decode(finished.get("confirm", ""))):
        raise Problem(Result.FAILED, "The computer could not prove itself.")
    if not finished.get("apiKey"):
        raise Problem(Result.FAILED, "The computer gave no key.")
    return finished["apiKey"]


def _hash(purpose, *fields):
    made = hashlib.sha256()
    for field in (f"{COMPARE_VERSION} {purpose}".encode(), *fields):
        made.update(len(field).to_bytes(8, "big") + field)
    return made.digest()


def commitment(device_id, fingerprint, value):
    return _hash("commitment", device_id.encode(), fingerprint.encode(), value)


def code(device_id, fingerprint, ours, theirs):
    """The six digits both screens show."""
    made = _hash("code", device_id.encode(), fingerprint.encode(), ours, theirs)
    return int.from_bytes(made[:8], "big") % 1_000_000


async def ask(address, info, device_id, compare, name="iPod"):
    """The API key, once the computer's owner allows this iPod. `compare(code)`
    shows the digits here and tells whether they are the same there."""
    fingerprint = info["fingerprint"].lower()
    pinned = aiohttp.Fingerprint(bytes.fromhex(fingerprint))
    value = secrets.token_bytes(32)
    async with aiohttp.ClientSession(timeout=TIMEOUT) as http:

        async def post(path, body, timeout=TIMEOUT):
            async with http.post(f"{address}{API}/pair/{path}", json=body, ssl=pinned, timeout=timeout) as r:
                answer = await _json(r)
                if r.status not in (200, 202) or not isinstance(answer, dict):
                    raise _refusal(r.status, answer)
                return answer

        async def allowed(number):
            while True:
                begin = asyncio.get_running_loop().time()
                answer = await post("wait", {"requestId": number, "deviceId": device_id}, WAIT_TIMEOUT)
                status = answer.get("status")
                if status == "approved":
                    return answer
                if status == "denied":
                    raise Problem(Result.FAILED, "The computer did not allow this iPod.")
                if status != "pending":
                    raise Problem(Result.TIMEOUT, "Nobody answered at the computer.")
                await asyncio.sleep(max(0, 1 - (asyncio.get_running_loop().time() - begin)))

        started = await post("request", {
            "deviceId": device_id, "commitment": _encode(commitment(device_id, fingerprint, value))})
        try:
            number, theirs = started["requestId"], _decode(started["value"])
        except (KeyError, ValueError) as error:
            raise Problem(Result.FAILED, "The computer's answer makes no sense.") from error
        answer = await post("reveal", {"requestId": number, "deviceId": device_id, "name": name,
                                       "platform": "linux", "value": _encode(value)})
        if answer.get("status") == "pending":
            waiting = asyncio.ensure_future(allowed(number))
            agreed = asyncio.ensure_future(compare(code(device_id, fingerprint, value, theirs)))
            try:
                await asyncio.wait({waiting, agreed}, return_when=asyncio.FIRST_COMPLETED)
                if agreed.done() and not agreed.result():
                    raise Problem(Result.FAILED, "")  # the listener's own choice
                answer = await waiting
                # Someone in between would show other digits: both have to agree.
                if not await agreed:
                    raise Problem(Result.FAILED, "")
            finally:
                waiting.cancel()
                agreed.cancel()
                await asyncio.gather(waiting, agreed, return_exceptions=True)
    if answer.get("serverId", info["serverId"]) != info["serverId"] or not answer.get("apiKey"):
        raise Problem(Result.FAILED, "The computer gave no key.")
    return answer["apiKey"]
