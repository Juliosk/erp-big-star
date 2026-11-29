"""Stable payroll failures, independent of frameworks and persistence."""


class PayrollError(ValueError):
    code = "PAYROLL_VALIDATION_ERROR"


class PayrollScopeError(PayrollError):
    code = "PAYROLL_SCOPE_VIOLATION"


class PayrollTableGapError(PayrollError):
    code = "PAYROLL_TABLE_NOT_APPLICABLE"


class PayrollStateError(PayrollError):
    code = "PAYROLL_INVALID_STATE"


class PayrollSodError(PayrollError):
    code = "SOD_VIOLATION"


__all__ = [
    "PayrollError",
    "PayrollScopeError",
    "PayrollSodError",
    "PayrollStateError",
    "PayrollTableGapError",
]
