#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
selfcheck.py — 用实际编译出的 Verilator RTL 仿真器跑全部场景并断言协议行为。

覆盖：
  * 6 个内置联调预设（标准双帧+帧内改地址 / 坏停止粘低 / 坏停止打断目标通道 /
    提前 break / 起始码非 0 / 综合改地址）；
  * tests/scenarios/*.json 中带 expect 的边界样本（A=509、20 位短 break 不达标、
    长帧帧内改地址到 A=100 等）。

每个场景都会：生成周期激励 -> 运行 build/dmx_sim（真实 RTL）-> 解析 JSON ->
把 RTL 解码值与场景注入值逐槽核对 -> 校验更新拍/锁存地址/输出/故障分类。

产出：
  <REPORT_DIR>/selfcheck-report.json
  <REPORT_DIR>/selfcheck-report.md
退出码 0 表示全部通过。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "sim"))

import scenario  # noqa: E402

SIM_BIN = os.environ.get("DMX_SIM_BIN", os.path.join(ROOT, "build", "dmx_sim"))
REPORT_DIR = os.environ.get("REPORT_DIR", os.path.join(ROOT, "reports"))
WORK_DIR = os.path.join(REPORT_DIR, "selfcheck-work")


def expected_updates(res_ann: Dict[str, Any]) -> List[Tuple[int, int, List[int]]]:
    return [(u["frame"], u["addr_lat"], list(u["ch"]))
            for u in res_ann["updates"]]


def evaluate(expect: Dict[str, Any], res: Dict[str, Any],
             ann: Dict[str, Any]) -> List[str]:
    fails: List[str] = []

    if "updates" in expect:
        got = expected_updates(ann)
        want = [(u["frame"], u["addr"], list(u["ch"])) for u in expect["updates"]]
        if got != want:
            fails.append(f"updates mismatch:\n  want={want}\n  got ={got}")

    if "final_ch" in expect:
        got = [res["final_outputs"][f"ch{i}"] for i in range(1, 5)]
        if got != list(expect["final_ch"]):
            fails.append(f"final_ch want={expect['final_ch']} got={got}")

    if "rtl_breaks" in expect:
        want = expect["rtl_breaks"]
        got = res["rtl_break_count"]
        if isinstance(want, int):
            if got != want:
                fails.append(f"rtl_breaks want={want} got={got}")
        elif isinstance(want, dict) and "min" in want:
            if got < int(want["min"]):
                fails.append(f"rtl_breaks want>={want['min']} got={got}")

    if "rtl_slots" in expect and res["rtl_slot_count"] != int(expect["rtl_slots"]):
        fails.append(f"rtl_slots want={expect['rtl_slots']} got={res['rtl_slot_count']}")

    if "real_fault_classes" in expect:
        got = sorted(e["error_class"] for e in ann["real_faults"])
        want = sorted(expect["real_fault_classes"])
        if got != want:
            fails.append(f"real_fault_classes want={want} got={got}")

    if "break_sync_count" in expect:
        got = sum(1 for e in ann["framing_errors"]
                  if e["error_class"] == "break_sync")
        if got != int(expect["break_sync_count"]):
            fails.append(f"break_sync_count want={expect['break_sync_count']} got={got}")

    if expect.get("all_slots_match", False) and not ann["all_slots_match"]:
        bad = [r for r in ann["slots_table"] if r.get("match") is False]
        fails.append(f"{ann['decode_mismatches']} decoded slots mismatch; "
                     f"first={bad[:3]}")

    if "decode_mismatches" in expect and \
            ann["decode_mismatches"] != int(expect["decode_mismatches"]):
        fails.append("decode_mismatches "
                     f"want={expect['decode_mismatches']} "
                     f"got={ann['decode_mismatches']}")

    return fails


def run_case(name: str, scn: Dict[str, Any], expect: Dict[str, Any],
             keep: bool = True) -> Dict[str, Any]:
    cdir = os.path.join(WORK_DIR, name)
    os.makedirs(cdir, exist_ok=True)
    t0 = time.time()
    built = scenario.build_stimulus(scn)
    stim_path = os.path.join(cdir, "stim.txt")
    result_path = os.path.join(cdir, "result.json")
    vcd_path = os.path.join(cdir, "trace.vcd")
    with open(stim_path, "w", encoding="utf-8") as fh:
        fh.write(built.stim_text())

    if not os.path.exists(SIM_BIN) and os.access(SIM_BIN, os.X_OK):
        pass
    proc = subprocess.run([SIM_BIN, stim_path, result_path, vcd_path],
                          capture_output=True, text=True, timeout=120)
    elapsed = time.time() - t0
    record: Dict[str, Any] = {
        "name": name, "title": scn.get("title", name),
        "cycles": built.cycles, "elapsed_s": round(elapsed, 3),
        "returncode": proc.returncode,
        "stdout_tail": proc.stdout.strip().splitlines()[-3:],
    }
    if proc.returncode != 0:
        record["ok"] = False
        record["failures"] = [f"simulator exited {proc.returncode}: {proc.stderr[-800:]}"]
        return record

    with open(result_path, "r", encoding="utf-8") as fh:
        res = json.load(fh)
    scenario.annotate_result(res, built)
    fails = evaluate(expect, res, res["annotated"])
    record["ok"] = not fails
    record["failures"] = fails
    record["rtl_breaks"] = res["rtl_break_count"]
    record["rtl_slots"] = res["rtl_slot_count"]
    record["final_ch"] = [res["final_outputs"][f"ch{i}"] for i in range(1, 5)]
    record["updates"] = expected_updates(res["annotated"])
    record["fault_classes"] = sorted(e["error_class"]
                                     for e in res["annotated"]["framing_errors"])
    record["slot_rows"] = len(res["annotated"]["slots_table"])
    record["all_slots_match"] = res["annotated"]["all_slots_match"]
    record["decode_mismatches"] = res["annotated"]["decode_mismatches"]
    if not keep:
        pass
    return record


PRESET_EXPECT: Dict[str, Dict[str, Any]] = {
    "standard": {
        "updates": [
            {"frame": 0, "addr": 1, "ch": [11, 22, 33, 42]},
            {"frame": 1, "addr": 10, "ch": [100, 120, 140, 160]},
        ],
        "final_ch": [100, 120, 140, 160],
        "rtl_breaks": 2,
        "real_fault_classes": [],
        "break_sync_count": 1,
        "all_slots_match": True,
    },
    "bad_stop_stuck": {
        "updates": [
            {"frame": 0, "addr": 1, "ch": [11, 22, 33, 42]},
            {"frame": 1, "addr": 1, "ch": [201, 202, 203, 204]},
        ],
        "final_ch": [201, 202, 203, 204],
        "rtl_breaks": 2,
        "real_fault_classes": ["bad_stop"],
        "break_sync_count": 0,
        "all_slots_match": True,
    },
    "bad_stop_recover": {
        "updates": [
            {"frame": 1, "addr": 1, "ch": [16, 32, 48, 64]},
        ],
        "final_ch": [16, 32, 48, 64],
        "rtl_breaks": 2,
        "real_fault_classes": ["bad_stop"],
        "break_sync_count": 0,
        "all_slots_match": True,
    },
    "early_break": {
        "updates": [
            {"frame": 1, "addr": 1, "ch": [10, 20, 30, 40]},
        ],
        "final_ch": [10, 20, 30, 40],
        "rtl_breaks": 2,
        "real_fault_classes": ["early_break"],
        "break_sync_count": 0,
        "all_slots_match": True,
    },
    "nonzero_start": {
        "updates": [
            {"frame": 1, "addr": 1, "ch": [16, 32, 48, 64]},
        ],
        "final_ch": [16, 32, 48, 64],
        "rtl_breaks": 2,
        "real_fault_classes": [],
        "break_sync_count": 1,
        "all_slots_match": True,
    },
    "mixed": {
        "updates": [
            {"frame": 0, "addr": 1, "ch": [11, 22, 33, 42]},
            {"frame": 1, "addr": 4, "ch": [16, 32, 48, 64]},
        ],
        "final_ch": [16, 32, 48, 64],
        "rtl_breaks": 2,
        "real_fault_classes": ["bad_stop"],
        "break_sync_count": 0,
        "all_slots_match": True,
    },
}


def main() -> int:
    if not os.path.exists(SIM_BIN):
        print(f"[selfcheck] FATAL: simulator not found: {SIM_BIN}", file=sys.stderr)
        print("[selfcheck] build it first: bash scripts/build_sim.sh", file=sys.stderr)
        return 2
    os.makedirs(REPORT_DIR, exist_ok=True)
    os.makedirs(WORK_DIR, exist_ok=True)

    cases: List[Tuple[str, Dict[str, Any], Dict[str, Any]]] = []
    for name, scn in scenario.preset_scenarios().items():
        cases.append((f"preset/{name}", scn, PRESET_EXPECT[name]))

    tdir = os.path.join(ROOT, "tests", "scenarios")
    if os.path.isdir(tdir):
        for fn in sorted(os.listdir(tdir)):
            if not fn.endswith(".json"):
                continue
            with open(os.path.join(tdir, fn), "r", encoding="utf-8") as fh:
                doc = json.load(fh)
            cases.append((f"sample/{fn[:-5]}", doc["scenario"], doc.get("expect", {})))

    records: List[Dict[str, Any]] = []
    n_pass = 0
    for name, scn, expect in cases:
        rec = run_case(name, scn, expect)
        records.append(rec)
        flag = "PASS" if rec["ok"] else "FAIL"
        if rec["ok"]:
            n_pass += 1
        print(f"[{flag}] {name}  cycles={rec.get('cycles')} "
              f"slots={rec.get('rtl_slots')} breaks={rec.get('rtl_breaks')} "
              f"updates={len(rec.get('updates', []))} ({rec['elapsed_s']}s)")
        for f in rec["failures"]:
            print(f"        - {f}")

    report = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "sim_bin": SIM_BIN,
        "total": len(records),
        "passed": n_pass,
        "failed": len(records) - n_pass,
        "cases": records,
    }
    with open(os.path.join(REPORT_DIR, "selfcheck-report.json"), "w",
              encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)

    md = ["# DMX512 RTL 自测报告（Verilator 实际仿真）", "",
          f"- 生成时间：{report['generated_at']}",
          f"- 仿真器：`{SIM_BIN}`",
          f"- 场景总数：{report['total']}，通过：{n_pass}，失败：{report['failed']}",
          "", "| 场景 | 结果 | 周期数 | 解码槽 | break | 更新(帧@A: 四路) | 故障分类 | 逐槽核对 |",
          "|---|---|---:|---:|---:|---|---|---|"]
    for r in records:
        upd = "; ".join(f"f{u[0]}@A={u[1]}: {u[2]}" for u in r.get("updates", [])) or "—"
        faults = ",".join(r.get("fault_classes", [])) or "—"
        match = "全部一致" if r.get("all_slots_match") else f"{r.get('decode_mismatches')} 不一致"
        md.append(f"| {r['name']} | {'✅ PASS' if r['ok'] else '❌ FAIL'} "
                   f"| {r.get('cycles')} | {r.get('rtl_slots')} | {r.get('rtl_breaks')} "
                   f"| {upd} | {faults} | {match} |")
    if any(not r["ok"] for r in records):
        md += ["", "## 失败详情", ""]
        for r in records:
            if not r["ok"]:
                md.append(f"### {r['name']}")
                for f in r["failures"]:
                    md.append(f"- {f}")
    with open(os.path.join(REPORT_DIR, "selfcheck-report.md"), "w",
              encoding="utf-8") as fh:
        fh.write("\n".join(md) + "\n")

    print(f"\n[selfcheck] {n_pass}/{len(records)} passed; "
          f"report -> {os.path.join(REPORT_DIR, 'selfcheck-report.md')}")
    return 0 if n_pass == len(records) else 1


if __name__ == "__main__":
    sys.exit(main())
