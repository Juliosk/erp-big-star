"""Public pure RH integration contract. No payroll or infrastructure dependency."""

from erp.modules.hr.domain.payroll_summary import (
    PayrollAllocationError,
    PayrollAttendanceAllocation,
)

__all__ = ["PayrollAllocationError", "PayrollAttendanceAllocation"]
