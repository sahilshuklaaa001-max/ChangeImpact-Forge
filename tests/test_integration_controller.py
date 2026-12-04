from dataclasses import replace
from pathlib import Path

import pytest

from changeimpact_forge import analyze_repository
from changeimpact_forge.integration.adapter import prepare_request
from changeimpact_forge.integration.backend import SimulatedBackend
from changeimpact_forge.integration.contracts import IntegrationResult, ProgressEvent, VERSION
from changeimpact_forge.integration.controller import BackendDisabledError, IntegrationController

FIXTURE = Path(__file__).parent / "fixtures" / "shopping"


def request():
    return prepare_request(analyze_repository(FIXTURE), "shop.inventory")


def test_real_backend_is_never_called():
    class RealBackend:
        def run(self, request):
            raise AssertionError("must not be called")
    with pytest.raises(BackendDisabledError):
        IntegrationController().run(request())
    with pytest.raises(BackendDisabledError):
        IntegrationController(RealBackend()).run(request())


def test_simulated_success_and_failure_remain_explicit():
    events = (ProgressEvent(1, "generation", "running", "fixture", True),
              ProgressEvent(2, "baseline", "passed", "fixture", True))
    result = IntegrationResult(VERSION, "completed", True, events, {"baseline": "passed", "reference": "not_run", "reverse": "not_run"}, 1, "simulated", "not_run")
    assert IntegrationController(SimulatedBackend(result)).run(request()) == result
    failure = replace(result, status="failed", error="simulated failure")
    assert IntegrationController(SimulatedBackend(failure)).run(request()).simulated


def test_unlabelled_or_out_of_order_results_rejected():
    result = IntegrationResult(VERSION, "completed", False)
    with pytest.raises(ValueError):
        IntegrationController(SimulatedBackend(result)).run(request())
    invalid = replace(result, simulated=True, events=(ProgressEvent(2, "repair", "failed", "fixture", True),))
    with pytest.raises(ValueError):
        IntegrationController(SimulatedBackend(invalid)).run(request())
    invalid_event = replace(invalid, events=(ProgressEvent(1, "repair", "failed", "fixture", False),))
    with pytest.raises(ValueError):
        IntegrationController(SimulatedBackend(invalid_event)).run(request())
