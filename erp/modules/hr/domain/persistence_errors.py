"""Stable HR persistence conflicts, independent of a database driver."""


class HrPersistenceError(ValueError):
    """A persistence invariant was violated."""


class HrScopeError(HrPersistenceError):
    """The aggregate belongs to another company."""


class HrConflictError(HrPersistenceError):
    """An identity or registration already exists."""


class HrVersionConflictError(HrPersistenceError):
    """The expected aggregate revision is stale."""


class ImmutableTimesheetError(HrPersistenceError):
    """A closed attendance snapshot cannot be replaced."""


__all__ = [
    "HrConflictError",
    "HrPersistenceError",
    "HrScopeError",
    "HrVersionConflictError",
    "ImmutableTimesheetError",
]
