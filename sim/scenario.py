#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
scenario.py — DMX512 联调场景建模与周期级激励生成。

前端编辑的场景 JSON 在这里被编译成：
  1) 一份逐时钟周期的 DMX 线路电平串（每 bit 8 拍，与 rtl/dmx512_rx.v 的
     BIT_CLKS / BREAK_BITS / MAB_BITS 保持一致）；
  2) addr_a 端口在指定周期的变更事件（用于“帧内改地址，下一帧生效”）；
  3) 供网页波形/时间线标注用的 segments / cells 元数据。

C++ Verilator 仿真器 dmx_sim_main.cpp 只负责播放这份激励并采集 RTL 调试端口，
不内置任何 DMX 时序，从而保证网页看到的解码/更新拍全部来自实际 RTL 仿真。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

# ---- 与 RTL 默认参数一致的协议常量 -----------------------------------------
BIT_CLKS = 8          # 每位 8 拍
BREAK_BITS = 22       # 连续低电平满 22 位判 break
MAB_MIN_BITS = 1      # break 后高电平至少 1 位
ADDR_MIN = 1
ADDR_MAX = 509
SLOT_MAX = 512        # 槽下标上限（槽 0 起始码 + 512 通道）
MAX_SLOTS = 513       # 槽 0..512
TAIL_CYCLES = 24      # 激励尾部保留的空闲高电平周期


class ScenarioError(ValueError):
    pass


def default_scenario() -> Dict[str, Any]:
    """内置演示场景：两帧 + 帧内改地址 + 各类故障预设在前端另存。"""
    slots_f0 = [0] + [0] * 512
    slots_f0[1] = 0x0B   # A=1 -> chA   = 11
    slots_f0[2] = 0x16   # chA+1 = 22
    slots_f0[3] = 0x21   # 33
    slots_f0[4] = 0x2A   # 42
    slots_f1 = [0] + [0] * 512
    slots_f1[10] = 0x64  # A=10 -> chA  = 100
    slots_f1[11] = 0x78  # 120
    slots_f1[12] = 0x8C  # 140
    slots_f1[13] = 0xA0  # 160
    return {
        "schema": "dmx-bench/v1",
        "title": "标准双帧：帧内把 A 从 1 改为 10",
        "addr_initial": 1,
        "reset_cycles": 6,
        "idle_cycles": 24,
        "frames": [
            {
                "slots": slots_f0,
                "pre_break_bits": 24,
                "mab_bits": 2,
                "bad_stop": None,
                "early_break": None,
            },
            {
                "slots": slots_f1,
                "pre_break_bits": 24,
                "mab_bits": 2,
                "bad_stop": None,
                "early_break": None,
            },
        ],
        "addr_changes": [
            {"mode": "in_frame", "frame": 0, "slot": 2, "cell": 0, "addr": 10}
        ],
    }


def preset_scenarios() -> Dict[str, Dict[str, Any]]:
    """网页“载入预设”使用的一组定向场景。"""
    base = default_scenario()

    # 1) 坏停止位，且坏后线路一直低 -> 持续低满 22 位演变为 break
    bad_stick = json.loads(json.dumps(base))
    bad_stick["title"] = "坏停止位后保持低电平（演变为 break）"
    bad_stick["addr_changes"] = []
    bad_stick["frames"][0]["slots"] = [0, 11, 22, 33, 42, 77]  # 短帧便于观察
    bad_stick["frames"][0]["bad_stop"] = {
        "slot": 5, "which": "both", "stick_bits": 26, "mab_bits": 2
    }
    # 粘低 break 之后直接发第二帧；A=1 -> 槽 1..4 为四路亮度
    bad_stick["frames"][1]["slots"] = [0, 201, 202, 203, 204, 9, 9, 9, 9]
    bad_stick["frames"][1]["pre_break_bits"] = 24

    # 2) 坏停止位打在第 4 槽（A=1 的最后一个目标通道）且线路随后恢复：
    #    本帧四通道未收齐，输出保持；下一个 break 后的正常帧才更新
    bad_recover = json.loads(json.dumps(base))
    bad_recover["title"] = "坏停止位打断第 4 通道（输出保持，等下一 break）"
    bad_recover["addr_changes"] = []
    bad_recover["frames"][0]["slots"] = [0, 0x11, 0x22, 0x33, 0x44, 88, 99]
    bad_recover["frames"][0]["bad_stop"] = {
        "slot": 4, "which": "first", "stick_bits": 0
    }
    bad_recover["frames"][1]["slots"] = [0, 0x10, 0x20, 0x30, 0x40]

    # 3) 提前 break：在第 2 槽数据途中截断一帧
    early = json.loads(json.dumps(base))
    early["title"] = "第 2 槽数据途中提前 break（截断帧）"
    early["addr_changes"] = []
    early["frames"][0]["slots"] = [0, 11, 22, 33, 42, 55, 66]
    early["frames"][0]["early_break"] = {
        "slot": 2, "cell": 5, "break_bits": 24, "mab_bits": 2
    }
    early["frames"][1]["slots"] = [0, 10, 20, 30, 40]

    # 4) 起始码非 0
    nonzero = json.loads(json.dumps(base))
    nonzero["title"] = "起始码 = 0x01（非 0，输出保持）"
    nonzero["addr_changes"] = []
    nonzero["frames"][0]["slots"] = [1, 11, 22, 33, 42]  # slot0 start code = 1
    nonzero["frames"][1]["slots"] = [0, 0x10, 0x20, 0x30, 0x40]

    # 5) 综合：第一帧坏停止+粘低，第二帧正常且在 break 期间把 A 改为 4
    mixed = json.loads(json.dumps(base))
    mixed["title"] = "综合：坏停止→粘低 break→正常帧（A 在 break 期由 1 改为 4）"
    mixed["addr_initial"] = 1
    mixed["addr_changes"] = [{"mode": "after_frame", "frame": 0, "addr": 4}]
    mixed["frames"][0]["slots"] = [0, 11, 22, 33, 42, 99]
    mixed["frames"][0]["bad_stop"] = {
        "slot": 5, "which": "second", "stick_bits": 24, "mab_bits": 2
    }
    mixed["frames"][1]["slots"] = [0] + [0] * 512
    mixed["frames"][1]["slots"][4] = 0x10  # A=4 -> slots 4..7
    mixed["frames"][1]["slots"][5] = 0x20
    mixed["frames"][1]["slots"][6] = 0x30
    mixed["frames"][1]["slots"][7] = 0x40
    return {
        "standard": base,
        "bad_stop_stuck": bad_stick,
        "bad_stop_recover": bad_recover,
        "early_break": early,
        "nonzero_start": nonzero,
        "mixed": mixed,
    }


def _clamp(v: int, lo: int, hi: int, name: str) -> int:
    if not isinstance(v, int) or isinstance(v, bool):
        raise ScenarioError(f"{name} 必须是整数")
    if v < lo or v > hi:
        raise ScenarioError(f"{name}={v} 超出合法范围 [{lo},{hi}]")
    return v


def normalize(scn: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(scn, dict):
        raise ScenarioError("场景必须是 JSON 对象")
    out: Dict[str, Any] = {}
    out["schema"] = scn.get("schema", "dmx-bench/v1")
    out["title"] = str(scn.get("title", "自定义场景"))[:120]
    out["addr_initial"] = _clamp(int(scn.get("addr_initial", 1)), ADDR_MIN, ADDR_MAX, "addr_initial")
    out["reset_cycles"] = _clamp(int(scn.get("reset_cycles", 6)), 1, 64, "reset_cycles")
    out["idle_cycles"] = _clamp(int(scn.get("idle_cycles", 24)), 0, 4096, "idle_cycles")
    frames_in = scn.get("frames")
    if not isinstance(frames_in, list) or not frames_in:
        raise ScenarioError("frames 必须是非空数组")
    frames: List[Dict[str, Any]] = []
    for fi, fr in enumerate(frames_in):
        if not isinstance(fr, dict):
            raise ScenarioError(f"frames[{fi}] 必须是对象")
        slots = fr.get("slots")
        if not isinstance(slots, list) or not (1 <= len(slots) <= MAX_SLOTS):
            raise ScenarioError(f"frames[{fi}].slots 长度需在 1..{MAX_SLOTS} 之间")
        norm_slots = []
        for si, v in enumerate(slots):
            norm_slots.append(_clamp(int(v), 0, 255, f"frames[{fi}].slots[{si}]"))
        nfr = {
            "slots": norm_slots,
            "pre_break_bits": _clamp(int(fr.get("pre_break_bits", 24)), 0, 512,
                                     f"frames[{fi}].pre_break_bits"),
            "mab_bits": _clamp(int(fr.get("mab_bits", 2)), 0, 64,
                                f"frames[{fi}].mab_bits"),
            "bad_stop": None,
            "early_break": None,
        }
        bs = fr.get("bad_stop")
        if bs:
            if not isinstance(bs, dict):
                raise ScenarioError(f"frames[{fi}].bad_stop 必须是对象或 null")
            slot = _clamp(int(bs.get("slot", 0)), 0, len(norm_slots) - 1,
                          f"frames[{fi}].bad_stop.slot")
            which = str(bs.get("which", "both"))
            if which not in ("first", "second", "both"):
                raise ScenarioError(f"frames[{fi}].bad_stop.which 非法: {which}")
            nfr["bad_stop"] = {
                "slot": slot,
                "which": which,
                "stick_bits": _clamp(int(bs.get("stick_bits", 0)), 0, 512,
                                      f"frames[{fi}].bad_stop.stick_bits"),
                "mab_bits": _clamp(int(bs.get("mab_bits", 2)), 0, 64,
                                   f"frames[{fi}].bad_stop.mab_bits"),
            }
        eb = fr.get("early_break")
        if eb:
            if not isinstance(eb, dict):
                raise ScenarioError(f"frames[{fi}].early_break 必须是对象或 null")
            slot = _clamp(int(eb.get("slot", 0)), 0, len(norm_slots) - 1,
                          f"frames[{fi}].early_break.slot")
            cell = _clamp(int(eb.get("cell", 0)), 0, 10,
                          f"frames[{fi}].early_break.cell")
            nfr["early_break"] = {
                "slot": slot,
                "cell": cell,
                "break_bits": _clamp(int(eb.get("break_bits", 24)), 1, 512,
                                      f"frames[{fi}].early_break.break_bits"),
                "mab_bits": _clamp(int(eb.get("mab_bits", 2)), 0, 64,
                                   f"frames[{fi}].early_break.mab_bits"),
            }
        frames.append(nfr)
    out["frames"] = frames
    changes = scn.get("addr_changes", [])
    if not isinstance(changes, list):
        raise ScenarioError("addr_changes 必须是数组")
    norm_changes: List[Dict[str, Any]] = []
    for ci, ch in enumerate(changes):
        if not isinstance(ch, dict):
            raise ScenarioError(f"addr_changes[{ci}] 必须是对象")
        addr = _clamp(int(ch.get("addr", ADDR_MIN)), ADDR_MIN, ADDR_MAX,
                      f"addr_changes[{ci}].addr")
        mode = str(ch.get("mode", "in_frame"))
        if mode == "after_frame":
            f = _clamp(int(ch.get("frame", 0)), 0, len(frames) - 1,
                       f"addr_changes[{ci}].frame")
            norm_changes.append({"mode": "after_frame", "frame": f, "addr": addr})
        elif mode == "in_frame":
            f = _clamp(int(ch.get("frame", 0)), 0, len(frames) - 1,
                       f"addr_changes[{ci}].frame")
            s = _clamp(int(ch.get("slot", 0)), 0, len(frames[f]["slots"]) - 1,
                       f"addr_changes[{ci}].slot")
            c = _clamp(int(ch.get("cell", 0)), 0, 10,
                       f"addr_changes[{ci}].cell")
            norm_changes.append({"mode": "in_frame", "frame": f, "slot": s,
                                 "cell": c, "addr": addr})
        else:
            raise ScenarioError(f"addr_changes[{ci}].mode 非法: {mode}")
    out["addr_changes"] = norm_changes
    return out


@dataclass
class BuiltStimulus:
    scenario: Dict[str, Any]
    dmx: List[int]
    addr_events: List[Tuple[int, int]] = field(default_factory=list)
    cells: List[Dict[str, Any]] = field(default_factory=list)
    segments: List[Dict[str, Any]] = field(default_factory=list)
    cell_pos: Dict[Tuple[int, int, int], int] = field(default_factory=dict)
    frame_ranges: List[Dict[str, Any]] = field(default_factory=list)
    # cycle where the break leading INTO frame fi is emitted (pre-frame break)
    prebreak_start: Dict[int, int] = field(default_factory=dict)
    # cycle where a fault-injected break AFTER frame fi starts (bad-stop stick /
    # early break); this break also leads into frame fi+1.
    injected_break_after: Dict[int, int] = field(default_factory=dict)

    @property
    def cycles(self) -> int:
        return len(self.dmx)

    def dmx_string(self) -> str:
        return "".join("1" if lvl else "0" for lvl in self.dmx)

    def stim_text(self) -> str:
        lines = [
            "# dmx-bench stimulus v1 (generated by sim/scenario.py)",
            f"RESET_CYCLES {self.scenario['reset_cycles']}",
            f"ADDR_INIT {self.scenario['addr_initial']}",
            f"DMX_LEN {self.cycles}",
            self.dmx_string(),
        ]
        for cyc, addr in self.addr_events:
            lines.append(f"ADDR_EVENT {cyc} {addr}")
        lines.append("END")
        return "\n".join(lines) + "\n"

    def timeline_json(self) -> Dict[str, Any]:
        """供前端波形渲染与事件标注的精简时间线。"""
        return {
            "bit_clks": BIT_CLKS,
            "break_bits_threshold": BREAK_BITS,
            "cycles": self.cycles,
            "cells": self.cells,
            "segments": self.segments,
            "frame_ranges": self.frame_ranges,
            "addr_events": [{"cycle": c, "addr": a} for c, a in self.addr_events],
        }


def build_stimulus(scn: Dict[str, Any]) -> BuiltStimulus:
    scn = normalize(scn)
    dmx: List[int] = []
    cells: List[Dict[str, Any]] = []
    segments: List[Dict[str, Any]] = []
    cell_pos: Dict[Tuple[int, int, int], int] = {}
    frame_ranges: List[Dict[str, Any]] = []
    prebreak_start: Dict[int, int] = {}
    injected_break_after: Dict[int, int] = {}
    cur = 0

    def emit_cycles(n: int, level: int) -> int:
        nonlocal cur
        start = cur
        dmx.extend([1 if level else 0] * int(n))
        cur += int(n)
        return start

    def add_segment(kind: str, start: int, end: int, **meta: Any) -> None:
        rec = {"kind": kind, "start": start, "end": end}
        rec.update(meta)
        segments.append(rec)

    def emit_run(n_bits: int, level: int, kind: str, **meta: Any) -> int:
        start = emit_cycles(n_bits * BIT_CLKS, level)
        add_segment(kind, start, cur, bits=n_bits, **meta)
        return start

    def emit_cell(level: int, frame: int, slot: int, cell: int,
                  phase: str, label: str, fault: Optional[str] = None) -> int:
        start = emit_cycles(BIT_CLKS, level)
        rec = {
            "start": start, "end": cur, "level": int(level),
            "frame": frame, "slot": slot, "cell": cell,
            "phase": phase, "label": label,
        }
        if fault:
            rec["fault"] = fault
        cells.append(rec)
        cell_pos[(frame, slot, cell)] = start
        return start

    # ---- 复位段与上电空闲（线路为高；idle_cycles 按周期发出，不要求整位） --
    rst_start = emit_cycles(scn["reset_cycles"], 1)
    add_segment("reset", rst_start, cur, cycles=scn["reset_cycles"])
    if scn["idle_cycles"]:
        ist = emit_cycles(scn["idle_cycles"], 1)
        add_segment("idle", ist, cur, cycles=scn["idle_cycles"])

    skip_prebreak = False
    for fi, fr in enumerate(scn["frames"]):
        frame_start = cur

        # ---- 帧前 break + MAB（除非上一故障已注入 break） -------------------
        if not skip_prebreak:
            pb = fr["pre_break_bits"]
            if pb > 0:
                br_start = emit_run(pb, 0, "break", frame=fi, reason="pre_frame",
                                    qualifies=(pb >= BREAK_BITS))
                prebreak_start[fi] = br_start
            mab = fr["mab_bits"]
            if mab > 0:
                emit_run(mab, 1, "mab", frame=fi)
        skip_prebreak = False

        bs = fr["bad_stop"]
        eb = fr["early_break"]
        truncated = False

        for si, val in enumerate(fr["slots"]):
            slot_start = cur

            # ---- 提前 break：在指定 cell 之前插入 ----------------------------
            if eb and eb["slot"] == si:
                for c in range(0, eb["cell"]):
                    _emit_normal_cell(val, fi, si, c, emit_cell)
                br_start = emit_run(eb["break_bits"], 0, "break", frame=fi,
                                    reason="early", slot=si, cell=eb["cell"],
                                    qualifies=(eb["break_bits"] >= BREAK_BITS))
                injected_break_after[fi] = br_start
                emit_run(eb["mab_bits"], 1, "mab", frame=fi,
                         reason="after_early_break")
                add_segment("truncated_frame", frame_start, cur, frame=fi,
                            slot=si, reason="early_break")
                truncated = True
                skip_prebreak = True
                break

            # ---- 正常 11 个 cell -------------------------------------------
            for c in range(0, 11):
                level = 1
                fault = None
                if c == 0:
                    level = 0
                    phase, label = "start", f"S{si}/START"
                elif 1 <= c <= 8:
                    bit_i = c - 1
                    level = (val >> bit_i) & 1
                    phase, label = f"d{bit_i}", f"S{si}/D{bit_i}"
                elif c == 9:
                    phase, label = "stop1", f"S{si}/STOP1"
                    level = 1
                    if bs and bs["slot"] == si and bs["which"] in ("first", "both"):
                        level = 0
                        fault = "bad_stop1"
                else:
                    phase, label = "stop2", f"S{si}/STOP2"
                    level = 1
                    if bs and bs["slot"] == si and bs["which"] in ("second", "both"):
                        level = 0
                        fault = "bad_stop2"
                emit_cell(level, fi, si, c, phase, label, fault=fault)

            add_segment("slot", slot_start, cur, frame=fi, slot=si,
                        value=val)

            # ---- 坏停止位后的粘低 / 恢复 ------------------------------------
            if bs and bs["slot"] == si:
                add_segment("bad_stop", slot_start, cur, frame=fi, slot=si,
                            which=bs["which"])
                if bs["stick_bits"] > 0:
                    # 连续低电平（含被拉低的停止 cell）凑满/超过 22 位即 break
                    br_start = emit_run(bs["stick_bits"], 0, "break", frame=fi,
                                        reason="bad_stop_stuck", slot=si,
                                        qualifies=True)
                    injected_break_after[fi] = br_start
                    emit_run(bs["mab_bits"], 1, "mab", frame=fi,
                             reason="after_bad_stop")
                    skip_prebreak = True
                break  # 一个帧只处理一个坏停止槽

        frame_ranges.append({
            "frame": fi, "start": frame_start, "end": cur,
            "slot_count": len(fr["slots"]), "truncated": truncated,
            "addr_initial_latched": scn["addr_initial"] if fi == 0 else None,
        })

    # ---- 尾部空闲高 ----------------------------------------------------------
    tail_start = emit_cycles(TAIL_CYCLES, 1)
    add_segment("tail_idle", tail_start, cur, cycles=TAIL_CYCLES)

    # ---- 地址变更事件：把高层时刻解析成绝对周期 -----------------------------
    addr_events: List[Tuple[int, int]] = []
    for ch in scn["addr_changes"]:
        cyc: Optional[int] = None
        if ch["mode"] == "in_frame":
            key = (ch["frame"], ch["slot"], ch["cell"])
            cyc = cell_pos.get(key)
            if cyc is None:
                # 目标 cell 被提前 break 截断：落到该帧最后一个已发 cell
                candidates = [p for (f, s, c), p in cell_pos.items()
                              if f == ch["frame"]]
                cyc = max(candidates) if candidates else cur
        else:  # after_frame：放在该帧之后、下一帧之前的 break 起点，确保
               # 新地址在下一帧 MAB 后的地址锁存之前就已稳定。
            f = ch["frame"]
            cyc = injected_break_after.get(f)
            if cyc is None:
                cyc = prebreak_start.get(f + 1)
            if cyc is None:
                cyc = frame_ranges[f]["end"]
        addr_events.append((int(cyc), int(ch["addr"])))
        add_segment("addr_change", int(cyc), int(cyc) + 1,
                    addr=ch["addr"], mode=ch["mode"],
                    frame=ch.get("frame"))
    addr_events.sort(key=lambda x: x[0])

    return BuiltStimulus(
        scenario=scn, dmx=dmx, addr_events=addr_events,
        cells=cells, segments=segments, cell_pos=cell_pos,
        frame_ranges=frame_ranges,
        prebreak_start=prebreak_start,
        injected_break_after=injected_break_after,
    )


def _emit_normal_cell(val: int, frame: int, slot: int, c: int, emit) -> None:
    """提前 break 前，按普通方式发出一个 cell（复用 emit_cell 回调）。"""
    if c == 0:
        emit(0, frame, slot, c, "start", f"S{slot}/START")
    elif 1 <= c <= 8:
        bit_i = c - 1
        emit((val >> bit_i) & 1, frame, slot, c, f"d{bit_i}",
             f"S{slot}/D{bit_i}")
    elif c == 9:
        emit(1, frame, slot, c, "stop1", f"S{slot}/STOP1")
    else:
        emit(1, frame, slot, c, "stop2", f"S{slot}/STOP2")


def _segment_at(built: BuiltStimulus, cycle: int,
                 kinds: Optional[Tuple[str, ...]] = None) -> Optional[Dict[str, Any]]:
    for s in built.segments:
        if s["start"] <= cycle < s["end"] and (kinds is None or s["kind"] in kinds):
            return s
    # 事件采样点可能落在段末后 1~2 拍，放宽到 +10 拍
    for s in built.segments:
        if s["start"] <= cycle + 10 < s["end"] + 10 and (kinds is None or s["kind"] in kinds):
            return s
    return None


def classify_framing(ev: Dict[str, Any], built: BuiltStimulus) -> str:
    """把 RTL framing 事件归因到用户注入故障或正常 break 再同步。"""
    cyc = ev.get("cycle", 0)
    scn = built.scenario
    for fi, fr in enumerate(scn["frames"]):
        frr = built.frame_ranges[fi] if fi < len(built.frame_ranges) else None
        in_frame = frr is None or (frr["start"] - 16 <= cyc <= frr["end"] + 16)
        if not in_frame:
            continue
        bs = fr.get("bad_stop")
        if bs:
            slot_segs = [s for s in built.segments
                         if s["kind"] == "slot" and s.get("frame") == fi
                         and s.get("slot") == bs["slot"]]
            if slot_segs and any(s["start"] - 12 <= cyc <= s["end"] + 12
                                  for s in slot_segs):
                return "bad_stop"
        eb = fr.get("early_break")
        if eb:
            eb_segs = [s for s in built.segments
                       if s["kind"] == "break" and s.get("reason") == "early"
                       and s.get("frame") == fi]
            if eb_segs and any(s["start"] - 12 <= cyc <= s["end"] + 12
                               for s in eb_segs):
                return "early_break"
    seg = _segment_at(built, cyc, kinds=("break",))
    if seg is not None:
        # 帧间/粘低 break 期间，位解码器把长低误当成槽停止位 -> 随后被
        # 22 位 break 检测器纠正。属于协议内正常再同步，不是用户故障。
        return "break_sync"
    return "other"


def annotate_result(result: Dict[str, Any], built: BuiltStimulus) -> Dict[str, Any]:
    """把 RTL 事件按周期映射到帧/槽元数据，核对解码值，汇总更新拍与槽表。"""
    cells = built.cells
    # 周期 -> cell 的二分查找
    import bisect
    starts = [c["start"] for c in cells]

    def cell_at(cycle: int) -> Optional[Dict[str, Any]]:
        i = bisect.bisect_right(starts, cycle) - 1
        if i >= 0 and cycle < cells[i]["end"]:
            return cells[i]
        return None

    def frame_at(cycle: int) -> Optional[int]:
        for fr in built.frame_ranges:
            if fr["start"] <= cycle < fr["end"]:
                return fr["frame"]
        best = None
        for fr in built.frame_ranges:
            if cycle >= fr["start"]:
                best = fr["frame"]
        return best

    slots_table: List[Dict[str, Any]] = []
    updates: List[Dict[str, Any]] = []
    breaks: List[Dict[str, Any]] = []
    errors: List[Dict[str, Any]] = []
    mabs: List[Dict[str, Any]] = []
    states: List[Dict[str, Any]] = []
    mismatch = 0

    for ev in result.get("events", []):
        kind = ev.get("kind")
        cyc = ev.get("cycle")
        ca = cell_at(cyc)
        fr = frame_at(cyc)
        if kind == "slot":
            row = dict(ev)
            row["frame"] = fr
            row["injected_slot"] = ca["slot"] if ca else ev.get("idx")
            row["cell_phase"] = ca["phase"] if ca else None
            # 与场景注入值逐槽核对（RTL 槽号在每帧 MAB 后清零）
            expected = None
            match = None
            if fr is not None and 0 <= fr < len(built.scenario["frames"]):
                sl = built.scenario["frames"][fr]["slots"]
                idx = ev.get("idx")
                if isinstance(idx, int) and 0 <= idx < len(sl):
                    expected = sl[idx]
                    match = (int(ev.get("data", -1)) == expected
                             and bool(ev.get("stop_ok"))
                             and bool(ev.get("start_ok")))
                    if not match:
                        mismatch += 1
            row["expected"] = expected
            row["match"] = match
            slots_table.append(row)
        elif kind == "update":
            updates.append(dict(ev, frame=fr))
        elif kind == "break":
            breaks.append(dict(ev, frame=fr))
        elif kind == "framing":
            row = dict(ev, frame=fr,
                       slot=ca["slot"] if ca else ev.get("idx"))
            row["error_class"] = classify_framing(ev, built)
            errors.append(row)
        elif kind == "mab":
            mabs.append(dict(ev, frame=fr))
        elif kind == "state":
            states.append(ev)

    real_faults = [e for e in errors if e["error_class"] in ("bad_stop", "early_break")]
    result["annotated"] = {
        "slots_table": slots_table,
        "updates": updates,
        "breaks": breaks,
        "framing_errors": errors,
        "real_faults": real_faults,
        "mabs": mabs,
        "state_changes": states,
        "decode_mismatches": mismatch,
        "all_slots_match": mismatch == 0,
    }
    return result


if __name__ == "__main__":
    # 简单 CLI：python3 scenario.py scenario.json -> 打印 stim 摘要
    import sys
    if len(sys.argv) > 1:
        with open(sys.argv[1], "r", encoding="utf-8") as fh:
            scn = json.load(fh)
    else:
        scn = default_scenario()
    b = build_stimulus(scn)
    print(f"cycles={b.cycles} cells={len(b.cells)} segments={len(b.segments)}")
    print(f"addr_events={b.addr_events}")
    print(f"stim bytes={len(b.stim_text())}")
