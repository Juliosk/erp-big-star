"""Bounded, namespace-aware S-1.3 totalizer XML parsing; no entity expansion or network I/O."""

from collections import defaultdict
from datetime import date
from decimal import Context, Decimal, InvalidOperation, localcontext
from io import BytesIO
from xml.etree.ElementTree import Element, ParseError

from defusedxml.common import DefusedXmlException
from defusedxml.ElementTree import iterparse

from erp.modules.payroll.domain.esocial import EsocialError, EventType, ReturnMetric, Totalizer

EVENTS = {
    "evtBasesTrab": EventType.INSS,
    "evtIrrfBenef": EventType.IRRF,
    "evtBasesFGTS": EventType.FGTS,
    "evtCS": EventType.COMPANY_INSS,
    "evtFGTS": EventType.COMPANY_FGTS,
}
BASE = "http://www.esocial.gov.br/schema/evt/"
LAYOUT = "v_S_01_03_00"


class EsocialReturnParser:
    MAX_BYTES = 8 * 1024 * 1024

    def parse(self, content: bytes) -> tuple[Totalizer, ...]:
        if not isinstance(content, bytes) or not content or len(content) > self.MAX_BYTES:
            raise EsocialError("Return file is empty or exceeds 8 MiB.")
        events: list[Element] = []
        depth, nodes = 0, 0
        active_event_depth: int | None = None
        try:
            for action, node in iterparse(
                BytesIO(content),
                events=("start", "end"),
                forbid_dtd=True,
                forbid_entities=True,
                forbid_external=True,
            ):
                if action == "end":
                    if active_event_depth == depth:
                        active_event_depth = None
                    depth -= 1
                    continue
                depth += 1
                nodes += 1
                if depth > 64 or nodes > 100000:
                    raise EsocialError("Return XML exceeds structural bounds.")
                local = node.tag.rsplit("}", 1)[-1]
                if local in EVENTS:
                    if active_event_depth is not None or len(events) >= 100:
                        raise EsocialError("Nested events or excessive event count.")
                    events.append(node)
                    active_event_depth = depth
                elif local.startswith("evt"):
                    raise EsocialError("Upload must contain supported totalizer events only.")
        except ParseError, DefusedXmlException, ValueError:
            raise EsocialError("Unsafe or malformed return XML.") from None
        if not events:
            raise EsocialError("Upload must contain supported totalizer events only.")
        result = tuple(self._event(node) for node in events)
        if len({r.event_id for r in result}) != len(result):
            raise EsocialError("Duplicate event identity inside the return file.")
        return result

    def _event(self, event: Element) -> Totalizer:
        name = event.tag.rsplit("}", 1)[-1]
        ns = BASE + name + "/" + LAYOUT
        if event.tag != "{" + ns + "}" + name or any(
            not n.tag.startswith("{" + ns + "}")
            and not n.tag.startswith("{http://www.w3.org/2000/09/xmldsig#}")
            for n in event.iter()
        ):
            raise EsocialError("Unsupported or mixed eSocial namespaces.")
        kind = EVENTS[name]
        prefix = "{" + ns + "}"

        def find(node: Element, path: str) -> list[Element]:
            return node.findall("/".join(prefix + p for p in path.split("/")))

        for singleton in (
            "ideEvento",
            "ideEmpregador",
            "ideTrabalhador",
            "infoCp",
            "infoFGTS",
            "infoCS",
        ):
            if len(find(event, singleton)) > 1:
                raise EsocialError("Duplicate singleton totalizer group.")

        def text(node: Element, path: str, *, optional: bool = False) -> str | None:
            values = find(node, path)
            if not values and optional:
                return None
            if (
                len(values) != 1
                or list(values[0])
                or not values[0].text
                or len(values[0].text) > 1024
            ):
                raise EsocialError("Missing, duplicate or malformed totalizer field.")
            return values[0].text.strip()

        def required(node: Element, path: str) -> str:
            value = text(node, path)
            assert value is not None
            return value

        def number(node: Element, path: str) -> Decimal | None:
            value = text(node, path, optional=True)
            if value is None:
                return None
            import re

            if re.fullmatch(r"[0-9]{1,14}(?:\.[0-9]{1,2})?", value) is None:
                raise EsocialError("Totalizer amounts require a dot decimal separator and cents.")
            try:
                return Decimal(value)
            except InvalidOperation:
                raise EsocialError("Invalid totalizer amount.") from None

        period = required(event, "ideEvento/perApur")
        indicator = text(event, "ideEvento/indApuracao", optional=True)
        if (
            (indicator is not None and indicator not in {"1", "2"})
            or (indicator == "1" and len(period) != 7)
            or (indicator == "2" and len(period) != 4)
        ):
            raise EsocialError("Assessment indicator and period disagree.")
        if kind in {EventType.COMPANY_INSS, EventType.COMPANY_FGTS}:
            existence = required(
                event,
                ("infoCS" if kind is EventType.COMPANY_INSS else "infoFGTS") + "/indExistInfo",
            )
            if existence not in {"1", "2", "3"}:
                raise EsocialError("Invalid movement indicator.")
        cpf = None
        if kind in {EventType.INSS, EventType.IRRF, EventType.FGTS}:
            cpf = required(
                event, "ideTrabalhador/" + ("cpfBenef" if kind is EventType.IRRF else "cpfTrab")
            )
        receipt = required(
            event,
            "ideEvento/nrRecArqBase"
            if kind in {EventType.INSS, EventType.IRRF, EventType.FGTS}
            else (
                "infoCS/nrRecArqBase" if kind is EventType.COMPANY_INSS else "infoFGTS/nrRecArqBase"
            ),
        )
        totals: dict[tuple[str, str, date | None], Decimal] = defaultdict(lambda: Decimal("0.00"))
        gaps: set[str] = set()

        def add(
            node: Element, path: str, metric: str, ref: str = period, payment: date | None = None
        ) -> None:
            value = number(node, path)
            if value is None:
                gaps.add("MISSING_FIELD:" + path.upper())
            else:
                with localcontext(Context(prec=38)):
                    totals[(metric, ref, payment)] += value

        if kind is EventType.INSS:
            for node in find(event, "infoCpCalc"):
                code = required(node, "tpCR")
                if code == "108201":
                    add(node, "vrCpSeg", "INSS_DUE")
                    add(node, "vrDescSeg", "INSS_WITHHELD")
                else:
                    gaps.add("UNMAPPED_CP_CR:" + code)
            for node in find(event, "infoCp/ideEstabLot/infoCategIncid/infoBaseCS"):
                code = required(node, "tpValor")
                if required(node, "ind13") == "0" and code in {"11", "19", "21"}:
                    add(node, "valor", "INSS_RUBRIC" if code == "21" else "INSS_BASE")
                else:
                    gaps.add("UNMAPPED_CP_BASE:" + code)
        elif kind is EventType.IRRF:
            for node in find(event, "ideTrabalhador/dmDev"):
                ref = required(node, "perRef")
                try:
                    payment = date.fromisoformat(required(node, "dtPgto"))
                except ValueError:
                    raise EsocialError("Invalid payment date.") from None
                if payment.strftime("%Y-%m") != period:
                    raise EsocialError("Payment date and cash assessment period disagree.")
                if required(node, "tpPgto") != "1":
                    gaps.add("NON_REGULAR_IRRF_PAYMENT")
                for total in find(node, "totApurMen"):
                    code = required(total, "CRMen")
                    if code == "056107":
                        for source, target in (
                            ("vlrRendTrib", "IRRF_WAGES"),
                            ("vlrPrevOficial", "IRRF_INSS"),
                            ("vlrCRMen", "IRRF"),
                        ):
                            add(total, source, target, ref, payment)
                        for field_name in ("vlrRendTrib13", "vlrCR13Men", "vlrPrevOficial13"):
                            if number(total, field_name) not in {None, Decimal(0)}:
                                gaps.add("THIRTEENTH_IRRF_OUTSIDE_REGULAR_PAYROLL")
                    else:
                        gaps.add("UNMAPPED_IRRF_CR:" + code)
            if not find(event, "ideTrabalhador/dmDev"):
                gaps.add("IRRF_REFERENCE_PERIOD_NOT_AVAILABLE")
            if find(event, "ideTrabalhador/infoIRComplem"):
                gaps.add("IRRF_COMPLEMENT_REQUIRES_SPECIALIZED_REVIEW")
        elif kind in {EventType.FGTS, EventType.COMPANY_FGTS}:
            path = (
                "infoFGTS/ideEstab/ideLotacao/"
                + ("infoTrabFGTS/" if kind is EventType.FGTS else "")
                + "infoBaseFGTS/basePerApur"
            )
            for node in find(event, path):
                code = required(node, "tpValor")
                if code in {"11", "15"} and required(node, "indIncid") == "1":
                    add(node, "remFGTS" if kind is EventType.FGTS else "baseFGTS", "FGTS_BASE")
                    add(node, "dpsFGTS" if kind is EventType.FGTS else "vrFGTS", "FGTS")
                else:
                    gaps.add("UNMAPPED_FGTS_BASE:" + code)
            if (
                kind is EventType.COMPANY_FGTS
                and required(event, "infoFGTS/indExistInfo") in {"2", "3"}
                and not find(event, path)
            ):
                totals[("FGTS_BASE", period, None)] = Decimal("0.00")
                totals[("FGTS", period, None)] = Decimal("0.00")
        else:
            for node in find(event, "infoCS/infoCPSeg"):
                add(node, "vrDescCP", "INSS_WITHHELD")
                add(node, "vrCpSeg", "INSS_DUE")
            gaps.add("EMPLOYER_CONTRIBUTIONS_NOT_CALCULATED_BY_PAYROLL")
        for context_name in ("infoPerRef", "infoBasePerAntE", "basesCp13", "procJudTrab", "procCS"):
            if event.findall(".//" + prefix + context_name):
                gaps.add("SPECIAL_CONTEXT:" + context_name.upper())
        metrics = tuple(
            ReturnMetric(key, value, ref, payment)
            for (key, ref, payment), value in sorted(totals.items(), key=lambda item: str(item[0]))
        )
        return Totalizer(
            event.get("Id", ""),
            kind,
            period,
            required(event, "ideEmpregador/tpInsc"),
            required(event, "ideEmpregador/nrInsc"),
            receipt,
            cpf,
            metrics,
            tuple(sorted(gaps)),
        )
