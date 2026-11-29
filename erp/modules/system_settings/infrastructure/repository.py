"""All access is scoped to the construction-time company; caller owns the transaction."""

from uuid import UUID

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from erp.modules.system_settings.application.ports import Revision
from erp.modules.system_settings.domain.catalog import Group, SettingsError, SettingsVersionConflict
from erp.modules.system_settings.domain.configuration import Configuration, SecretChange
from erp.modules.system_settings.infrastructure.cipher import EncryptedSecret, SettingsCipher
from erp.modules.system_settings.infrastructure.models import (
    CompanySettingsModel,
    SettingsRevisionModel,
    SettingsSecretModel,
)
from erp.platform.database.errors import DatabaseErrorKind, classify_database_error


class SettingsRepository:
    def __init__(self, session: AsyncSession, company_id: UUID, cipher: SettingsCipher) -> None:
        self.session, self.company_id, self.cipher = session, company_id, cipher

    async def get(self, group: Group) -> Configuration:
        # One MVCC statement: revision and configured-secret metadata cannot tear.
        rows = (
            await self.session.execute(
                select(
                    CompanySettingsModel.values,
                    CompanySettingsModel.version,
                    SettingsSecretModel.secret_key,
                )
                .outerjoin(
                    SettingsSecretModel,
                    (SettingsSecretModel.company_id == CompanySettingsModel.company_id)
                    & (SettingsSecretModel.setting_group == CompanySettingsModel.setting_group),
                )
                .where(
                    CompanySettingsModel.company_id == self.company_id,
                    CompanySettingsModel.setting_group == group.value,
                )
            )
        ).all()
        return Configuration(
            self.company_id,
            group,
            rows[0][1] if rows else 0,
            tuple(sorted(rows[0][0].items())) if rows else (),
            frozenset(row[2] for row in rows if row[2] is not None),
        )

    async def all(self) -> tuple[Configuration, ...]:
        return tuple([await self.get(group) for group in Group])

    async def save(
        self,
        candidate: Configuration,
        *,
        expected: int,
        actor_id: UUID,
        secrets: tuple[SecretChange, ...],
    ) -> None:
        if candidate.company_id != self.company_id:
            raise SettingsError("Configuration is outside this repository.")
        if candidate.version != expected + 1:
            raise SettingsVersionConflict("Invalid revision progression.")
        # Serializes the absent-root case as well as competing patches.
        await self.session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:scope, 0))"),
            {"scope": f"settings:{self.company_id}:{candidate.group.value}"},
        )
        row = (
            await self.session.execute(
                select(CompanySettingsModel)
                .where(
                    CompanySettingsModel.company_id == self.company_id,
                    CompanySettingsModel.setting_group == candidate.group.value,
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if (row.version if row else 0) != expected:
            raise SettingsVersionConflict("Configuration revision changed.")
        try:
            if row is None:
                self.session.add(
                    CompanySettingsModel(
                        company_id=self.company_id,
                        setting_group=candidate.group.value,
                        values=candidate.resolved,
                        version=candidate.version,
                        updated_by=actor_id,
                    )
                )
            else:
                await self.session.execute(
                    update(CompanySettingsModel)
                    .where(
                        CompanySettingsModel.company_id == self.company_id,
                        CompanySettingsModel.setting_group == candidate.group.value,
                        CompanySettingsModel.version == expected,
                    )
                    .values(
                        values=candidate.resolved,
                        version=candidate.version,
                        updated_by=actor_id,
                        updated_at=func.now(),
                    )
                )
            await self.session.flush()
            for change in secrets:
                change.validate(candidate.group)
                identity = (self.company_id, candidate.group.value, change.key)
                stored = await self.session.get(SettingsSecretModel, identity)
                if change.action == "clear":
                    await self.session.execute(
                        delete(SettingsSecretModel).where(
                            SettingsSecretModel.company_id == self.company_id,
                            SettingsSecretModel.setting_group == candidate.group.value,
                            SettingsSecretModel.secret_key == change.key,
                        )
                    )
                else:
                    assert change.value is not None
                    sealed = self.cipher.seal(
                        change.value,
                        company_id=self.company_id,
                        group=candidate.group,
                        key=change.key,
                        version=candidate.version,
                    )
                    if stored is None:
                        stored = SettingsSecretModel(
                            company_id=self.company_id,
                            setting_group=candidate.group.value,
                            secret_key=change.key,
                        )
                        self.session.add(stored)
                    stored.version, stored.key_id, stored.nonce, stored.ciphertext = (
                        candidate.version,
                        sealed.key_id,
                        sealed.nonce,
                        sealed.ciphertext,
                    )
            await self.session.flush()
        except IntegrityError as error:
            if classify_database_error(error).kind == DatabaseErrorKind.UNIQUE:
                raise SettingsVersionConflict("Concurrent configuration creation.") from None
            raise SettingsError("Configuration integrity conflict.") from None

    async def history(self, group: Group, *, limit: int, offset: int) -> tuple[Revision, ...]:
        rows = (
            await self.session.scalars(
                select(SettingsRevisionModel)
                .where(
                    SettingsRevisionModel.company_id == self.company_id,
                    SettingsRevisionModel.setting_group == group.value,
                )
                .order_by(SettingsRevisionModel.version.desc())
                .limit(limit)
                .offset(offset)
            )
        ).all()
        return tuple(
            Revision(
                r.id,
                r.company_id,
                Group(r.setting_group),
                r.version,
                r.actor_id,
                r.reason,
                r.snapshot,
                tuple(r.changed_keys),
                r.created_at,
            )
            for r in rows
        )

    async def decrypt_for_server(self, group: Group, key: str) -> str | None:
        """Trusted infrastructure only. Never exposed by application or HTTP contracts."""
        row = await self.session.get(SettingsSecretModel, (self.company_id, group.value, key))
        return (
            None
            if row is None
            else self.cipher.open(
                EncryptedSecret(row.key_id, row.nonce, row.ciphertext),
                company_id=self.company_id,
                group=group,
                key=key,
                version=row.version,
            )
        )
