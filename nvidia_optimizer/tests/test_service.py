import numpy as np
import pytest
from fastapi import HTTPException

from nvidia_optimizer.service import (
    AllocationRequest,
    FrontierRequest,
    _select_solver,
    _validated_arrays,
    solve_capital_allocation,
    solve_frontier,
)


def allocation_request(**overrides):
    values = {
        "assets": ["BTCUSDT", "ETHUSDT", "SOLUSDT"],
        "expected_returns": [0.08, 0.12, 0.10],
        "covariance_matrix": [
            [0.040, 0.012, 0.010],
            [0.012, 0.060, 0.018],
            [0.010, 0.018, 0.050],
        ],
        "risk_aversion": 2.0,
        "max_weight": 0.8,
        "solver": "clarabel",
    }
    values.update(overrides)
    return AllocationRequest(**values)


def test_solver_selection_prefers_cuopt_only_when_installed():
    assert _select_solver("auto", {"CUOPT", "CLARABEL"}) == "CUOPT"
    assert _select_solver("auto", {"CLARABEL", "OSQP"}) == "CLARABEL"
    with pytest.raises(HTTPException) as error:
        _select_solver("cuopt", {"CLARABEL"})
    assert error.value.status_code == 503
    assert error.value.detail == "cuopt_solver_not_installed_or_gpu_runtime_unavailable"


def test_inputs_reject_non_psd_covariance():
    request = allocation_request(
        covariance_matrix=[
            [1.0, 2.0, 0.0],
            [2.0, 1.0, 0.0],
            [0.0, 0.0, 1.0],
        ]
    )
    with pytest.raises(HTTPException) as error:
        _validated_arrays(request)
    assert error.value.status_code == 422
    assert error.value.detail == "covariance_matrix_must_be_positive_semidefinite"


def test_allocation_returns_bounded_weights_and_no_execution_authority():
    result = solve_capital_allocation(allocation_request())
    weights = result["weights"]
    assert result["ok"] is True
    assert result["advisory_only"] is True
    assert result["execution_authority"] == "none"
    assert result["solver_used"] == "CLARABEL"
    assert sum(weights.values()) == pytest.approx(1.0, abs=1e-5)
    assert all(-1e-6 <= weight <= 0.8 + 1e-6 for weight in weights.values())
    assert np.isfinite(result["expected_return"])
    assert result["volatility"] >= 0.0


def test_epsilon_constraint_frontier_is_nondominated():
    request = FrontierRequest(
        **allocation_request().model_dump(),
        target_returns=[0.085, 0.095, 0.105],
    )
    result = solve_frontier(request)
    assert result["ok"] is True
    assert result["method"] == "epsilon_constraint"
    assert result["sample_count"] == 3
    assert result["feasible_count"] >= 1
    frontier = result["pareto_frontier"]
    for left, right in zip(frontier, frontier[1:]):
        assert left["expected_return"] <= right["expected_return"] + 1e-9
        assert left["volatility"] <= right["volatility"] + 1e-9


def test_explicit_solver_never_silently_falls_back(monkeypatch):
    monkeypatch.setenv("NEXUS_OPTIMIZER_SOLVER", "cuopt")
    with pytest.raises(HTTPException) as error:
        _select_solver(None, {"CLARABEL", "OSQP"})
    assert error.value.status_code == 503
