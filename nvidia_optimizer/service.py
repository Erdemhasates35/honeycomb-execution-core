from __future__ import annotations

import hmac
import os
import time
from typing import Any, Literal

import numpy as np
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator


SolverName = Literal["auto", "cuopt", "clarabel", "osqp", "scs"]


class AllocationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    assets: list[str] = Field(min_length=2, max_length=100)
    expected_returns: list[float]
    covariance_matrix: list[list[float]]
    risk_aversion: float = Field(default=1.0, gt=0, le=1_000_000)
    max_weight: float = Field(default=1.0, gt=0, le=1)
    target_return: float | None = None
    solver: SolverName | None = None
    compare_classical: bool = False

    @model_validator(mode="after")
    def validate_dimensions(self) -> "AllocationRequest":
        count = len(self.assets)
        if len(set(self.assets)) != count or any(not asset.strip() for asset in self.assets):
            raise ValueError("assets_must_be_unique_nonempty_names")
        if len(self.expected_returns) != count:
            raise ValueError("expected_returns_length_must_match_assets")
        if len(self.covariance_matrix) != count or any(len(row) != count for row in self.covariance_matrix):
            raise ValueError("covariance_matrix_must_be_square_and_match_assets")
        if self.max_weight * count < 1.0 - 1e-9:
            raise ValueError("max_weight_constraints_make_full_allocation_infeasible")
        if self.target_return is not None and not np.isfinite(self.target_return):
            raise ValueError("target_return_must_be_finite")
        return self


class FrontierRequest(AllocationRequest):
    target_returns: list[float] = Field(min_length=2, max_length=25)

    @model_validator(mode="after")
    def validate_targets(self) -> "FrontierRequest":
        if any(not np.isfinite(value) for value in self.target_returns):
            raise ValueError("target_returns_must_be_finite")
        if len(set(self.target_returns)) != len(self.target_returns):
            raise ValueError("target_returns_must_be_unique")
        return self


def _load_cvxpy():
    try:
        import cvxpy as cp
    except ImportError as exc:
        raise HTTPException(status_code=503, detail="cvxpy_not_installed") from exc
    return cp


def _select_solver(requested: str | None, installed_solvers: set[str]) -> str:
    selected = (requested or os.getenv("NEXUS_OPTIMIZER_SOLVER", "auto")).strip().lower()
    if selected == "auto":
        for candidate in ("CUOPT", "CLARABEL", "OSQP", "SCS"):
            if candidate in installed_solvers:
                return candidate
        raise HTTPException(status_code=503, detail="no_supported_optimizer_solver_installed")

    normalized = selected.upper()
    if normalized not in {"CUOPT", "CLARABEL", "OSQP", "SCS"}:
        raise HTTPException(status_code=400, detail="unsupported_optimizer_solver")
    if normalized not in installed_solvers:
        if normalized == "CUOPT":
            raise HTTPException(status_code=503, detail="cuopt_solver_not_installed_or_gpu_runtime_unavailable")
        raise HTTPException(status_code=503, detail=f"requested_solver_not_installed:{normalized}")
    return normalized


def _validated_arrays(request: AllocationRequest) -> tuple[np.ndarray, np.ndarray]:
    returns = np.asarray(request.expected_returns, dtype=np.float64)
    covariance = np.asarray(request.covariance_matrix, dtype=np.float64)
    if not np.isfinite(returns).all() or not np.isfinite(covariance).all():
        raise HTTPException(status_code=422, detail="optimization_inputs_must_be_finite")
    if not np.allclose(covariance, covariance.T, rtol=1e-7, atol=1e-10):
        raise HTTPException(status_code=422, detail="covariance_matrix_must_be_symmetric")
    covariance = (covariance + covariance.T) / 2.0
    try:
        minimum_eigenvalue = float(np.linalg.eigvalsh(covariance).min())
    except np.linalg.LinAlgError as exc:
        raise HTTPException(status_code=422, detail="covariance_matrix_eigendecomposition_failed") from exc
    if minimum_eigenvalue < -1e-8:
        raise HTTPException(status_code=422, detail="covariance_matrix_must_be_positive_semidefinite")
    return returns, covariance


def _solve(
    request: AllocationRequest,
    solver: str,
    objective_kind: Literal["return_risk", "minimum_variance"] = "return_risk",
    target_return: float | None = None,
) -> dict[str, Any]:
    cp = _load_cvxpy()
    returns, covariance = _validated_arrays(request)
    weights = cp.Variable(len(request.assets), name="allocation_weights")
    constraints = [
        cp.sum(weights) == 1.0,
        weights >= 0.0,
        weights <= request.max_weight,
    ]
    if target_return is not None:
        constraints.append(returns @ weights >= float(target_return))

    variance = cp.quad_form(weights, cp.psd_wrap(covariance))
    if objective_kind == "minimum_variance":
        objective = cp.Minimize(variance)
    else:
        objective = cp.Minimize(request.risk_aversion * variance - returns @ weights)

    problem = cp.Problem(objective, constraints)
    started = time.perf_counter()
    try:
        problem.solve(solver=solver, warm_start=True, verbose=False)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"optimizer_solver_execution_failed:{solver}") from exc
    elapsed = time.perf_counter() - started

    status = str(problem.status)
    if weights.value is None or status not in {cp.OPTIMAL, cp.OPTIMAL_INACCURATE}:
        return {
            "status": status,
            "solver_used": solver,
            "solve_time_sec": elapsed,
            "weights": None,
            "objective": None,
            "expected_return": None,
            "variance": None,
            "volatility": None,
            "optimal": False,
        }

    solved_weights = np.asarray(weights.value, dtype=np.float64).reshape(-1)
    expected_return = float(returns @ solved_weights)
    solved_variance = max(0.0, float(solved_weights @ covariance @ solved_weights))
    return {
        "status": status,
        "solver_used": solver,
        "solve_time_sec": elapsed,
        "weights": {asset: float(solved_weights[index]) for index, asset in enumerate(request.assets)},
        "objective": float(problem.value) if problem.value is not None else None,
        "expected_return": expected_return,
        "variance": solved_variance,
        "volatility": float(np.sqrt(solved_variance)),
        "optimal": status == cp.OPTIMAL,
    }


def solve_capital_allocation(request: AllocationRequest) -> dict[str, Any]:
    cp = _load_cvxpy()
    installed = set(cp.installed_solvers())
    solver = _select_solver(request.solver, installed)
    result = _solve(request, solver, target_return=request.target_return)
    if result["weights"] is None:
        raise HTTPException(status_code=422, detail=f"allocation_problem_not_solved:{result['status']}")

    comparison: dict[str, Any] | None = None
    if request.compare_classical:
        comparison_solver = (
            next((candidate for candidate in ("CLARABEL", "OSQP", "SCS") if candidate in installed), None)
            if solver == "CUOPT"
            else ("CUOPT" if "CUOPT" in installed else None)
        )
        if comparison_solver and comparison_solver in installed:
            baseline = _solve(request, comparison_solver)
            comparison = {
                "available": baseline["weights"] is not None,
                "solver_used": comparison_solver,
                "status": baseline["status"],
                "solve_time_sec": baseline["solve_time_sec"],
                "objective": baseline["objective"],
                "relative_objective_gap": (
                    abs(float(result["objective"]) - float(baseline["objective"]))
                    / max(abs(float(baseline["objective"])), 1e-12)
                    if baseline["objective"] is not None and result["objective"] is not None
                    else None
                ),
            }
        else:
            comparison = {"available": False, "reason": "comparison_solver_not_installed"}

    return {
        "ok": True,
        **result,
        "solver_requested": request.solver or os.getenv("NEXUS_OPTIMIZER_SOLVER", "auto"),
        "comparison": comparison,
        "advisory_only": True,
        "execution_authority": "none",
    }


def solve_frontier(request: FrontierRequest) -> dict[str, Any]:
    cp = _load_cvxpy()
    solver = _select_solver(request.solver, set(cp.installed_solvers()))
    samples: list[dict[str, Any]] = []
    for target in request.target_returns:
        point = _solve(request, solver, objective_kind="minimum_variance", target_return=target)
        samples.append({"target_return": float(target), **point})

    feasible = [point for point in samples if point["weights"] is not None]
    frontier: list[dict[str, Any]] = []
    for candidate in feasible:
        dominated = any(
            other is not candidate
            and other["expected_return"] >= candidate["expected_return"] - 1e-9
            and other["volatility"] <= candidate["volatility"] + 1e-9
            and (
                other["expected_return"] > candidate["expected_return"] + 1e-9
                or other["volatility"] < candidate["volatility"] - 1e-9
            )
            for other in feasible
        )
        if not dominated:
            frontier.append(candidate)

    if not feasible:
        raise HTTPException(status_code=422, detail="frontier_has_no_feasible_points")
    frontier.sort(key=lambda point: (point["expected_return"], point["volatility"]))
    return {
        "ok": True,
        "solver_used": solver,
        "sample_count": len(samples),
        "feasible_count": len(feasible),
        "pareto_frontier": frontier,
        "samples": samples,
        "method": "epsilon_constraint",
        "advisory_only": True,
        "execution_authority": "none",
    }


def _authorize(authorization: str | None) -> None:
    expected = os.getenv("NEXUS_OPTIMIZER_API_TOKEN", "").strip()
    if len(expected) < 32:
        raise HTTPException(status_code=503, detail="optimizer_auth_not_configured")
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="authentication_required")
    supplied = authorization[7:].strip()
    if not hmac.compare_digest(supplied, expected):
        raise HTTPException(status_code=401, detail="authentication_failed")


app = FastAPI(
    title="Nexus NVIDIA Optimization Service",
    version="1.0.0",
    docs_url=None,
    redoc_url=None,
)


@app.get("/health")
def health() -> dict[str, Any]:
    try:
        cp = _load_cvxpy()
        installed = sorted(cp.installed_solvers())
        return {
            "status": "ready" if installed else "unavailable",
            "cvxpy_version": cp.__version__,
            "installed_solvers": installed,
            "cuopt_available": "CUOPT" in installed,
        }
    except HTTPException:
        return {"status": "unavailable", "reason": "cvxpy_not_installed"}


@app.post("/v1/capital-allocation/optimize")
def optimize(
    request: AllocationRequest,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _authorize(authorization)
    return solve_capital_allocation(request)


@app.post("/v1/capital-allocation/frontier")
def frontier(
    request: FrontierRequest,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _authorize(authorization)
    return solve_frontier(request)
