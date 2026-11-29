"""Authenticated encryption rejects corruption and tenant/field/version substitution."""

import base64
import json
from dataclasses import replace
from typing import Any
from uuid import uuid4

import pytest

from erp.modules.system_settings.domain.catalog import Group, SettingsSecretUnavailable
from erp.modules.system_settings.infrastructure.cipher import SettingsCipher


def cipher() -> SettingsCipher:
    return SettingsCipher(json.dumps({"primary": base64.b64encode(b"k" * 32).decode()}))


def test_encrypted_secret_is_random_authenticated_and_context_bound() -> None:
    c = cipher()
    scope: dict[str, Any] = {
        "company_id": uuid4(),
        "group": Group.INTEGRATIONS,
        "key": "access_token",
        "version": 1,
    }
    sealed = c.seal("secret", **scope)
    assert b"secret" not in sealed.ciphertext
    assert "secret" not in repr(sealed)
    assert c.seal("secret", **scope).ciphertext != sealed.ciphertext
    assert c.open(sealed, **scope) == "secret"
    for replacement in (
        {"company_id": uuid4()},
        {"group": Group.CONNECTIVITY},
        {"key": "password"},
        {"version": 2},
    ):
        with pytest.raises(SettingsSecretUnavailable):
            c.open(sealed, **{**scope, **replacement})
    with pytest.raises(SettingsSecretUnavailable):
        c.open(
            replace(sealed, ciphertext=sealed.ciphertext[:-1] + bytes([sealed.ciphertext[-1] ^ 1])),
            **scope,
        )
    with pytest.raises(SettingsSecretUnavailable):
        SettingsCipher().open(sealed, **scope)
    assert c.fingerprint("secret") == c.fingerprint("secret")
    assert c.fingerprint("secret") != c.fingerprint("other")


@pytest.mark.parametrize(
    "keyring",
    [
        "invalid",
        "[]",
        '{"primary":1}',
        '{"primary":"bad"}',
        '{"primary":"YQ=="}',
        '{"bad key":"YQ=="}',
    ],
)
def test_invalid_keyrings_fail_without_reflecting_contents(keyring: str) -> None:
    with pytest.raises(SettingsSecretUnavailable):
        SettingsCipher(keyring)


def test_missing_key_fails_only_when_secret_operation_is_requested() -> None:
    c = SettingsCipher()
    with pytest.raises(SettingsSecretUnavailable):
        c.seal(
            "secret", company_id=uuid4(), group=Group.INTEGRATIONS, key="access_token", version=1
        )
    with pytest.raises(SettingsSecretUnavailable):
        SettingsCipher("{}", "invalid id")
