#!/bin/sh
# No-root launcher. Reuses the existing checkout when present; never deletes files.
set -eu

MODE=${1:-testnet}
MODE=$(printf '%s' "$MODE" | tr '[:upper:]' '[:lower:]')

if [ -d "$HOME/honeycomb-execution-core/.git" ]; then
  ROOT="$HOME/honeycomb-execution-core"
else
  ROOT="$HOME/honeycomb/honeycomb-execution-core"
fi

mkdir -p "$(dirname "$ROOT")" "$HOME/.honeycomb"
if [ ! -d "$ROOT/.git" ]; then
  git clone --depth 1 https://github.com/Erdemhasates35/honeycomb-execution-core.git "$ROOT"
fi

cd "$ROOT"
git pull --ff-only
export HONEYCOMB_LOCK_PATH="${HONEYCOMB_LOCK_PATH:-$HOME/.honeycomb/sf.lock}"

case "$MODE" in
  testnet)
    export EXECUTION_MODE=TESTNET
    export HONEYCOMB_MODE=TESTNET
    export TESTNET_ARMED=1
    export LIVE_ARMED=0
    export BINANCE_TESTNET_URL="${BINANCE_TESTNET_URL:-https://demo-fapi.binance.com}"
    ;;
  live)
    export EXECUTION_MODE=LIVE
    export HONEYCOMB_MODE=LIVE
    export LIVE_ARMED=1
    export TESTNET_ARMED=0
    export BINANCE_BASE_URL="${BINANCE_BASE_URL:-https://fapi.binance.com}"
    ;;
  *)
    echo "Usage: $0 [testnet|live]" >&2
    exit 2
    ;;
esac

exec python3 helix_sovereign_pro.py
