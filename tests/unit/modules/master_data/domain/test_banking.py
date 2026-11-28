"""Structural FEBRABAN/PIX rules and immutable tenant-bound banking aggregates."""

from dataclasses import FrozenInstanceError, replace
from typing import Any
from uuid import UUID, uuid4

import pytest

from erp.modules.master_data.domain import (
    BankAccount,
    BankAccountStatus,
    BankAccountType,
    InvalidBankAccountError,
    InvalidMasterDataStateError,
    MasterDataConflictError,
    MasterDataError,
    MasterDataScopeError,
    PartnerStatus,
    PixKey,
    PixKeyKind,
    TaxIdentity,
    TaxIdentityKind,
    TaxRegime,
)
from tests.unit.modules.master_data.samples import COMPANY, coordinates, partner


def account() -> BankAccount:
    return BankAccount.create(
        partner=partner(), coordinates=coordinates(), account_type=BankAccountType.CHECKING
    )


@pytest.mark.parametrize(
    ("kind", "raw", "expected"),
    [
        (PixKeyKind.CPF, "529.982.247-25", "52998224725"),
        (PixKeyKind.CNPJ, "12.abc.345/01de-35", "12ABC34501DE35"),
        (PixKeyKind.PHONE, " +5511987654321 ", "+5511987654321"),
        (PixKeyKind.EMAIL, " PIX+OPS@EXAMPLE.COM ", "pix+ops@example.com"),
        (PixKeyKind.EMAIL, "a/b@example.com", "a/b@example.com"),
        (PixKeyKind.EMAIL, "a" * 65 + "@example.com", "a" * 65 + "@example.com"),
        (
            PixKeyKind.EVP,
            "123E4567-E89B-12D3-A456-426655440000",
            "123e4567-e89b-12d3-a456-426655440000",
        ),
    ],
)
def test_pix_normalizes_official_formats_without_claiming_dict_ownership(
    kind: PixKeyKind, raw: str, expected: str
) -> None:
    key = PixKey(kind, raw)
    assert key.value == expected
    assert key == PixKey(kind, expected)
    assert expected not in repr(key)
    with pytest.raises(FrozenInstanceError):
        key.value = "changed"  # type: ignore[misc]


@pytest.mark.parametrize(
    ("kind", "value"),
    [
        ("CPF", "52998224725"),
        (PixKeyKind.CPF, None),
        (PixKeyKind.CPF, "52998224726"),
        (PixKeyKind.CNPJ, "12ABC34501DE36"),
        (PixKeyKind.PHONE, "5511987654321"),
        (PixKeyKind.PHONE, "+01234"),
        (PixKeyKind.PHONE, "+1234567890123456"),
        (PixKeyKind.PHONE, "+55 11 987654321"),
        (PixKeyKind.EMAIL, "a" * 66 + "@example.com"),
        (PixKeyKind.EMAIL, "missing-at"),
        (PixKeyKind.EMAIL, "usuario@inválido.com"),
        (PixKeyKind.EMAIL, "a@-example.com"),
        (PixKeyKind.EMAIL, "a@" + "z" * 64),
        (PixKeyKind.EVP, "{123e4567-e89b-12d3-a456-426655440000}"),
        (PixKeyKind.EVP, "not-a-uuid"),
    ],
)
def test_invalid_pix_syntax_is_rejected(kind: PixKeyKind, value: str) -> None:
    with pytest.raises(MasterDataError):
        PixKey(kind, value)


def test_coordinates_preserve_zeroes_optional_digits_and_cnab_limits() -> None:
    original = coordinates()
    assert original.bank_code == "001"
    assert original.branch_number == "00001"
    assert original.account_number == "0000012345"
    original.require_cnab240_compatible()
    replace(original, ispb=None, branch_digit="", account_digit="").require_cnab240_compatible()
    replace(original, account_number="0" * 12).require_cnab240_compatible()
    pix_only = replace(original, bank_code=None, ispb="12ABC345", account_number="1" * 20)
    with pytest.raises(InvalidBankAccountError):
        pix_only.require_cnab240_compatible()
    with pytest.raises(InvalidBankAccountError):
        replace(original, account_number="1" * 13).require_cnab240_compatible()
    assert original.account_number not in repr(original)


@pytest.mark.parametrize(
    "changes",
    [
        {"bank_code": None, "ispb": None},
        {"bank_code": "1"},
        {"bank_code": "\uff10\uff10\uff11"},
        {"bank_code": 1},
        {"ispb": "123"},
        {"ispb": "12abc345"},
        {"branch_number": "123456"},
        {"branch_number": ""},
        {"branch_number": None},
        {"account_number": "x"},
        {"account_number": "1" * 21},
        {"account_number": "12-3"},
        {"branch_digit": "XX"},
        {"branch_digit": "x"},
        {"account_digit": "123"},
        {"account_digit": "/"},
    ],
)
def test_structural_errors_do_not_invent_an_institution_dv_algorithm(
    changes: dict[str, Any],
) -> None:
    with pytest.raises(InvalidBankAccountError):
        replace(coordinates(), **changes)


def test_account_creation_binds_partner_identity_company_and_status() -> None:
    p = partner()
    a = account()
    assert a.company_id == p.company_id
    assert a.partner_id == p.id
    assert a.holder_identity == p.tax_identity
    assert a.version == 1
    for kind in BankAccountType:
        assert (
            BankAccount.create(partner=p, coordinates=coordinates(), account_type=kind).account_type
            is kind
        )
    a.validate_partner(p)
    for foreign in (replace(p, company_id=uuid4()), replace(p, id=uuid4())):
        with pytest.raises(MasterDataScopeError):
            a.validate_partner(foreign)
    third_party = replace(p, tax_identity=TaxIdentity(TaxIdentityKind.CNPJ, "04252011000110"))
    with pytest.raises(InvalidBankAccountError, match="Third-party"):
        a.validate_partner(third_party)
    for status in (PartnerStatus.INACTIVE, PartnerStatus.BLOCKED):
        with pytest.raises(InvalidMasterDataStateError):
            BankAccount.create(
                partner=replace(p, status=status),
                coordinates=coordinates(),
                account_type=BankAccountType.CHECKING,
            )
    assert a.coordinates.account_number not in repr(a)
    assert a.holder_identity.value not in repr(a)
    with pytest.raises(FrozenInstanceError):
        a.company_id = uuid4()  # type: ignore[misc]


@pytest.mark.parametrize(
    "changes",
    [
        {"id": UUID(int=0)},
        {"company_id": UUID(int=0)},
        {"partner_id": UUID(int=0)},
        {"version": True},
        {"version": 0},
        {"holder_identity": "bad"},
        {"holder_identity": TaxIdentity(TaxIdentityKind.FOREIGN, "US-123", "US")},
        {"coordinates": "bad"},
        {"account_type": "CHECKING"},
        {"status": "ACTIVE"},
        {"pix_keys": []},
        {"pix_keys": ("bad",)},
    ],
)
def test_account_constructor_enforces_all_invariants_on_hydration_too(
    changes: dict[str, Any],
) -> None:
    with pytest.raises(MasterDataError):
        replace(account(), **changes)


def test_pix_links_are_immutable_unique_and_tax_keys_match_holder() -> None:
    original = account()
    key = PixKey(PixKeyKind.CNPJ, original.holder_identity.value)
    linked = original.add_pix_key(key)
    assert original.pix_keys == ()
    assert linked.pix_keys == (key,)
    assert linked.version == 2
    for another in (key, PixKey(PixKeyKind.CNPJ, "12.abc.345/01de-35")):
        with pytest.raises(MasterDataConflictError):
            linked.add_pix_key(another)
    for different in (
        PixKey(PixKeyKind.CPF, "52998224725"),
        PixKey(PixKeyKind.CNPJ, "04252011000110"),
    ):
        with pytest.raises(InvalidBankAccountError):
            original.add_pix_key(different)
    for kind, value in (
        (PixKeyKind.EMAIL, "pix@example.com"),
        (PixKeyKind.PHONE, "+5511987654321"),
        (PixKeyKind.EVP, "123e4567-e89b-12d3-a456-426655440000"),
    ):
        linked = linked.add_pix_key(PixKey(kind, value))
    assert len(linked.pix_keys) == 4
    inactive = linked.deactivate()
    assert inactive.version == linked.version + 1
    assert inactive.status is BankAccountStatus.INACTIVE
    assert inactive.deactivate() is inactive
    assert inactive.pix_keys == linked.pix_keys
    with pytest.raises(InvalidMasterDataStateError):
        inactive.add_pix_key(PixKey(PixKeyKind.EMAIL, "other@example.com"))
    natural = replace(
        partner(),
        tax_identity=TaxIdentity(TaxIdentityKind.CPF, "52998224725"),
        tax_regime=TaxRegime.NOT_APPLICABLE,
    )
    natural_account = BankAccount.create(
        partner=natural, coordinates=coordinates(), account_type=BankAccountType.PAYMENT
    )
    assert natural_account.add_pix_key(PixKey(PixKeyKind.CPF, "52998224725")).version == 2


def test_same_bank_or_pix_facts_are_independent_between_tenants() -> None:
    first = account().add_pix_key(PixKey(PixKeyKind.EMAIL, "pix@example.com"))
    second_partner = replace(partner(), company_id=uuid4())
    second = BankAccount.create(
        partner=second_partner, coordinates=coordinates(), account_type=BankAccountType.CHECKING
    ).add_pix_key(first.pix_keys[0])
    assert first.coordinates == second.coordinates
    assert first.pix_keys == second.pix_keys
    assert first.company_id == COMPANY
    assert first.company_id != second.company_id
    with pytest.raises(MasterDataScopeError):
        second.validate_partner(partner())
