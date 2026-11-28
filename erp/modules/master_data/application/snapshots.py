"""Minimal audit/event snapshots: no names, fiscal identities or banking secrets."""

import hashlib
import json
from dataclasses import asdict

from erp.modules.master_data.domain import BankAccount, BusinessPartner


def snapshot(value: BusinessPartner | BankAccount) -> dict[str, object]:
    state = asdict(value)
    if isinstance(value, BusinessPartner):
        state["roles"] = sorted(value.roles)
    fingerprint = hashlib.sha256(
        json.dumps(
            state,
            default=str,
            sort_keys=True,
            ensure_ascii=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    common: dict[str, object] = {
        "id": str(value.id),
        "company_id": str(value.company_id),
        "version": value.version,
        "status": value.status.value,
        "state_fingerprint": fingerprint,
    }
    if isinstance(value, BusinessPartner):
        return {
            **common,
            "roles": sorted(value.roles),
            "tax_regime": value.tax_regime.value,
            "address_ids": [str(item.id) for item in value.addresses],
        }
    return {
        **common,
        "partner_id": str(value.partner_id),
        "account_type": value.account_type.value,
        "pix_kinds": [key.kind.value for key in value.pix_keys],
    }


__all__ = ["snapshot"]
