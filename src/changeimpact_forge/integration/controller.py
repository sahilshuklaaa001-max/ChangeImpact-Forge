"""Fail-closed controller: no real backend bridge is implemented or enabled."""
from .backend import Backend, SimulatedBackend
from .contracts import IntegrationRequest, IntegrationResult, VERSION


class BackendDisabledError(RuntimeError):
    pass


class IntegrationController:
    def __init__(self, backend: Backend | None = None):
        self._backend = backend

    def run(self, request: IntegrationRequest) -> IntegrationResult:
        if type(self._backend) is not SimulatedBackend:
            raise BackendDisabledError("Real backend execution is disabled pending approval and security review")
        result = self._backend.run(request)
        if result.schema_version != VERSION or not result.simulated or any(not e.simulated for e in result.events):
            raise ValueError("Simulation results and every event must be explicitly labelled simulated")
        if [e.sequence for e in result.events] != list(range(1, len(result.events) + 1)):
            raise ValueError("Simulation event sequence must be consecutive from 1")
        return result
