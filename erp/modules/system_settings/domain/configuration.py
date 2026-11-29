"""Immutable revisions and secret commands, free of framework/persistence dependencies."""

from dataclasses import dataclass, field
from uuid import NAMESPACE_URL, UUID, uuid5

from erp.modules.system_settings.domain.catalog import (
    Group,
    Kind,
    Scalar,
    SettingsError,
    SettingsVersionConflict,
    defaults,
    definition,
)


@dataclass(frozen=True, slots=True)
class SecretChange:
    key: str
    action: str
    value: str | None = field(default=None, repr=False)

    def validate(self, group: Group) -> None:
        if definition(group, self.key).kind is not Kind.SECRET or self.action not in {
            "replace",
            "clear",
        }:
            raise SettingsError("Invalid secret operation.")
        if self.action == "clear" and self.value is not None:
            raise SettingsError("Clearing a secret does not accept a value.")
        if self.action == "replace" and (
            not isinstance(self.value, str)
            or not self.value.strip()
            or len(self.value) > 8192
            or self.value in {"***MASKED***", "********"}
        ):
            raise SettingsError(
                "A new nonempty secret is required; masked placeholders are not values."
            )


@dataclass(frozen=True, slots=True)
class Configuration:
    company_id: UUID
    group: Group
    version: int = 0
    values: tuple[tuple[str, Scalar], ...] = ()
    configured_secrets: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        if (
            not isinstance(self.company_id, UUID)
            or self.company_id.int == 0
            or not isinstance(self.group, Group)
        ):
            raise SettingsError("Typed company and settings group required.")
        if type(self.version) is not int or not 0 <= self.version < 2147483647:
            raise SettingsError("Invalid configuration revision.")
        if not isinstance(self.values, tuple) or len(dict(self.values)) != len(self.values):
            raise SettingsError("Configuration values must be an immutable unique mapping.")
        for key, value in self.values:
            d = definition(self.group, key)
            if not d.editable:
                if value != d.default or type(value) is not type(d.default):
                    raise SettingsError("Server-managed preferences are immutable.")
            else:
                d.validate(value)
        if not isinstance(self.configured_secrets, frozenset) or any(
            definition(self.group, key).kind is not Kind.SECRET for key in self.configured_secrets
        ):
            raise SettingsError("Invalid secret metadata.")

    @property
    def id(self) -> UUID:
        return uuid5(NAMESPACE_URL, f"company-settings:{self.company_id}:{self.group.value}")

    @property
    def resolved(self) -> dict[str, Scalar]:
        return {**defaults(self.group), **dict(self.values)}

    def change(
        self, values: dict[str, Scalar], secrets: tuple[SecretChange, ...], expected: int
    ) -> Configuration:
        if type(expected) is not int or expected != self.version:
            raise SettingsVersionConflict("Configuration revision changed.")
        if not values and not secrets:
            raise SettingsError("A settings change is required.")
        if len({s.key for s in secrets}) != len(secrets):
            raise SettingsError("Duplicate secret operations are forbidden.")
        normalized = {
            **self.resolved,
            **{key: definition(self.group, key).validate(value) for key, value in values.items()},
        }
        configured = set(self.configured_secrets)
        for command in secrets:
            command.validate(self.group)
            if command.action == "replace":
                configured.add(command.key)
            else:
                configured.discard(command.key)
        return Configuration(
            self.company_id,
            self.group,
            self.version + 1,
            tuple(sorted(normalized.items())),
            frozenset(configured),
        )
