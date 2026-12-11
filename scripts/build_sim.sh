#!/usr/bin/env bash
# =============================================================================
# build_sim.sh — 用 Verilator 把 rtl/dmx512_rx.v 与 C++ harness 编译为仿真器
#
# 环境变量：
#   VERILATOR       verilator 可执行文件（默认 PATH 中的 verilator）
#   VERILATOR_ROOT  Verilator 根目录（Debian 安装通常无需设置）
#   BUILD_DIR       构建目录（默认 <repo>/build）
#   JOBS            并行编译数（默认 nproc；内存受限环境可调小）
# =============================================================================
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERILATOR_BIN="${VERILATOR:-verilator}"
BUILD_DIR="${BUILD_DIR:-$ROOT/build}"
OBJ_DIR="$BUILD_DIR/obj"
JOBS="${JOBS:-$(nproc)}"

mkdir -p "$BUILD_DIR"

echo "[build_sim] verilator: $("$VERILATOR_BIN" --version 2>&1 | head -1)"
echo "[build_sim] root: $ROOT  build: $BUILD_DIR  jobs: $JOBS"

rm -rf "$OBJ_DIR"
mkdir -p "$OBJ_DIR"

# --trace        : 生成 VCD 波形支持（harness 可选输出 trace.vcd）
# --Wall         : 编译前同样做严格 lint（RTL 已保持零告警）
# --exe --build  : 直接编译 C++ harness 并链接出可执行文件
"$VERILATOR_BIN" \
    --cc --exe --build --trace --Wall \
    -j "$JOBS" \
    --top-module dmx512_rx \
    --Mdir "$OBJ_DIR" \
    "$ROOT/rtl/dmx512_rx.v" \
    "$ROOT/sim/dmx_sim_main.cpp" \
    -o dmx_sim

# Verilator 把可执行文件放在 Mdir 下（名称由 -o 指定）。
BIN="$(find "$OBJ_DIR" -maxdepth 1 -type f -name 'dmx_sim' -perm -111 | head -1 || true)"
if [[ -z "$BIN" ]]; then
    echo "[build_sim] ERROR: dmx_sim executable not found under $OBJ_DIR" >&2
    exit 1
fi
cp -f "$BIN" "$BUILD_DIR/dmx_sim"
echo "[build_sim] OK -> $BUILD_DIR/dmx_sim"

# 同时产出一份独立 lint 报告，供网页“锁存器检查”与交付证据使用。
LINT_LOG="$BUILD_DIR/lint.log"
set +e
"$VERILATOR_BIN" --lint-only --Wall --top-module dmx512_rx \
    "$ROOT/rtl/dmx512_rx.v" >"$LINT_LOG" 2>&1
LINT_RC=$?
set -e
echo "[build_sim] lint exit=$LINT_RC report=$LINT_LOG"
if [[ $LINT_RC -ne 0 ]]; then
    echo "[build_sim] RTL lint 未通过：" >&2
    cat "$LINT_LOG" >&2
    exit 1
fi
if grep -qi 'LATCH' "$LINT_LOG"; then
    echo "[build_sim] ERROR: lint 报告中出现 LATCH 告警" >&2
    cat "$LINT_LOG" >&2
    exit 1
fi
echo "[build_sim] lint clean (no warnings, no latch inference)"
