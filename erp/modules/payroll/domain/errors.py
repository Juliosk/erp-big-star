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


class PayrollConflictError(PayrollError):
    code = "PAYROLL_CONFLICT"


class PayrollVersionConflictError(PayrollError):
    code = "VERSION_CONFLICT"


class ImmutablePayrollError(PayrollError):
    code = "PAYROLL_IMMUTABLE"


class PayrollNotFoundError(PayrollError):
    code = "PAYROLL_RESOURCE_NOT_FOUND"


__all__ = [
    "ImmutablePayrollError",
    "PayrollConflictError",
    "PayrollError",
    "PayrollNotFoundError",
    "PayrollScopeError",
    "PayrollSodError",
    "PayrollStateError",
    "PayrollTableGapError",
    "PayrollVersionConflictError",
]
