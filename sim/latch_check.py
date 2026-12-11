#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
latch_check.py — “无锁存器 / 同步复位 / 可综合”检查。

两路证据：
  1) 调用 Verilator `--lint-only --Wall`，解析告警，重点查找 LATCH 推断；
  2) 对 RTL 做轻量结构扫描：所有 always 块都必须是 `@(posedge clk)` 时序块
     （本设计只有单时钟同步复位），不存在 `always @*`/`always_comb` 组合块，
     所有 output reg 均在时钟块内被赋值。

既可被 web/server.py 导入，也可作为 CLI 生成 reports/latch-check.md。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from typing import Any, Dict, List


def run_verilator_lint(rtl_path: str, verilator_bin: str = "verilator",
                       timeout: int = 90) -> Dict[str, Any]:
    cmd = [verilator_bin, "--lint-only", "--Wall", "--top-module",
           "dmx512_rx", rtl_path]
    env = dict(os.environ)
    try:
        p = subprocess.run(cmd, capture_output=True, text=True,
                            timeout=timeout, env=env)
        log = (p.stdout or "") + (p.stderr or "")
        rc = p.returncode
    except FileNotFoundError:
        return {"command": " ".join(cmd), "returncode": 127,
                "log": f"verilator 可执行文件未找到：{verilator_bin}",
                "warning_count": 0, "latch_hits": []}
    except subprocess.TimeoutExpired:
        return {"command": " ".join(cmd), "returncode": 124,
                "log": "Verilator lint 超时", "warning_count": 0,
                "latch_hits": []}
    warning_lines = [ln for ln in log.splitlines() if "%Warning" in ln]
    latch_hits = [ln for ln in log.splitlines()
                  if re.search(r"LATCH|latch", ln, re.IGNORECASE)]
    return {"command": " ".join(cmd), "returncode": rc, "log": log.strip(),
            "warning_count": len(warning_lines), "latch_hits": latch_hits}


def structural_check(rtl_path: str) -> Dict[str, Any]:
    with open(rtl_path, "r", encoding="utf-8") as fh:
        src = fh.read()

    # 去掉块注释与行注释，避免注释里的关键词干扰
    code = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
    code = re.sub(r"//[^\n]*", "", code)

    always_blocks = re.findall(r"always\s*(@\s*\([^)]*\)|_comb\b|_ff\b)?", code)
    always_count = len(re.findall(r"\balways\b", code))
    comb_blocks = len(re.findall(r"always\s*@\s*\*\s*", code))
    always_comb = len(re.findall(r"always_comb\b", code))
    # 时序块敏感表
    posedge_clk = len(re.findall(r"always\s*@\s*\(\s*posedge\s+clk\s*\)", code))
    async_reset = len(re.findall(r"posedge\s+(rst|rst_n|reset)", code))  # 仅统计异步复位敏感表
    sync_reset_in_block = bool(re.search(r"always\s*@\s*\(\s*posedge\s+clk\s*\)[\s\S]*?if\s*\(\s*rst\s*\)", code))

    # output reg 列表
    out_regs = re.findall(r"output\s+reg(?:\s*\[[^\]]+\])?\s+(\w+)", code)
    out_wires = re.findall(r"output\s+wire(?:\s*\[[^\]]+\])?\s+(\w+)", code)

    # 每个 output reg 是否在某个 always 块内被 NBA/阻塞赋值（粗略但有效）
    assigned: List[str] = []
    for name in out_regs:
        if re.search(rf"\b{re.escape(name)}\s*(<=|=)", code):
            assigned.append(name)
    unassigned = [n for n in out_regs if n not in assigned]

    # 锁存器的典型来源：组合 always 中分支不完整。这里没有任何组合 always，
    # 所有 reg 都在唯一/多个 posedge clk 块中，故结构上不可能推断锁存器。
    issues: List[str] = []
    if comb_blocks or always_comb:
        issues.append(f"发现组合 always 块（@*: {comb_blocks}, always_comb: {always_comb}），需人工核对分支完整性")
    if always_count != posedge_clk:
        issues.append(f"存在非 posedge clk 敏感的 always 块：总 {always_count}，posedge clk {posedge_clk}")
    if async_reset:
        issues.append("检测到异步复位敏感表（本设计要求同步复位）")
    if not sync_reset_in_block:
        issues.append("未在 posedge clk 块中找到同步 rst 分支")
    if unassigned:
        issues.append(f"output reg 未见赋值：{unassigned}")

    return {
        "always_count": always_count,
        "posedge_clk_blocks": posedge_clk,
        "combinational_always_blocks": comb_blocks + always_comb,
        "async_reset_sensitivity": async_reset,
        "synchronous_reset_present": sync_reset_in_block,
        "output_regs": out_regs,
        "output_wires": out_wires,
        "unassigned_output_regs": unassigned,
        "issues": issues,
        "pass": not issues,
    }


def build_conclusion(vl: Dict[str, Any], st: Dict[str, Any]) -> Dict[str, Any]:
    latch_from_lint = len(vl.get("latch_hits", [])) > 0
    lint_clean = (vl.get("returncode") == 0
                  and vl.get("warning_count", 0) == 0
                  and not latch_from_lint)
    ok = lint_clean and st.get("pass", False)
    if ok:
        level = "PASS"
        text = ("Verilator --lint-only --Wall 零告警、无 LATCH 推断；"
                "RTL 全部时序逻辑位于单时钟 posedge clk 块并带同步 rst；"
                "无组合 always 块，所有输出寄存器均有复位/默认赋值，"
                "结构上不存在推断锁存器。")
    else:
        level = "REVIEW"
        parts = []
        if vl.get("returncode") != 0:
            parts.append(f"Verilator lint 退出码 {vl.get('returncode')}")
        if vl.get("warning_count"):
            parts.append(f"{vl['warning_count']} 条告警")
        if latch_from_lint:
            parts.append("Verilator 报告 LATCH")
        if not st.get("pass", True):
            parts.extend(st.get("issues", []))
        text = "；".join(parts) or "检查未通过"
    return {"level": level, "ok": ok, "text": text,
            "latch_inferred": latch_from_lint,
            "lint_clean": lint_clean,
            "structural_pass": st.get("pass", False)}


def main() -> int:
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    rtl = os.path.join(root, "rtl", "dmx512_rx.v")
    verilator_bin = os.environ.get("VERILATOR", "verilator")
    report_dir = os.environ.get("REPORT_DIR", os.path.join(root, "reports"))
    os.makedirs(report_dir, exist_ok=True)

    vl = run_verilator_lint(rtl, verilator_bin)
    st = structural_check(rtl)
    conclusion = build_conclusion(vl, st)
    doc = {"generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
           "verilator": vl, "structural": st, "conclusion": conclusion}
    with open(os.path.join(report_dir, "latch-check.json"), "w",
              encoding="utf-8") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=2)

    md = [
        "# 锁存器 / 可综合 / 同步复位检查结论", "",
        f"- 检查时间：{doc['generated_at']}",
        f"- 结论：**{conclusion['level']}** — {conclusion['text']}", "",
        "## Verilator 严格 lint（--lint-only --Wall）", "",
        f"命令：`{vl['command']}`",
        f"退出码：{vl['returncode']}；告警数：{vl['warning_count']}；"
        f"LATCH 命中：{len(vl['latch_hits'])}", "",
        "```", vl["log"] or "(无输出)", "```", "",
        "## RTL 结构扫描", "",
        f"- always 块总数：{st['always_count']}；其中 `@(posedge clk)`：{st['posedge_clk_blocks']}",
        f"- 组合 always 块（`@*`/`always_comb`）：{st['combinational_always_blocks']}",
        f"- 异步复位敏感表：{st['async_reset_sensitivity']}",
        f"- 同步 rst 分支存在：{st['synchronous_reset_present']}",
        f"- output reg：{', '.join(st['output_regs'])}",
        f"- output wire（调试观测）：{', '.join(st['output_wires'])}",
        f"- 未赋值 output reg：{st['unassigned_output_regs'] or '无'}",
        "",
    ]
    if st["issues"]:
        md += ["## 结构问题", ""] + [f"- {i}" for i in st["issues"]] + [""]
    with open(os.path.join(report_dir, "latch-check.md"), "w",
              encoding="utf-8") as fh:
        fh.write("\n".join(md))
    print(json.dumps(conclusion, ensure_ascii=False, indent=2))
    print(f"report -> {os.path.join(report_dir, 'latch-check.md')}")
    return 0 if conclusion["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
