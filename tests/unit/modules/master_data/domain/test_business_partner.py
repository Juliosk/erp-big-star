"""Compositional roles, tenant-owned addresses and immutable partner revisions."""

from dataclasses import FrozenInstanceError, replace
from typing import Any
from uuid import UUID, uuid4

import pytest

from erp.modules.master_data.domain import (
    AddressUse,
    BusinessPartner,
    InvalidMasterDataStateError,
    MasterDataConflictError,
    MasterDataError,
    MasterDataScopeError,
    PartnerAddress,
    PartnerRole,
    PartnerStatus,
    PostalAddress,
    TaxIdentity,
    TaxIdentityKind,
    TaxRegime,
)
from tests.unit.modules.master_data.samples import COMPANY, PARTNER, address, partner


def site() -> PartnerAddress:
    return PartnerAddress(
        uuid4(), COMPANY, PARTNER, " main ", AddressUse.REGISTERED, address(), True
    )


def test_partner_roles_compose_without_subclasses_or_mutating_original() -> None:
    original = partner()
    assert original.legal_name == "Synthetic Partner"
    assert original.grant_role(PartnerRole.CUSTOMER) is original
    assert original.revoke_role(PartnerRole.CARRIER) is original
    extended = (
        original.grant_role(PartnerRole.CARRIER)
        .grant_role(PartnerRole.REPRESENTATIVE)
        .grant_role(PartnerRole.EMPLOYEE)
    )
    assert extended.roles == frozenset(PartnerRole)
    assert extended.version == 4
    assert original.roles == frozenset({PartnerRole.CUSTOMER, PartnerRole.SUPPLIER})
    reduced = extended.revoke_role(PartnerRole.SUPPLIER)
    assert reduced.version == 5
    assert PartnerRole.SUPPLIER not in reduced.roles
    assert PartnerRole.EMPLOYEE in reduced.roles
    assert PartnerRole.EMPLOYEE not in reduced.revoke_role(PartnerRole.EMPLOYEE).roles
    with pytest.raises(InvalidMasterDataStateError):
        replace(original, roles=frozenset({PartnerRole.CUSTOMER})).revoke_role(PartnerRole.CUSTOMER)
    with pytest.raises(FrozenInstanceError):
        original.version = 2  # type: ignore[misc]


def test_factory_master_updates_regimes_and_noop_versions() -> None:
    p = partner()
    created = BusinessPartner.create(
        company_id=COMPANY,
        tax_identity=p.tax_identity,
        legal_name=p.legal_name,
        roles=p.roles,
        tax_regime=TaxRegime.NORMAL,
        trade_name=" Brand ",
    )
    assert created.id.int > 0
    assert created.trade_name == "Brand"
    assert created.version == 1
    assert (
        created.update_master(
            legal_name=" Synthetic Partner ", trade_name=" Brand ", tax_regime=TaxRegime.NORMAL
        )
        is created
    )
    for regime in (TaxRegime.SIMPLES_NACIONAL, TaxRegime.SIMPLES_EXCESS_REVENUE, TaxRegime.MEI):
        updated = p.update_master(legal_name="New Name", trade_name=None, tax_regime=regime)
        assert updated.version == 2
        assert updated.tax_identity == p.tax_identity
    natural = replace(
        p,
        tax_identity=TaxIdentity(TaxIdentityKind.CPF, "52998224725"),
        tax_regime=TaxRegime.NOT_APPLICABLE,
    )
    foreign = replace(
        p,
        tax_identity=TaxIdentity(TaxIdentityKind.FOREIGN, "US-123", "US"),
        tax_regime=TaxRegime.NOT_APPLICABLE,
    )
    assert natural.tax_identity.kind is TaxIdentityKind.CPF
    assert foreign.tax_identity.kind is TaxIdentityKind.FOREIGN
    assert "Synthetic Partner" not in repr(p)
    assert p.tax_identity.value not in repr(p)


@pytest.mark.parametrize(
    "changes",
    [
        {"id": UUID(int=0)},
        {"company_id": "bad"},
        {"version": 0},
        {"version": True},
        {"tax_identity": "04252011000110"},
        {"roles": set()},
        {"roles": frozenset()},
        {"roles": frozenset({"CUSTOMER"})},
        {"tax_regime": "3"},
        {"status": "ACTIVE"},
        {"tax_regime": TaxRegime.NOT_APPLICABLE},
        {"legal_name": ""},
        {"legal_name": "x" * 251},
        {"legal_name": None},
        {"legal_name": "A\nB"},
        {"trade_name": ""},
        {"addresses": []},
        {"addresses": ("bad",)},
    ],
)
def test_invalid_partner_invariants(changes: dict[str, Any]) -> None:
    with pytest.raises(MasterDataError):
        replace(partner(), **changes)


@pytest.mark.parametrize(
    ("status", "target"), [(a, b) for a in PartnerStatus for b in PartnerStatus]
)
def test_explicit_status_matrix_and_idempotent_transitions(
    status: PartnerStatus, target: PartnerStatus
) -> None:
    p = replace(partner(), status=status)
    if status is PartnerStatus.BLOCKED and target is PartnerStatus.INACTIVE:
        with pytest.raises(InvalidMasterDataStateError):
            p.transition(target)
    else:
        changed = p.transition(target)
        assert changed.status is target
        assert changed.version == p.version + int(target is not status)
        if target is status:
            assert changed is p


def test_roles_status_and_regimes_reject_untyped_or_incompatible_values() -> None:
    with pytest.raises(MasterDataError):
        partner().grant_role("CUSTOMER")  # type: ignore[arg-type]
    with pytest.raises(MasterDataError):
        partner().revoke_role("CUSTOMER")  # type: ignore[arg-type]
    with pytest.raises(InvalidMasterDataStateError):
        partner().transition("INACTIVE")  # type: ignore[arg-type]
    with pytest.raises(MasterDataError):
        replace(partner(), tax_identity=TaxIdentity(TaxIdentityKind.CPF, "52998224725"))


def test_addresses_belong_to_tenant_and_partner_with_unique_code_and_primary_use() -> None:
    original = partner()
    main = site()
    updated = original.add_address(main)
    assert updated.version == 2
    assert original.addresses == ()
    assert main.code == "MAIN"
    billing = replace(main, id=uuid4(), code="BILLING", use=AddressUse.BILLING)
    assert len(updated.add_address(billing).addresses) == 2
    secondary = replace(main, id=uuid4(), code="SECONDARY", is_primary=False)
    assert len(updated.add_address(secondary).addresses) == 2
    for foreign in (replace(main, company_id=uuid4()), replace(main, partner_id=uuid4())):
        with pytest.raises(MasterDataScopeError):
            original.add_address(foreign)
    for duplicate in (
        main,
        replace(main, id=uuid4()),
        replace(main, code="OTHER"),
        replace(main, id=uuid4(), code="OTHER"),
    ):
        with pytest.raises(MasterDataConflictError):
            updated.add_address(duplicate)


@pytest.mark.parametrize(
    "changes",
    [
        {"use": "REGISTERED"},
        {"address": "bad"},
        {"is_primary": 1},
        {"id": UUID(int=0)},
        {"code": ""},
    ],
)
def test_invalid_partner_address_entity(changes: dict[str, Any]) -> None:
    with pytest.raises(MasterDataError):
        replace(site(), **changes)


def test_postal_normalization_and_foreign_addresses_preserve_significant_data() -> None:
    value = address()
    assert value.postal_code == "01001000"
    assert value.region == "SP"
    assert value.street == "Rua Sintética"
    assert value.complement == "Sala 1"
    assert replace(value, postal_code="01001000", complement="").postal_code == value.postal_code
    foreign = PostalAddress("Test street", "1", "Central", "London", "London", "SW1A 1AA", "GB")
    assert foreign.postal_code == "SW1A 1AA"
    assert replace(foreign, postal_code="").postal_code == ""
    assert value.street not in repr(value)


@pytest.mark.parametrize(
    "changes",
    [
        {"region": "XX"},
        {"postal_code": "123"},
        {"postal_code": "\uff10\uff11\uff10\uff10\uff11\uff10\uff10\uff10"},
        {"postal_code": None},
        {"street": ""},
        {"complement": "\n"},
        {"country_code": "ZZZ"},
        {"country_code": "BR", "postal_code": "<xml>"},
        {"country_code": "US", "postal_code": "<xml>"},
    ],
)
def test_invalid_postal_addresses(changes: dict[str, Any]) -> None:
    with pytest.raises(MasterDataError):
        replace(address(), **changes)
