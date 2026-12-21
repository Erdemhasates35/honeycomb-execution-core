# NVIDIA cuOpt capital-allocation service

This is an optional, isolated optimization service for portfolio/capital-allocation research. It does not submit, sign, amend, or cancel exchange orders and is not part of the order-execution authority.

## What is integrated

- CVXPY models a convex mean-variance allocation problem.
- NVIDIA cuOpt is selected when installed and available (CUOPT solver).
- A classical CPU solver (CLARABEL, then OSQP, then SCS) remains available as a measured baseline.
- Explicit solver="cuopt" fails closed if cuOpt is unavailable; it never silently switches to a CPU solver.
- The Pareto endpoint uses an epsilon-constraint sweep and returns the sampled points plus the non-dominated frontier.
- The service reports the solver, status, solve time and comparison gap. It does not claim a GPU speedup without measured results.

## Platform requirements

NVIDIA cuOpt supports Linux x86_64 and aarch64, Python 3.12–3.14, and compatible NVIDIA GPUs/drivers. The current Honeycomb repository documents a Linux x64 execution host, but GPU presence and CUDA driver compatibility have not been verified. Android/Termux is not a supported cuOpt production host.

Choose the optional dependency file that matches the host's CUDA runtime:

- CUDA 12: python -m pip install -r nvidia_optimizer/requirements-cu12.txt
- CUDA 13: python -m pip install -r nvidia_optimizer/requirements-cu13.txt

For CPU-only CI and baseline verification:

python -m pip install -r nvidia_optimizer/requirements-test.txt

Do not install both CUDA variants. Confirm the host's GPU and driver first with nvidia-smi, and follow NVIDIA's current compatibility matrix.

## Run

Set a random service token (at least 32 characters) in the host's secret manager as NEXUS_OPTIMIZER_API_TOKEN. Select auto, cuopt, clarabel, osqp, or scs with NEXUS_OPTIMIZER_SOLVER.

Run behind a TLS reverse proxy, bound to loopback:

uvicorn nvidia_optimizer.service:app --host 127.0.0.1 --port 8091

The /health route reports the installed CVXPY solvers and whether CUOPT is available. It does not prove GPU performance.

## API

The Honeycomb authenticated control API exposes these advisory-only routes:

- POST /optimization/capital-allocation
- POST /optimization/capital-allocation/frontier

Configure the execution host with NVIDIA_OPTIMIZER_URL (HTTPS base URL) and NVIDIA_OPTIMIZER_TOKEN (the same service token). The service accepts assets, expected_returns, covariance_matrix, risk_aversion, max_weight, and optional solver settings. The frontier route also requires user-supplied target_returns.

All inputs must come from a real, timestamped market-data pipeline. The optimizer does not fetch or fabricate returns/covariance inputs. Validate data windows, units, missing values, survivorship/look-ahead bias, transaction costs, funding, fees, liquidity and slippage before interpreting any result.

## Safety and interpretation

- Output is a research/advisory allocation only; no automated order path consumes it.
- optimal_inaccurate is explicitly marked non-optimal.
- compare_classical=true runs a second solver when available and reports the observed objective gap and solve times.
- A solver error, infeasible model, missing credentials, missing dependency or missing GPU solver returns an explicit error; no synthetic success is returned.
- MIP/QP capability boundaries follow NVIDIA's current support matrix. This service uses a continuous convex QP; it does not claim cuOpt's beta MIP optimality certification.

## Research boundary

CUDA-Q/QAOA, cuDF, cuGraph and cuML are not wired into live execution. There is currently no verified QPU/GPU host, no sufficiently characterized graph workload, and no validated ML training dataset in this repository. They remain separate research candidates until a representative workload and benchmark justify deployment. Quantum methods are not assumed to outperform classical solvers.
