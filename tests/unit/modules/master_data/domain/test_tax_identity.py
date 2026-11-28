"""Independent numeric/alphanumeric vectors and safe canonical fiscal identities."""

from dataclasses import FrozenInstanceError

import pytest

from erp.modules.master_data.domain import MasterDataError, TaxIdentity, TaxIdentityKind


@pytest.mark.parametrize(
    ("kind", "raw", "expected"),
    [
        (TaxIdentityKind.CPF, "123.456.789-09", "12345678909"),
        (TaxIdentityKind.CPF, "52998224725", "52998224725"),
        (TaxIdentityKind.CNPJ, "04.252.011/0001-10", "04252011000110"),
        (TaxIdentityKind.CNPJ, "11.222.333/0001-81", "11222333000181"),
        (TaxIdentityKind.CNPJ, "12.abc.345/01de-35", "12ABC34501DE35"),
    ],
)
def test_official_and_independent_fiscal_vectors(
    kind: TaxIdentityKind, raw: str, expected: str
) -> None:
    value = TaxIdentity(kind, raw, " br ")
    assert value.value == expected
    assert value.country_code == "BR"
    assert value == TaxIdentity(kind, expected)
    assert len({value, TaxIdentity(kind, expected)}) == 1
    assert expected not in repr(value)
    assert value.reference == f"{kind}:BR:***{expected[-4:]}"
    with pytest.raises(FrozenInstanceError):
        value.value = "changed"  # type: ignore[misc]


@pytest.mark.parametrize(
    ("kind", "raw", "country"),
    [
        ("CPF", "12345678909", "BR"),
        (TaxIdentityKind.CPF, "12345678909", "US"),
        (TaxIdentityKind.CPF, "12345678908", "BR"),
        (TaxIdentityKind.CPF, "00000000000", "BR"),
        (
            TaxIdentityKind.CPF,
            "\uff11\uff12\uff13\uff14\uff15\uff16\uff17\uff18\uff19\uff10\uff19",
            "BR",
        ),
        (TaxIdentityKind.CPF, "12345678A09", "BR"),
        (TaxIdentityKind.CPF, "12345678909!", "BR"),
        (TaxIdentityKind.CNPJ, "04252011000111", "BR"),
        (TaxIdentityKind.CNPJ, "12ABC34501DE36", "BR"),
        (TaxIdentityKind.CNPJ, "12ABC34501DE3A", "BR"),
        (TaxIdentityKind.CNPJ, "00000000000000", "BR"),
        (TaxIdentityKind.CNPJ, "0425201100011", "BR"),
        (TaxIdentityKind.FOREIGN, "US-123", "BR"),
        (TaxIdentityKind.FOREIGN, "X", "US"),
        (TaxIdentityKind.FOREIGN, "US<script>", "US"),
        (TaxIdentityKind.CPF, "12345678909", "1A"),
        (TaxIdentityKind.CPF, "12345678909", "BRA"),
        (TaxIdentityKind.CPF, "", "BR"),
        (TaxIdentityKind.CPF, None, "BR"),
        (TaxIdentityKind.CPF, "12\n345678909", "BR"),
    ],
)
def test_invalid_fiscal_identities_fail_without_echoing_private_input(
    kind: TaxIdentityKind, raw: str, country: str
) -> None:
    with pytest.raises(MasterDataError) as caught:
        TaxIdentity(kind, raw, country)
    if raw:
        assert raw not in str(caught.value)


def test_foreign_registration_has_explicit_country_and_does_not_invent_a_cpf() -> None:
    value = TaxIdentity(TaxIdentityKind.FOREIGN, " us-123.45 ", "us")
    assert value.value == "US-123.45"
    assert value.country_code == "US"
    assert value.reference == "FOREIGN:US:***3.45"
