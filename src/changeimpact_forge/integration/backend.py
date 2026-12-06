"""Backend boundary. Only an explicitly constructed simulation is usable."""
from dataclasses import dataclass
from typing import Protocol

from .contracts import IntegrationRequest, IntegrationResult


class Backend(Protocol):
    def run(self, request: IntegrationRequest) -> IntegrationResult: ...


@dataclass(frozen=True)
class SimulatedBackend:
    """Static test double. Its result is always labelled simulated."""
    result: IntegrationResult

    def run(self, request: IntegrationRequest) -> IntegrationResult:
        return self.result
