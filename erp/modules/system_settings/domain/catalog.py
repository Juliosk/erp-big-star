"""Explicit typed preferences; arbitrary configuration and policy bypasses are forbidden."""

import re
from dataclasses import dataclass
from enum import StrEnum
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

type Scalar = str | int | bool | None


class SettingsError(ValueError):
    code = "SETTINGS_VALIDATION_ERROR"


class SettingsVersionConflict(SettingsError):
    code = "VERSION_CONFLICT"


class SettingsNotFound(SettingsError):
    code = "SETTINGS_RESOURCE_NOT_FOUND"


class SettingsSecretUnavailable(SettingsError):
    code = "SETTINGS_SECRET_SERVICE_UNAVAILABLE"


class Group(StrEnum):
    GENERAL = "general"
    SALES = "sales-billing"
    FINANCE = "purchasing-finance"
    HR = "hr-payroll"
    INTEGRATIONS = "integrations"
    CONNECTIVITY = "connectivity"


class Kind(StrEnum):
    TEXT = "text"
    INTEGER = "integer"
    BOOLEAN = "boolean"
    CHOICE = "choice"
    TIMEZONE = "timezone"
    EMAIL = "email"
    URL = "url"
    SECRET = "secret"


@dataclass(frozen=True, slots=True)
class Definition:
    group: Group
    key: str
    label: str
    kind: Kind
    default: Scalar = ""
    minimum: int = 0
    maximum: int = 1000
    choices: tuple[str, ...] = ()
    station: bool = False
    editable: bool = True
    description: str = ""

    def validate(self, value: Scalar) -> Scalar:
        if not self.editable or self.kind is Kind.SECRET:
            raise SettingsError("This field is managed through its dedicated security contract.")
        if self.kind is Kind.INTEGER:
            if type(value) is not int or not self.minimum <= value <= self.maximum:
                raise SettingsError("Integer preference outside its allowed bounds.")
        elif self.kind is Kind.BOOLEAN:
            if type(value) is not bool:
                raise SettingsError("A boolean preference is required.")
        else:
            if (
                not isinstance(value, str)
                or len(value) > self.maximum
                or any(ord(c) < 32 and c not in "\n\t" for c in value)
            ):
                raise SettingsError("Invalid text preference.")
            value = value.strip()
            if self.kind is Kind.CHOICE and value not in self.choices:
                raise SettingsError("Unsupported preference choice.")
            if self.kind is Kind.TIMEZONE:
                try:
                    ZoneInfo(value)
                except ValueError, ZoneInfoNotFoundError:
                    raise SettingsError("An explicit IANA timezone is required.") from None
            if (
                self.kind is Kind.EMAIL
                and value
                and re.fullmatch(r"[^\s@]+@[^\s@.]+(?:\.[^\s@.]+)+", value) is None
            ):
                raise SettingsError("Invalid notification email.")
            if self.kind is Kind.URL and value:
                try:
                    parsed = urlsplit(value)
                    valid = (
                        parsed.scheme == "https"
                        and parsed.hostname
                        and not any(c.isspace() for c in value)
                        and parsed.username is None
                        and parsed.password is None
                        and not parsed.query
                        and not parsed.fragment
                    )
                    _ = parsed.port
                except ValueError:
                    valid = False
                if not valid:
                    raise SettingsError(
                        "Integration URL must use HTTPS without embedded credentials or query parameters."
                    )
            if (
                self.group is Group.CONNECTIVITY
                and self.key in {"host", "database", "username"}
                and (
                    any(c in value for c in ";{}\r\n\x00")
                    or "://" in value
                    or "password=" in value.lower()
                    or "pwd=" in value.lower()
                )
            ):
                raise SettingsError(
                    "Use individual connection profile fields, never a connection string."
                )
        return value


DEFINITIONS = (
    Definition(
        Group.GENERAL, "display_name", "Nome de exibição", Kind.TEXT, maximum=120, station=True
    ),
    Definition(
        Group.GENERAL,
        "timezone",
        "Fuso de exibição",
        Kind.TIMEZONE,
        "America/Sao_Paulo",
        maximum=100,
        station=True,
    ),
    Definition(
        Group.GENERAL,
        "locale",
        "Idioma e região",
        Kind.CHOICE,
        "pt-BR",
        choices=("pt-BR", "en-US"),
        station=True,
    ),
    Definition(
        Group.GENERAL,
        "date_format",
        "Formato de data",
        Kind.CHOICE,
        "dd/MM/yyyy",
        choices=("dd/MM/yyyy", "yyyy-MM-dd"),
        station=True,
    ),
    Definition(
        Group.GENERAL, "page_size", "Linhas por página", Kind.INTEGER, 25, 10, 100, station=True
    ),
    Definition(
        Group.SALES,
        "document_note",
        "Observação sugerida nos documentos",
        Kind.TEXT,
        maximum=1000,
        station=True,
    ),
    Definition(
        Group.SALES,
        "quote_validity_days",
        "Validade sugerida da cotação (dias)",
        Kind.INTEGER,
        30,
        1,
        365,
        station=True,
        description="Sugestão para novos formulários; as validações de Vendas continuam obrigatórias.",
    ),
    Definition(
        Group.SALES, "page_size", "Linhas por página", Kind.INTEGER, 25, 10, 100, station=True
    ),
    Definition(
        Group.FINANCE,
        "payment_note",
        "Referência sugerida de pagamento",
        Kind.TEXT,
        maximum=500,
        station=True,
    ),
    Definition(Group.FINANCE, "notification_email", "E-mail operacional", Kind.EMAIL, maximum=254),
    Definition(
        Group.FINANCE, "page_size", "Linhas por página", Kind.INTEGER, 25, 10, 100, station=True
    ),
    Definition(
        Group.HR,
        "paystub_footer",
        "Rodapé sugerido do holerite",
        Kind.TEXT,
        maximum=500,
        station=True,
    ),
    Definition(
        Group.HR,
        "display_timezone",
        "Fuso do espelho em tela",
        Kind.TIMEZONE,
        "America/Sao_Paulo",
        maximum=100,
        station=True,
        description="Preferência de visualização; não recalcula a apuração de ponto.",
    ),
    Definition(Group.HR, "page_size", "Linhas por página", Kind.INTEGER, 25, 10, 100, station=True),
    Definition(
        Group.INTEGRATIONS,
        "provider",
        "Provedor do perfil",
        Kind.CHOICE,
        "none",
        choices=("none", "mercado_livre", "shopee", "nuvemshop", "custom"),
    ),
    Definition(
        Group.INTEGRATIONS, "base_url", "Endereço HTTPS da integração", Kind.URL, maximum=500
    ),
    Definition(
        Group.INTEGRATIONS,
        "timeout_seconds",
        "Tempo limite do perfil (segundos)",
        Kind.INTEGER,
        30,
        1,
        60,
    ),
    Definition(Group.INTEGRATIONS, "access_token", "Token de acesso", Kind.SECRET, None),
    Definition(Group.INTEGRATIONS, "refresh_token", "Token de renovação", Kind.SECRET, None),
    Definition(Group.INTEGRATIONS, "client_secret", "Segredo da aplicação", Kind.SECRET, None),
    Definition(
        Group.CONNECTIVITY,
        "primary_dialect",
        "Banco principal do ERP",
        Kind.CHOICE,
        "postgresql",
        choices=("postgresql",),
        editable=False,
    ),
    Definition(
        Group.CONNECTIVITY,
        "read_only",
        "Compatibilidade somente leitura",
        Kind.BOOLEAN,
        True,
        editable=False,
    ),
    Definition(
        Group.CONNECTIVITY,
        "dialect",
        "Dialeto do perfil de compatibilidade",
        Kind.CHOICE,
        "mssql",
        choices=("mssql", "firebird"),
    ),
    Definition(Group.CONNECTIVITY, "host", "Servidor da fonte", Kind.TEXT, maximum=253),
    Definition(Group.CONNECTIVITY, "port", "Porta da fonte", Kind.INTEGER, 1433, 1, 65535),
    Definition(Group.CONNECTIVITY, "database", "Banco ou alias da fonte", Kind.TEXT, maximum=1000),
    Definition(
        Group.CONNECTIVITY, "username", "Usuário de leitura da fonte", Kind.TEXT, maximum=128
    ),
    Definition(
        Group.CONNECTIVITY,
        "source_timezone",
        "Fuso dos dados da fonte",
        Kind.TIMEZONE,
        "UTC",
        maximum=100,
    ),
    Definition(Group.CONNECTIVITY, "password", "Senha da fonte", Kind.SECRET, None),
)


def fields(group: Group) -> tuple[Definition, ...]:
    return tuple(d for d in DEFINITIONS if d.group is group)


def definition(group: Group, key: str) -> Definition:
    found = next((d for d in fields(group) if d.key == key), None)
    if found is None:
        raise SettingsError("Unknown company preference.")
    return found


def defaults(group: Group) -> dict[str, Scalar]:
    return {d.key: d.default for d in fields(group) if d.kind is not Kind.SECRET}
