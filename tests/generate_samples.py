#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成 tests/scenarios 下的边界样本（含 selfcheck 期望）。"""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "scenarios")
os.makedirs(OUT, exist_ok=True)


def write(name: str, doc: dict) -> None:
    path = os.path.join(OUT, name)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    print("wrote", path)


# t01: 地址上限 A=509 -> 目标槽 509..512（帧共 513 槽）
slots = [0] * 513
slots[509:513] = [10, 20, 30, 40]
write("t01_addr_max_509.json", {
    "scenario": {
        "schema": "dmx-bench/v1",
        "title": "边界：A=509，四通道位于槽 509..512",
        "addr_initial": 509,
        "reset_cycles": 6,
        "idle_cycles": 24,
        "frames": [{"slots": slots, "pre_break_bits": 24, "mab_bits": 2,
                    "bad_stop": None, "early_break": None}],
        "addr_changes": [],
    },
    "expect": {
        "updates": [{"frame": 0, "addr": 509, "ch": [10, 20, 30, 40]}],
        "final_ch": [10, 20, 30, 40],
        "rtl_breaks": 1,
        "real_fault_classes": [],
        "break_sync_count": 0,
        "all_slots_match": True,
    },
})

# t02: 帧前低电平只有 20 位（160 拍 < 22*8=176），不构成 break -> 不应收帧
write("t02_short_break_below_threshold.json", {
    "scenario": {
        "schema": "dmx-bench/v1",
        "title": "边界：break 仅 20 位，未达 22 位阈值",
        "addr_initial": 1,
        "reset_cycles": 6,
        "idle_cycles": 24,
        "frames": [{"slots": [0, 10, 20, 30, 40, 0, 0, 0],
                    "pre_break_bits": 20, "mab_bits": 2,
                    "bad_stop": None, "early_break": None}],
        "addr_changes": [],
    },
    "expect": {
        "updates": [],
        "final_ch": [0, 0, 0, 0],
        "rtl_breaks": 0,
        "rtl_slots": 0,
        "real_fault_classes": [],
        "break_sync_count": 0,
        "all_slots_match": True,
    },
})

# t03: 128 槽长帧，帧内第 50 槽把 A 从 1 改为 100 -> 第二帧用新地址
f0 = [0] * 128
f0[0] = 0
f0[1:5] = [10, 20, 30, 40]
f1 = [0] * 128
f1[100:104] = [0x11, 0x22, 0x33, 0x44]
write("t03_addr_change_mid_long_frame.json", {
    "scenario": {
        "schema": "dmx-bench/v1",
        "title": "边界：128 槽帧内 A 由 1 改为 100，下一帧生效",
        "addr_initial": 1,
        "reset_cycles": 6,
        "idle_cycles": 24,
        "frames": [
            {"slots": f0, "pre_break_bits": 24, "mab_bits": 2,
             "bad_stop": None, "early_break": None},
            {"slots": f1, "pre_break_bits": 24, "mab_bits": 2,
             "bad_stop": None, "early_break": None},
        ],
        "addr_changes": [
            {"mode": "in_frame", "frame": 0, "slot": 50, "cell": 0, "addr": 100}
        ],
    },
    "expect": {
        "updates": [
            {"frame": 0, "addr": 1, "ch": [10, 20, 30, 40]},
            {"frame": 1, "addr": 100, "ch": [17, 34, 51, 68]},
        ],
        "final_ch": [17, 34, 51, 68],
        "rtl_breaks": 2,
        "real_fault_classes": [],
        "break_sync_count": 1,
        "all_slots_match": True,
    },
})
# t04: 最苛刻时序边界：break 恰好 22 位、MAB 恰好 1 位（8 拍高）
write("t04_min_break_mab.json", {
    "scenario": {
        "schema": "dmx-bench/v1",
        "title": "边界：break=22 位且 MAB=1 位（最小合规时序）",
        "addr_initial": 1,
        "reset_cycles": 6,
        "idle_cycles": 24,
        "frames": [
            {"slots": [0, 11, 22, 33, 42],
             "pre_break_bits": 22, "mab_bits": 1,
             "bad_stop": None, "early_break": None},
            {"slots": [0, 7, 8, 9, 10],
             "pre_break_bits": 22, "mab_bits": 1,
             "bad_stop": None, "early_break": None},
        ],
        "addr_changes": [],
    },
    "expect": {
        "updates": [
            {"frame": 0, "addr": 1, "ch": [11, 22, 33, 42]},
            {"frame": 1, "addr": 1, "ch": [7, 8, 9, 10]},
        ],
        "final_ch": [7, 8, 9, 10],
        "rtl_breaks": 2,
        "real_fault_classes": [],
        "break_sync_count": 1,
        "all_slots_match": True,
    },
})
print("samples generated in", OUT)
