"""Pure settings catalog, immutable revisions and explicit secret commands."""

import ast
from dataclasses import FrozenInstanceError, replace
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from erp.modules.system_settings.domain.catalog import (
    DEFINITIONS,
    Definition,
    Group,
    Kind,
    SettingsError,
    SettingsVersionConflict,
    defaults,
    definition,
)
from erp.modules.system_settings.domain.configuration import Configuration, SecretChange


def test_catalog_is_explicit_and_all_defaults_are_typed() -> None:
    assert len(Group) == 6
    assert len({(d.group, d.key) for d in DEFINITIONS}) == len(DEFINITIONS)
    for group in Group:
        value = Configuration(uuid4(), group)
        assert value.resolved == defaults(group)
        assert (
            Configuration(value.company_id, group, 1, tuple(value.resolved.items())).resolved
            == value.resolved
        )
        for key, default in value.resolved.items():
            d = definition(group, key)
            if d.editable:
                assert d.validate(default) == default
    assert Definition(Group.GENERAL, "test", "test", Kind.BOOLEAN).validate(True) is True


@pytest.mark.parametrize(
    ("group", "key", "value"),
    [
        (Group.GENERAL, "unknown", "x"),
        (Group.GENERAL, "timezone", "Mars/Nowhere"),
        (Group.GENERAL, "timezone", ""),
        (Group.GENERAL, "locale", "es"),
        (Group.GENERAL, "page_size", True),
        (Group.GENERAL, "page_size", 9),
        (Group.GENERAL, "display_name", None),
        (Group.GENERAL, "display_name", "x" * 121),
        (Group.GENERAL, "display_name", "hidden\x00"),
        (Group.FINANCE, "notification_email", "invalid"),
        (Group.INTEGRATIONS, "access_token", "secret"),
        (Group.INTEGRATIONS, "base_url", "http://example.com"),
        (Group.INTEGRATIONS, "base_url", "https://u:password@example.com"),
        (Group.INTEGRATIONS, "base_url", "https://example.com?token=hidden"),
        (Group.INTEGRATIONS, "base_url", "https://example.com#secret"),
        (Group.INTEGRATIONS, "base_url", "https://example.com:notaport"),
        (Group.INTEGRATIONS, "base_url", "https://exam\nple.com"),
        (Group.CONNECTIVITY, "primary_dialect", "mssql"),
        (Group.CONNECTIVITY, "read_only", False),
        (Group.CONNECTIVITY, "host", "server;PWD=secret"),
        (Group.CONNECTIVITY, "database", "mssql://server"),
        (Group.CONNECTIVITY, "username", "password=test"),
    ],
)
def test_rejects_invalid_or_server_owned_values(group: Group, key: str, value: object) -> None:
    with pytest.raises(SettingsError):
        Configuration(uuid4(), group).change({key: value}, (), 0)  # type: ignore[dict-item]


def test_revision_changes_are_exact_immutable_and_company_scoped() -> None:
    before = Configuration(uuid4(), Group.GENERAL)
    after = before.change({"display_name": "  Big Star  ", "page_size": 50}, (), 0)
    assert before.version == 0
    assert after.version == 1
    assert after.id == before.id
    assert replace(before, company_id=uuid4()).id != before.id
    assert after.resolved["display_name"] == "Big Star"
    with pytest.raises(FrozenInstanceError):
        after.version = 2  # type: ignore[misc]
    with pytest.raises(SettingsVersionConflict):
        after.change({"page_size": 25}, (), 0)
    with pytest.raises(SettingsError):
        after.change({}, (), 1)
    boolean = Definition(Group.GENERAL, "test", "test", Kind.BOOLEAN)
    with pytest.raises(SettingsError):
        boolean.validate(1)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"company_id": UUID(int=0)},
        {"company_id": "company"},
        {"group": "general"},
        {"version": True},
        {"version": -1},
        {"version": 2147483647},
        {"values": []},
        {"values": (("page_size", 25), ("page_size", 50))},
        {"configured_secrets": set()},
        {"configured_secrets": frozenset({"page_size"})},
    ],
)
def test_invalid_revision_structures(kwargs: dict[str, object]) -> None:
    with pytest.raises(SettingsError):
        Configuration(**{"company_id": uuid4(), "group": Group.GENERAL, **kwargs})  # type: ignore[arg-type]


@pytest.mark.parametrize("values", [(("primary_dialect", "mssql"),), (("read_only", 1),)])
def test_rehydration_cannot_change_server_constraints(
    values: tuple[tuple[str, object], ...],
) -> None:
    with pytest.raises(SettingsError):
        Configuration(uuid4(), Group.CONNECTIVITY, values=values)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "change",
    [
        SecretChange("provider", "replace", "secret"),
        SecretChange("access_token", "reveal"),
        SecretChange("access_token", "clear", "value"),
        SecretChange("access_token", "replace"),
        SecretChange("access_token", "replace", " "),
        SecretChange("access_token", "replace", "***MASKED***"),
        SecretChange("access_token", "replace", "********"),
        SecretChange("access_token", "replace", "x" * 8193),
    ],
)
def test_invalid_secret_commands(change: SecretChange) -> None:
    with pytest.raises(SettingsError):
        Configuration(uuid4(), Group.INTEGRATIONS).change({}, (change,), 0)


def test_explicit_secret_replacement_retention_and_clear() -> None:
    original = Configuration(uuid4(), Group.INTEGRATIONS)
    change = SecretChange("access_token", "replace", "secret")
    assert "secret" not in repr(change)
    replaced = original.change({}, (change,), 0)
    assert replaced.configured_secrets == frozenset({"access_token"})
    retained = replaced.change({"timeout_seconds": 15}, (), 1)
    assert retained.configured_secrets == replaced.configured_secrets
    assert (
        retained.change({}, (SecretChange("access_token", "clear"),), 2).configured_secrets
        == frozenset()
    )
    with pytest.raises(SettingsError):
        original.change({}, (change, change), 0)


def test_boundaries_domain_stdlib_application_no_http_or_orm() -> None:
    root = Path("erp/modules/system_settings")
    for layer in ("domain", "application"):
        for path in (root / layer).glob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf8"))
            imports = [n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
            imports += [
                a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names
            ]
            assert not any(s.startswith(("sqlalchemy", "fastapi", "pydantic")) for s in imports)
            assert not any(".infrastructure" in s or ".api" in s for s in imports)
            if layer == "domain":
                assert all(
                    not s.startswith("erp.") or s.startswith("erp.modules.system_settings.domain")
                    for s in imports
                )
