"""Verified 2026 rule snapshot; future years must supply independently approved tables."""

from datetime import date
from decimal import Decimal as D

from erp.modules.payroll.domain.taxes import PayrollTaxRules, ProgressiveTable, TaxBand


def brazil_2026() -> PayrollTaxRules:
    start, end = date(2026, 1, 1), date(2026, 12, 31)
    return PayrollTaxRules(
        inss=ProgressiveTable(
            "INSS-EMPLOYEE-2026-01",
            start,
            end,
            (
                TaxBand(D("1621.00"), D("0.075")),
                TaxBand(D("2902.84"), D("0.09")),
                TaxBand(D("4354.27"), D("0.12")),
                TaxBand(D("8475.55"), D("0.14")),
            ),
            "Portaria Interministerial MPS/MF 13/2026; MOS S-1.3 S-5001",
        ),
        irrf=ProgressiveTable(
            "IRRF-MONTHLY-2026-01",
            start,
            end,
            (
                TaxBand(D("2428.80"), D("0")),
                TaxBand(D("2826.65"), D("0.075"), D("182.16")),
                TaxBand(D("3751.05"), D("0.15"), D("394.16")),
                TaxBand(D("4664.68"), D("0.225"), D("675.49")),
                TaxBand(None, D("0.275"), D("908.73")),
            ),
            "RFB Tributacao 2026; Lei 15.270/2025",
        ),
        dependent_deduction=D("189.59"),
        simplified_deduction=D("607.20"),
        exempt_income_limit=D("5000.00"),
        reduction_income_limit=D("7350.00"),
        reduction_constant=D("978.62"),
        reduction_factor=D("0.133145"),
        fgts_rate=D("0.08"),
        apprentice_fgts_rate=D("0.02"),
        fgts_source="Lei 8.036/1990 art.15; MOS S-1.3 S-5003 item 1.13",
    )


__all__ = ["brazil_2026"]
