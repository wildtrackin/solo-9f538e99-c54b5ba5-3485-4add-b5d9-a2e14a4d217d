#!/usr/bin/env bash
# 本地（非 Docker）启动联调网页：必要时先编译 Verilator 仿真器，再启动 Python 后端。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if [[ ! -x "$ROOT/build/dmx_sim" ]]; then
  echo "[run_local] 未发现 build/dmx_sim，先执行 scripts/build_sim.sh …"
  bash "$ROOT/scripts/build_sim.sh"
fi

export DMX_SIM_BIN="${DMX_SIM_BIN:-$ROOT/build/dmx_sim}"
export DMX_WORK_DIR="${DMX_WORK_DIR:-$ROOT/.work}"
export REPORT_DIR="${REPORT_DIR:-$ROOT/reports}"
# 若使用解压版 Verilator，可在此环境中指定：
#   VERILATOR=/path/to/verilator VERILATOR_ROOT=/path/to/root bash scripts/run_local.sh
export VERILATOR="${VERILATOR:-verilator}"

mkdir -p "$DMX_WORK_DIR" "$REPORT_DIR"
PORT="${PORT:-8080}"
HOST="${HOST:-0.0.0.0}"
echo "[run_local] http://localhost:${PORT}  (sim=$DMX_SIM_BIN)"
exec python3 -I "$ROOT/web/server.py" --host "$HOST" --port "$PORT"
