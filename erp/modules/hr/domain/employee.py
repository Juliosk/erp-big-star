"""Company-scoped employment identity."""

from dataclasses import dataclass, field, replace
from datetime import date
from uuid import UUID


@dataclass(frozen=True, slots=True)
class Employee:
    company_id: UUID
    employee_id: UUID
    person_id: UUID
    registration_number: str
    legal_name: str = field(repr=False)
    hired_on: date
    terminated_on: date | None = None

    def __post_init__(self) -> None:
        registration = self.registration_number.strip()
        name = self.legal_name.strip()
        if not registration or not name:
            raise ValueError("Employment registration and legal name are required.")
        if self.terminated_on is not None and self.terminated_on < self.hired_on:
            raise ValueError("Termination cannot precede admission.")
        object.__setattr__(self, "registration_number", registration)
        object.__setattr__(self, "legal_name", name)

    def terminate(self, on: date) -> Employee:
        if self.terminated_on is not None:
            raise ValueError("Employment has already ended.")
        return replace(self, terminated_on=on)


__all__ = ["Employee"]
