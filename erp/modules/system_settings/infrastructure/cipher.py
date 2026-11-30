"""AES-256-GCM envelopes; master keys never enter the database or public DTOs."""

import base64
import hashlib
import hmac
import json
import os
import re
from dataclasses import dataclass, field
from uuid import UUID

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from erp.modules.system_settings.domain.catalog import Group, SettingsSecretUnavailable


@dataclass(frozen=True, slots=True)
class EncryptedSecret:
    key_id: str
    nonce: bytes = field(repr=False)
    ciphertext: bytes = field(repr=False)


class SettingsCipher:
    def __init__(self, keyring_json: str = "{}", active_key_id: str = "primary") -> None:
        self._active = active_key_id
        self._keys: dict[str, bytes] = {}
        try:
            values = json.loads(keyring_json)
            if not isinstance(values, dict) or not re.fullmatch(
                r"[A-Za-z0-9_-]{1,64}", active_key_id
            ):
                raise ValueError
            for key, value in values.items():
                if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", key) or not isinstance(value, str):
                    raise ValueError
                decoded = base64.b64decode(value, validate=True)
                if len(decoded) != 32:
                    raise ValueError
                self._keys[key] = decoded
        except ValueError, TypeError:
            raise SettingsSecretUnavailable("Invalid server keyring configuration.") from None

    def _key(self, key_id: str) -> bytes:
        if key_id not in self._keys:
            raise SettingsSecretUnavailable("Server encryption key unavailable.")
        return self._keys[key_id]

    def validate_active(self) -> None:
        """Prove active-key encryption without storing material or disclosing key IDs."""
        cipher = AESGCM(self._key(self._active))
        nonce, sample = os.urandom(12), os.urandom(32)
        if cipher.decrypt(nonce, cipher.encrypt(nonce, sample, b"startup"), b"startup") != sample:
            raise SettingsSecretUnavailable("Active server key failed its self-check.")

    @staticmethod
    def _aad(company_id: UUID, group: Group, key: str, version: int) -> bytes:
        return f"settings-v1:{company_id}:{group.value}:{key}:{version}".encode()

    def seal(
        self, value: str, *, company_id: UUID, group: Group, key: str, version: int
    ) -> EncryptedSecret:
        nonce = os.urandom(12)
        ciphertext = AESGCM(self._key(self._active)).encrypt(
            nonce, value.encode(), self._aad(company_id, group, key, version)
        )
        return EncryptedSecret(self._active, nonce, ciphertext)

    def open(
        self, value: EncryptedSecret, *, company_id: UUID, group: Group, key: str, version: int
    ) -> str:
        try:
            return (
                AESGCM(self._key(value.key_id))
                .decrypt(value.nonce, value.ciphertext, self._aad(company_id, group, key, version))
                .decode()
            )
        except InvalidTag, ValueError, UnicodeError:
            raise SettingsSecretUnavailable("Secret authentication failed.") from None

    def fingerprint(self, value: str) -> str:
        # Idempotency stores a keyed verifier, never a brute-forceable plaintext hash.
        return hmac.new(
            self._key(self._active), b"settings-command-v1:" + value.encode(), hashlib.sha256
        ).hexdigest()
