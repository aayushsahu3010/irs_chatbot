from typing import Protocol
from datetime import date, datetime


class IncidentReports(Protocol):
    def counts(self, *, start: date, end: date, district: str | None,
               hazard: str | None, actor: str) -> list[dict]:
        """Return authorized aggregates from an approved read-only source."""


class OfficialAlerts(Protocol):
    def current(self, *, jurisdiction: str, now: datetime) -> list[dict]:
        """Return verified, timestamped, unexpired alerts."""
