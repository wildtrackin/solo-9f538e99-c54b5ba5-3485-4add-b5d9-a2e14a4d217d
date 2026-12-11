#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
run_iverilog_check.py — 用 Icarus Verilog（独立于 Verilator 的第二个仿真器）
编译 rtl/dmx512_rx.v + sim/tb_dmx512_iv.v，播放 scenario.py 生成的周期向量，
解析测试台 EV/SUM 输出并断言关键行为，作为 RTL 兼容性/正确性的交叉证据。

若系统没有 iverilog/vvp，打印 SKIP 并以 0 退出（Docker 主交付路径不依赖它）。

环境变量：
  IVERILOG   iverilog 可执行文件（默认 PATH 查找）
  VVP        vvp 可执行文件（默认与 iverilog 同目录或 PATH）
  REPORT_DIR 证据目录（默认 <repo>/reports）
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from typing import Dict, List, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "sim"))
import scenario  # noqa: E402

REPORT_DIR = os.environ.get("REPORT_DIR", os.path.join(ROOT, "reports"))
WORK = os.path.join(REPORT_DIR, "iverilog-work")
RTL = os.path.join(ROOT, "rtl", "dmx512_rx.v")
TB = os.path.join(ROOT, "sim", "tb_dmx512_iv.v")

CROSS_SCENARIOS = [
    (
        "iv_addr_change",
        {
            "schema": "dmx-bench/v1",
            "title": "Icarus 交叉：帧内 A 1→7，下一帧生效",
            "addr_initial": 1,
            "reset_cycles": 6,
            "idle_cycles": 24,
            "frames": [
                {"slots": [0, 11, 22, 33, 42],
                 "pre_break_bits": 24, "mab_bits": 2,
                 "bad_stop": None, "early_break": None},
                {"slots": [0, 0, 0, 0, 0, 0, 0, 101, 102, 103, 104, 0],
                 "pre_break_bits": 24, "mab_bits": 2,
                 "bad_stop": None, "early_break": None},
            ],
            "addr_changes": [
                {"mode": "in_frame", "frame": 0, "slot": 2, "cell": 0, "addr": 7}
            ],
        },
        [(1, [11, 22, 33, 42]), (7, [101, 102, 103, 104])],
    ),
    (
        "iv_bad_stop_recover",
        scenario.preset_scenarios()["bad_stop_recover"],
        [(1, [16, 32, 48, 64])],
    ),
]


def write_vector(scn: Dict, path: str) -> int:
    b = scenario.build_stimulus(scn)
    events = sorted(b.addr_events)
    addr = int(scn["addr_initial"])
    ei = 0
    lines: List[str] = []
    for c, lvl in enumerate(b.dmx):
        while ei < len(events) and events[ei][0] <= c:
            addr = events[ei][1]
            ei += 1
        lines.append(f"{lvl} {addr}\n")
    with open(path, "w", encoding="utf-8") as fh:
        fh.writelines(lines)
    return b.cycles


def parse_events(log: str):
    updates: List[Tuple[int, List[int]]] = []
    framings: List[int] = []
    summ = None
    for ln in log.splitlines():
        if ln.startswith("EV|"):
            p = ln.split("|")
            # 格式：EV|<cycle>|<kind>|...
            kind = p[2] if len(p) > 2 else ""
            if kind == "update" and len(p) >= 8:
                cyc = int(p[1])
                ch = [int(p[3]), int(p[4]), int(p[5]), int(p[6])]
                addr = int(p[7])
                updates.append((addr, ch))
            elif kind == "framing" and len(p) >= 4:
                framings.append(int(p[3]))
        elif ln.startswith("SUM|"):
            kv = dict(kv.split("=", 1) for kv in ln.split("|")[1:] if "=" in kv)
            summ = kv
    return updates, framings, summ


def main() -> int:
    iverilog = os.environ.get("IVERILOG") or shutil.which("iverilog")
    vvp = os.environ.get("VVP")
    if not vvp:
        if iverilog and os.path.dirname(iverilog):
            cand = os.path.join(os.path.dirname(iverilog), "vvp")
            vvp = cand if os.path.exists(cand) else shutil.which("vvp")
        else:
            vvp = shutil.which("vvp")
    if not iverilog or not vvp:
        print("[iverilog-check] SKIP: 未找到 iverilog/vvp（Docker 主路径使用 Verilator）")
        return 0

    os.makedirs(WORK, exist_ok=True)
    vvp_out = os.path.join(WORK, "tb.vvp")
    compile_cmd = [iverilog, "-g2012", "-Wall", "-o", vvp_out, RTL, TB]
    print("[iverilog-check] compile:", " ".join(compile_cmd))
    cp = subprocess.run(compile_cmd, capture_output=True, text=True, timeout=120)
    compile_log = cp.stdout + cp.stderr
    if cp.returncode != 0:
        print(compile_log)
        with open(os.path.join(REPORT_DIR, "iverilog-crosscheck.log"), "w") as fh:
            fh.write("COMPILE FAILED\n" + compile_log)
        return 1
    print(compile_log.strip() or "[iverilog-check] compile clean")

    all_logs = ["# Icarus Verilog 交叉验证日志", ""]
    failures: List[str] = []
    for name, scn, expect_upd in CROSS_SCENARIOS:
        vec = os.path.join(WORK, name + ".vec")
        ncyc = write_vector(scn, vec)
        run = subprocess.run([vvp, vvp_out, f"+VEC={vec}",
                             f"+RST={scn.get('reset_cycles', 6)}"],
                            capture_output=True, text=True, timeout=180)
        log = run.stdout + run.stderr
        all_logs.append(f"## {name} (cycles={ncyc}, vvp rc={run.returncode})")
        all_logs.append("```")
        all_logs.append(log.strip())
        all_logs.append("```")
        updates, framings, summ = parse_events(log)
        print(f"[{name}] cycles={ncyc} updates={updates} framings={framings} sum={summ}")
        if run.returncode != 0:
            failures.append(f"{name}: vvp rc={run.returncode}: {run.stderr[-300:]}")
        if updates != expect_upd:
            failures.append(f"{name}: updates want={expect_upd} got={updates}")
        if summ and "final" in summ:
            final = [int(x) for x in summ["final"].split(",")]
            want_final = expect_upd[-1][1]
            if final != want_final:
                failures.append(f"{name}: final want={want_final} got={final}")
        if name == "iv_bad_stop_recover" and not framings:
            failures.append(f"{name}: 期望至少 1 个 framing 事件，实际 {framings}")

    log_path = os.path.join(REPORT_DIR, "iverilog-crosscheck.log")
    with open(log_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(all_logs) + "\n")
    print(f"[iverilog-check] log -> {log_path}")
    if failures:
        print("[iverilog-check] FAIL:")
        for f in failures:
            print("  -", f)
        return 1
    print("[iverilog-check] PASS: Icarus 11 与 Verilator 行为一致")
    return 0


if __name__ == "__main__":
    sys.exit(main())
