# SPDX-License-Identifier: GPL-3.0-only
"""Settings and secrets under the state directory. Secrets are AES-256-GCM
encrypted with a key only the service's user can read, so a copied settings
file gives no passwords away. Someone with the whole SD card has the key too:
a Raspberry Pi has no secure element to keep it in."""

import base64
import json
import os
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM


class Vault:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = self.directory / "settings.json"
        try:
            self.data = json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            self.data = {}
        self.cipher = AESGCM(self._key())

    def _key(self):
        path = self.directory / "vault.key"
        try:
            return path.read_bytes()
        except FileNotFoundError:
            key = AESGCM.generate_key(256)
            handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(handle, "wb") as file:
                file.write(key)
            return key

    def get(self, name, default=None):
        return self.data.get(name, default)

    def set(self, name, value):
        if self.data.get(name) != value:
            self.data[name] = value
            self.save()

    def save(self):
        new = self.path.with_suffix(".new")
        handle = os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            json.dump(self.data, file, indent=1)
            file.flush()
            os.fsync(file.fileno())
        os.replace(new, self.path)

    def seal(self, secret):
        nonce = os.urandom(12)
        return base64.b64encode(nonce + self.cipher.encrypt(nonce, secret.encode(), None)).decode()

    def unseal(self, sealed):
        if not sealed:
            return ""
        raw = base64.b64decode(sealed)
        return self.cipher.decrypt(raw[:12], raw[12:], None).decode()
