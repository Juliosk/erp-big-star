"""Version envelope for immutable HR aggregates."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class HrRecord[T]:
    value: T
    version: int


__all__ = ["HrRecord"]
