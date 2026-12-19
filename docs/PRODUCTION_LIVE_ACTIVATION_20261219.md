# Honeycomb Execution Core — Production LIVE Activation

Date: 2026-12-19  
Scope: Income / prestige pipeline — real order path only when fully armed.

## Hard boundaries (non-negotiable in this codebase)

- `EXECUTION_MODE=LIVE` requires `LIVE_ARMED=1`.
- Real Binance Futures API key + secret with **trading** permission must be supplied by the operator.
- `CONTROL_API_TOKEN` must be ≥ 32 bytes (generate: `openssl rand -hex 32`).
- No password or API secret is stored in Git. Ever.
- Guard approval digest + risk profile must exist in Supabase before open/close is accepted.

## Operator steps (run on Linux x64 VPS only)

```bash
git clone https://github.com/Erdemhasates35/honeycomb-execution-core.git
cd honeycomb-execution-core
npm ci
cp .env.example .env
```

Edit `.env` (never commit):

```env
EXECUTION_MODE=LIVE
LIVE_ARMED=1
TESTNET_ARMED=0
HONEYCOMB_MODE=LIVE
LIVE_EXCHANGE=BINANCE_FUTURES
BINANCE_API_KEY=<your-production-key>
BINANCE_API_SECRET=<your-production-secret>
CONTROL_API_TOKEN=<openssl-rand-hex-32>
NEXUS_EXECUTOR_ID=erdem-primary-01
NEXUS_ACCOUNT_LABEL=main-live
NEXUS_STRATEGY_CODE=alpha-core
NEXUS_RISK_PROFILE_CODE=conservative-v1
NEXUS_SETTLEMENT_ASSET=USDT
MAX_LEVERAGE=5
MAX_DAILY_LOSS_USDT=100
MAX_DRAWDOWN_PERCENT=5
MAX_OPEN_POSITIONS=3
MAX_POSITION_SIZE_USDT=500
AUTO_PAPER=0
SIMULATION=0
DRY_RUN=0
MOCK_ADAPTER=0
```

Start:

```bash
npm run start:api
```

Health:

```bash
curl -s http://127.0.0.1:8080/health
```

Authenticated status (Bearer token required):

```bash
curl -s -H "Authorization: Bearer $CONTROL_API_TOKEN" http://127.0.0.1:8080/status
```

## Live order path (only after Guard is wired)

```http
POST /order/open
Authorization: Bearer <CONTROL_API_TOKEN>
Content-Type: application/json

{
  "symbol": "BTCUSDT",
  "side": "LONG",
  "quantity": 0.001,
  "leverage": 1,
  "idempotencyKey": "unique-client-key-uuid",
  "guardApprovalDigest": "signed-digest-from-guard-service"
}
```

The service rejects the request unless risk limits and the signed Guard digest both pass.

## Prestige / income note

This repository is positioned as institutional-grade execution infrastructure.  
Live profitability claims are forbidden until multi-day reconciled testnet + live paper trails exist.
