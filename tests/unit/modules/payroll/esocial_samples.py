"""Minimal structural S-1.3 samples, never presented as signed/XSD-certified returns."""

from decimal import Decimal
from uuid import uuid4

from erp.modules.payroll.domain.esocial import EventType

NAMES = {
    EventType.INSS: "evtBasesTrab",
    EventType.IRRF: "evtIrrfBenef",
    EventType.FGTS: "evtBasesFGTS",
    EventType.COMPANY_INSS: "evtCS",
    EventType.COMPANY_FGTS: "evtFGTS",
}
CPF = "52998224725"
EMPLOYER = "12345678000195"


def xml(
    kind: EventType,
    *,
    employer: str = EMPLOYER,
    cpf: str = CPF,
    base: str = "100.00",
    inss: str = "7.50",
    fgts: str = "8.00",
    irrf: str = "0.00",
    id: str | None = None,
) -> bytes:
    name = NAMES[kind]
    identity = id or "ID00" + uuid4().hex
    period = "2026-11" if kind is EventType.IRRF else "2026-10"
    receipt = "1.1.0000000000000000001"
    head = f"<ideEvento><nrRecArqBase>{receipt}</nrRecArqBase><indApuracao>1</indApuracao><perApur>{period}</perApur></ideEvento>"
    if kind in {EventType.COMPANY_INSS, EventType.COMPANY_FGTS}:
        head = f"<ideEvento><indApuracao>1</indApuracao><perApur>{period}</perApur></ideEvento>"
    employer_xml = f"<ideEmpregador><tpInsc>1</tpInsc><nrInsc>{employer}</nrInsc></ideEmpregador>"
    worker = f"<ideTrabalhador><cpfTrab>{cpf}</cpfTrab></ideTrabalhador>"
    if kind is EventType.INSS:
        body = (
            worker
            + f"<infoCpCalc><tpCR>108201</tpCR><vrCpSeg>{inss}</vrCpSeg><vrDescSeg>{inss}</vrDescSeg></infoCpCalc><infoCp><classTrib>99</classTrib><ideEstabLot><infoCategIncid><infoBaseCS><ind13>0</ind13><tpValor>11</tpValor><valor>{base}</valor></infoBaseCS><infoBaseCS><ind13>0</ind13><tpValor>21</tpValor><valor>{inss}</valor></infoBaseCS></infoCategIncid></ideEstabLot></infoCp>"
        )
    elif kind is EventType.IRRF:
        body = f"<ideTrabalhador><cpfBenef>{cpf}</cpfBenef><dmDev><perRef>2026-10</perRef><ideDmDev>DEMO-1</ideDmDev><tpPgto>1</tpPgto><dtPgto>2026-11-05</dtPgto><codCateg>101</codCateg><totApurMen><CRMen>056107</CRMen><vlrRendTrib>{base}</vlrRendTrib><vlrPrevOficial>{inss}</vlrPrevOficial><vlrCRMen>{irrf}</vlrCRMen></totApurMen></dmDev></ideTrabalhador>"
    elif kind is EventType.COMPANY_INSS:
        body = f"<infoCS><nrRecArqBase>{receipt}</nrRecArqBase><indExistInfo>1</indExistInfo><infoCPSeg><vrDescCP>{inss}</vrDescCP><vrCpSeg>{inss}</vrCpSeg></infoCPSeg></infoCS>"
    else:
        block = (
            "<infoBaseFGTS><basePerApur><tpValor>11</tpValor><indIncid>1</indIncid><"
            + ("remFGTS" if kind is EventType.FGTS else "baseFGTS")
            + f">{base}</"
            + ("remFGTS" if kind is EventType.FGTS else "baseFGTS")
            + "><"
            + ("dpsFGTS" if kind is EventType.FGTS else "vrFGTS")
            + f">{fgts}</"
            + ("dpsFGTS" if kind is EventType.FGTS else "vrFGTS")
            + "></basePerApur></infoBaseFGTS>"
        )
        if kind is EventType.FGTS:
            block = "<infoTrabFGTS>" + block + "</infoTrabFGTS>"
        body = (
            (worker if kind is EventType.FGTS else "")
            + "<infoFGTS>"
            + (
                f"<nrRecArqBase>{receipt}</nrRecArqBase><indExistInfo>1</indExistInfo>"
                if kind is EventType.COMPANY_FGTS
                else ""
            )
            + "<ideEstab><ideLotacao>"
            + block
            + "</ideLotacao></ideEstab></infoFGTS>"
        )
    return f'<eSocial xmlns="http://www.esocial.gov.br/schema/evt/{name}/v_S_01_03_00"><{name} Id="{identity}">{head}{employer_xml}{body}</{name}></eSocial>'.encode()


def metrics() -> tuple[tuple[str, Decimal], ...]:
    return tuple(
        sorted(
            {
                "INSS_BASE": Decimal("100.00"),
                "INSS_DUE": Decimal("7.50"),
                "INSS_WITHHELD": Decimal("7.50"),
                "INSS_RUBRIC": Decimal("7.50"),
                "IRRF_WAGES": Decimal("100.00"),
                "IRRF_INSS": Decimal("7.50"),
                "IRRF": Decimal("0.00"),
                "FGTS_BASE": Decimal("100.00"),
                "FGTS": Decimal("8.00"),
            }.items()
        )
    )
